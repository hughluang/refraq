"""Four Channel Monitoring pillars. Each reading explains itself with the channel's own history."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from backend.channel.checkpoints import StoredCheckpoint
from backend.channel.monitoring.stats_math import (
    quantile_duration_ms,
    runs_unhealthy,
    separated,
)
from backend.channel.monitoring.types import STATUS_RANK, PillarReading
from backend.channel.node_support import is_entity_id_template
from backend.entity.changes import ChangeLogInspection
from backend.worker.parameters import BEAT_SYNC_EVERY_SEC

ROOT_EXCLUDED = frozenset({"subchannel", "error"})
CHECKPOINT_TYPES = frozenset({"read.changes", "volume.changes_dataset"})
ACCEPTED_INBOUND = frozenset({"accepted", "deduplicated", "duplicate_in_flight"})
_BEAT = float(BEAT_SYNC_EVERY_SEC)


@dataclass
class RunTotals:
    succeeded: int = 0
    failed: int = 0
    retried: int = 0
    cancelled: int = 0
    skipped: int = 0
    rows_written: int = 0
    buckets: list[int] = field(default_factory=list)

    @property
    def terminal(self) -> int:
        return self.succeeded + self.failed

    @property
    def attempts(self) -> int:
        return self.succeeded + self.failed + self.cancelled + self.skipped

    @property
    def success_rate(self) -> float | None:
        if self.terminal <= 0:
            return None
        return self.succeeded / self.terminal

    @property
    def p95_ms(self) -> int | None:
        return quantile_duration_ms(self.buckets, 0.95)


def add_bucket(totals: RunTotals, *, succeeded: int, failed: int, retried: int, cancelled: int, skipped: int, rows: int, buckets: tuple[int, ...]) -> None:
    totals.succeeded += succeeded
    totals.failed += failed
    totals.retried += retried
    totals.cancelled += cancelled
    totals.skipped += skipped
    totals.rows_written += rows
    if not totals.buckets:
        totals.buckets = [0 for _ in buckets]
    for index, count in enumerate(buckets):
        if index < len(totals.buckets):
            totals.buckets[index] += int(count)


@dataclass(frozen=True, slots=True)
class CheckpointStream:
    node_id: str
    entity_id: str
    stored: StoredCheckpoint | None
    templated: bool


@dataclass
class CheckpointBindings:
    has_nodes: bool = False
    streams: list[CheckpointStream] = field(default_factory=list)


def checkpoint_bindings(
    graph: dict[str, Any] | None, points: list[StoredCheckpoint]
) -> CheckpointBindings:
    """Bind published readers in graph order, then by resolved entity for templates."""
    found = CheckpointBindings()
    nodes = graph.get("nodes") if isinstance(graph, dict) else None
    if not isinstance(nodes, list):
        return found
    by_node: dict[str, dict[str, StoredCheckpoint]] = {}
    for point in points:
        by_node.setdefault(point.node_id, {})[point.stream] = point
    for node in nodes:
        if not isinstance(node, dict):
            continue
        if str(node.get("type") or "") not in CHECKPOINT_TYPES:
            continue
        config = node.get("config") if isinstance(node.get("config"), dict) else {}
        entity_id = config.get("entity_id")
        node_id = node.get("id")
        if not isinstance(node_id, str) or not node_id:
            continue
        if not isinstance(entity_id, str) or not entity_id:
            continue
        found.has_nodes = True
        stored = by_node.get(node_id, {})
        if is_entity_id_template(entity_id):
            for stream, point in sorted(stored.items()):
                found.streams.append(CheckpointStream(node_id, stream, point, templated=True))
        else:
            found.streams.append(
                CheckpointStream(node_id, entity_id, stored.get(entity_id), templated=False)
            )
    return found


def concurrency_forbid(graph: dict[str, Any] | None) -> bool:
    if not isinstance(graph, dict):
        return False
    settings = graph.get("settings")
    if not isinstance(settings, dict):
        return False
    return settings.get("concurrency") == "forbid"


def duration_scale_seconds(p95_ms: int | None, cadence_seconds: int | None) -> float:
    """A channel's own late-ness ruler: its p95 plus one scheduler beat."""
    duration = (p95_ms or 0) / 1000.0
    period = float(cadence_seconds or 0)
    if duration <= 0 and period <= 0:
        return _BEAT
    if duration <= 0:
        return max(period, _BEAT)
    return duration + _BEAT


