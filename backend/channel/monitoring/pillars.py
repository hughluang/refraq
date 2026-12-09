"""Four Channel Monitoring pillars. Each reading explains itself with the channel's own history."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from backend.channel.monitoring.stats_math import (
    quantile_duration_ms,
    runs_unhealthy,
    separated,
)
from backend.channel.monitoring.types import PillarReading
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


def checkpoint_bindings(graph: dict[str, Any] | None) -> list[tuple[str, str]]:
    """``(node_id, entity_id)`` for published incremental nodes."""
    if not isinstance(graph, dict):
        return []
    nodes = graph.get("nodes")
    if not isinstance(nodes, list):
        return []
    found: list[tuple[str, str]] = []
    for node in nodes:
        if not isinstance(node, dict):
            continue
        if str(node.get("type") or "") not in CHECKPOINT_TYPES:
            continue
        config = node.get("config") if isinstance(node.get("config"), dict) else {}
        entity_id = config.get("entity_id")
        node_id = node.get("id")
        if isinstance(entity_id, str) and entity_id and isinstance(node_id, str) and node_id:
            found.append((node_id, entity_id))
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
    bindings: list[tuple[str, str]],
    positions: dict[tuple[str, str], tuple[int, int, datetime]],
    logs: dict[str, ChangeLogInspection] | None,
    last_success_at: datetime | None,
    cadence_seconds: int | None,
    p95_ms: int | None,
    now: datetime,
) -> PillarReading:
    if not active:
        return PillarReading("checkpoint", "unknown", "CHANNEL_INACTIVE")
    if not bindings:
        return PillarReading("checkpoint", "unknown", "NO_CHECKPOINT_NODE")
    if logs is None:
        return PillarReading("checkpoint", "unknown", "CHANGE_LOG_UNREACHABLE")
    envelope = duration_scale_seconds(p95_ms, cadence_seconds)
    rank = {"unhealthy": 0, "attention": 1, "healthy": 2, "unknown": 3}
    first_node, first_entity = bindings[0]
    worst = _one_checkpoint(
        node_id=first_node,
        entity_id=first_entity,
        state=logs.get(first_entity),
        stored=positions.get((first_node, first_entity)),
        last_success_at=last_success_at,
        envelope=envelope,
        now=now,
    )
    for node_id, entity_id in bindings[1:]:
        reading = _one_checkpoint(
            node_id=node_id,
            entity_id=entity_id,
            state=logs.get(entity_id),
            stored=positions.get((node_id, entity_id)),
            last_success_at=last_success_at,
            envelope=envelope,
            now=now,
        )
        if rank[reading.status] < rank[worst.status]:
            worst = reading
    return worst


def _one_checkpoint(
    *,
    node_id: str,
    entity_id: str,
    state: ChangeLogInspection | None,
    stored: tuple[int, int, datetime] | None,
    last_success_at: datetime | None,
    envelope: float,
    now: datetime,
) -> PillarReading:
    detail = {"node_id": node_id, "entity_id": entity_id}
    if state is None or not state.recording:
        return PillarReading("checkpoint", "unhealthy", "CHANGE_LOG_OFF", detail=detail)
    purge = state.purge_mark
    pos_xact, pos_seq, updated = stored if stored is not None else (0, 0, None)
    detail.update(
        {
            "position_xact": pos_xact,
            "position_seq": pos_seq,
            "capture_bound": state.capture_bound,
            "purge_xact": None if purge is None else purge.xact,
        }
    )
    if purge is not None and (pos_xact, pos_seq) < (purge.xact, purge.seq):
        return PillarReading(
            "checkpoint",
            "unhealthy",
            "CHECKPOINT_BEHIND_PURGE",
            updated,
            None,
            detail,
        )
    if pos_xact >= state.capture_bound:
        return PillarReading("checkpoint", "healthy", "OK", detail=detail)
    stalled = False
    if last_success_at is not None and updated is not None and last_success_at > updated:
        stalled = True
    if updated is not None and (now - updated).total_seconds() > envelope and envelope > 0:
        stalled = True
    if stored is None and state.capture_bound > 0:
        stalled = True
    if stalled:
        return PillarReading(
            "checkpoint",
            "attention",
            "CHECKPOINT_STALLED",
            updated,
            None,
            detail,
        )
    return PillarReading("checkpoint", "healthy", "OK", detail=detail)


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