def assess_runs(
    *,
    channel_id: str,
    published: bool,
    active: bool,
    streak: int,
    retrying: bool,
    baseline_failures: int,
    baseline_total: int,
    recent_failures: int,
    recent_total: int,
    history_failures: int,
    history_total: int,
    cadence_seconds: int | None,
    issue_since: datetime | None,
    evidence_href: str | None,
) -> PillarReading:
    if not published:
        return PillarReading("runs", "unknown", "NEVER_PUBLISHED")
    if not active and streak <= 0 and not retrying:
        return PillarReading("runs", "unknown", "CHANNEL_INACTIVE")
    if recent_total <= 0 and history_total <= 0 and streak <= 0 and not retrying:
        return PillarReading("runs", "unknown", "NO_PUBLISHED_RUNS")
    unhealthy, detail = runs_unhealthy(
        streak=streak,
        baseline_failures=baseline_failures,
        baseline_total=baseline_total,
        cadence_seconds=cadence_seconds,
    )
    if unhealthy:
        return PillarReading(
            "runs",
            "unhealthy",
            "PERSISTENT_FAILURE",
            issue_since,
            evidence_href,
            detail,
        )
    if retrying:
        return PillarReading(
            "runs", "attention", "RETRY_PENDING", issue_since, evidence_href, detail
        )
    if streak >= 1:
        return PillarReading(
            "runs",
            "attention",
            "LATEST_RUN_FAILED",
            issue_since,
            evidence_href,
            detail,
        )
    if separated(recent_failures, recent_total, history_failures, history_total, 1.96):
        return PillarReading(
            "runs",
            "attention",
            "RECENT_FLAPPING",
            issue_since,
            evidence_href,
            {
                "recent_failures": recent_failures,
                "recent_total": recent_total,
                "baseline_failures": history_failures,
                "baseline_total": history_total,
            },
        )
    return PillarReading("runs", "healthy", "OK")


def assess_cadence(
    *,
    scheduled: bool,
    active: bool,
    now: datetime,
    next_run_at: datetime | None,
    last_success_at: datetime | None,
    running: bool,
    cadence_seconds: int | None,
    p95_ms: int | None,
) -> PillarReading:
    if not active:
        return PillarReading("cadence", "unknown", "CHANNEL_INACTIVE")
    if not scheduled or cadence_seconds is None or cadence_seconds <= 0:
        return PillarReading("cadence", "unknown", "NOT_SCHEDULED")
    envelope = duration_scale_seconds(p95_ms, cadence_seconds)
    detail = {
        "cadence_seconds": cadence_seconds,
        "envelope_seconds": envelope,
        "next_run_at": next_run_at.isoformat() if next_run_at else None,
    }
    if next_run_at is not None and next_run_at < now and not running:
        late = (now - next_run_at).total_seconds()
        detail["late_seconds"] = late
        if late > cadence_seconds + envelope:
            return PillarReading(
                "cadence",
                "unhealthy",
                "CADENCE_SEVERELY_OVERDUE",
                next_run_at,
                None,
                detail,
            )
        if late > envelope:
            return PillarReading(
                "cadence", "attention", "SCHEDULE_OVERDUE", next_run_at, None, detail
            )
    if last_success_at is not None:
        quiet = (now - last_success_at).total_seconds()
        limit = 2 * cadence_seconds + envelope
        if quiet > limit and (next_run_at is None or next_run_at >= now):
            detail["since_success_seconds"] = quiet
            return PillarReading(
                "cadence",
                "attention",
                "CADENCE_DELAYED",
                last_success_at + timedelta(seconds=limit),
                None,
                detail,
            )
    return PillarReading("cadence", "healthy", "OK", detail=detail)


def assess_checkpoint(
    *,
    active: bool,
    bindings: CheckpointBindings,
    logs: dict[str, ChangeLogInspection] | None,
    last_success_at: datetime | None,
    cadence_seconds: int | None,
    p95_ms: int | None,
    now: datetime,
) -> tuple[PillarReading, int | None]:
    if not active:
        return PillarReading("checkpoint", "unknown", "CHANNEL_INACTIVE"), None
    if not bindings.has_nodes:
        return PillarReading("checkpoint", "unknown", "NO_CHECKPOINT_NODE"), None
    if not bindings.streams:
        return PillarReading("checkpoint", "unknown", "NO_CHECKPOINT_STREAM"), None
    if logs is None:
        return PillarReading("checkpoint", "unknown", "CHANGE_LOG_UNREACHABLE"), None
    envelope = duration_scale_seconds(p95_ms, cadence_seconds)
    readings = (
        _one_checkpoint(
            node_id=binding.node_id,
            entity_id=binding.entity_id,
            state=logs[binding.entity_id],
            stored=binding.stored,
            # A successful invocation may have consumed an entirely different stream.
            last_success_at=None if binding.templated else last_success_at,
            envelope=envelope,
            now=now,
        )
        for binding in bindings.streams
    )
    return min(readings, key=lambda item: STATUS_RANK[item[0].status])


def _one_checkpoint(
    *,
    node_id: str,
    entity_id: str,
    state: ChangeLogInspection,
    stored: StoredCheckpoint | None,
    last_success_at: datetime | None,
    envelope: float,
    now: datetime,
) -> tuple[PillarReading, int | None]:
    detail: dict[str, Any] = {"node_id": node_id, "entity_id": entity_id}
    if not state.recording:
        return PillarReading("checkpoint", "unhealthy", "CHANGE_LOG_OFF", detail=detail), None
    purge = state.purge_mark
    position = stored.position if stored else None
    updated = stored.updated_at if stored else None
    lag = state.remaining_commits(position)
    detail.update(
        {
            "position_xact": position.commit_seq if position else 0,
            "position_seq": position.seq if position else 0,
            "capture_bound": state.capture_bound,
            "purge_xact": None if purge is None else purge.commit_seq,
        }
    )
    if purge is not None and position is not None and position < purge:
        return PillarReading(
            "checkpoint",
            "unhealthy",
            "CHECKPOINT_BEHIND_PURGE",
            updated,
            None,
            detail,
        ), lag
    if lag and (
        updated is None
        or (last_success_at is not None and last_success_at > updated)
        or (now - updated).total_seconds() > envelope
    ):
        return PillarReading(
            "checkpoint",
            "attention",
            "CHECKPOINT_STALLED",
            updated,
            None,
            detail,
        ), lag
    return PillarReading("checkpoint", "healthy", "OK", detail=detail), lag


def assess_admission(
    *,
    channel_id: str,
    published: bool,
    active: bool,
    inbound: bool,
    forbid: bool,
    queued_since: datetime | None,
    now: datetime,
    p95_ms: int | None,
    cadence_seconds: int | None,
    recent_rejects: int,
    recent_inbound: int,
    recent_busy: int,
    base_rejects: int,
    base_inbound: int,
    recent_skipped: int,
    recent_attempts: int,
    base_skipped: int,
    base_attempts: int,
) -> PillarReading:
    scale = duration_scale_seconds(p95_ms, cadence_seconds)
    detail: dict[str, Any] = {"scale_seconds": scale}
    if queued_since is not None:
        age = (now - queued_since).total_seconds()
        detail["queued_seconds"] = age
        href = f"/console/channels/{channel_id}?run_panel=runs"
        if age > scale * 3:
            return PillarReading(
                "admission", "unhealthy", "QUEUE_STARVED", queued_since, href, detail
            )
        if age > scale:
            return PillarReading(
                "admission", "attention", "RUNS_QUEUED", queued_since, href, detail
            )
    href = f"/console/channels/{channel_id}?panel=rejections"
    if recent_inbound > 0 and separated(
        recent_busy, recent_inbound, 0, max(base_inbound, 1), 3.0
    ):
        return PillarReading(
            "admission",
            "unhealthy",
            "INBOUND_CAPACITY_BUSY",
            None,
            href,
            detail,
        )
    if recent_inbound > 0 and separated(
        recent_rejects, recent_inbound, base_rejects, base_inbound, 3.0
    ):
        return PillarReading(
            "admission",
            "unhealthy",
            "HIGH_INBOUND_REJECT_RATE",
            None,
            href,
            detail,
        )
    if forbid and separated(recent_skipped, recent_attempts, base_skipped, base_attempts, 1.96):
        return PillarReading(
            "admission",
            "attention",
            "HIGH_SKIP_RATE",
            None,
            f"/console/channels/{channel_id}?run_panel=runs&run_status=skipped",
            detail,
        )
    if recent_rejects > 0 or recent_busy > 0:
        return PillarReading(
            "admission",
            "attention",
            "INBOUND_REJECTIONS_OBSERVED",
            None,
            href,
            detail,
        )
    if not published or not active:
        if queued_since is None and recent_inbound <= 0:
            return PillarReading("admission", "unknown", "NO_ADMISSION_ACTIVITY")
    return PillarReading("admission", "healthy", "OK", detail=detail)
