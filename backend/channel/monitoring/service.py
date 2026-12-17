"""Assemble Channel Monitoring from runs, schedules, checkpoints, and admission."""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from backend.admin.permissions import permissions_include
from backend.admin.user_store import UserRecord
from backend.channel.channel_run import schedule_key_for
from backend.channel.checkpoints import StoredCheckpoint, get_checkpoint_store
from backend.channel.monitoring.pillars import (
    ACCEPTED_INBOUND,
    ROOT_EXCLUDED,
    CheckpointBindings,
    RunTotals,
    add_bucket,
    assess_admission,
    assess_cadence,
    assess_checkpoint,
    assess_runs,
    checkpoint_bindings,
    concurrency_forbid,
)
from backend.channel.monitoring.queries import query_detail
from backend.channel.monitoring.stats_math import runs_unhealthy
from backend.channel.monitoring.types import (
    EntityLink,
    PillarReading,
    primary_reading,
    worst_status,
)
from backend.channel.monitoring.writes import matched_runs, recent_writes, write_summary, write_trend
from backend.channel.parameters import channel_run_facts_retention_days
from backend.channel.query_stats import QueryTotals
from backend.channel.run_store import get_run_store
from backend.channel.stats_store import (
    CountSlice,
    RunBucket,
    RunFact,
    get_stats_store,
    truncate_day,
    truncate_hour,
)
from backend.channel.store import ChannelRecord, get_channel_store
from backend.core.memo import SingleFlightMemo
from backend.core.time import format_instant, utc_now
from backend.domains.api import expand_domain_ids
from backend.entity.changes import ChangeLogInspection, inspect_change_logs
from backend.entity.monitoring import assess_entity, viewer_for
from backend.jobs.store import JobRecord, get_job_store
from backend.tags.api import KIND_CHANNEL, list_subject_ids
from backend.worker.api import expected_cadence_seconds
from backend.worker.schedules import get_schedule_store

logger = logging.getLogger(__name__)

_PAGE = 500
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_FLEET_MEMO_TTL_SECONDS = 15.0
_fleet_memo = SingleFlightMemo(_FLEET_MEMO_TTL_SECONDS)


def evaluate_runs_unhealthy(record: ChannelRecord, *, now: datetime | None = None) -> bool:
    """Whether the open failure streak is unhealthy for this channel's own history."""
    if record.failure_streak <= 0 or record.published_version_number is None:
        return False
    moment = now or utc_now()
    since = truncate_day(moment) - timedelta(days=29)
    facts = get_stats_store().list_facts(
        since=since, channel_ids=frozenset({record.id})
    )
    failures, total = _baseline_counts(facts, record.failure_streak)
    cadence = _cadence_for(record, moment, _schedules())
    unhealthy, _detail = runs_unhealthy(
        streak=record.failure_streak,
        baseline_failures=failures,
        baseline_total=total,
        cadence_seconds=cadence,
    )
    return unhealthy


def assess_fleet(
    *,
    window: str = "24h",
    domain_id: str | None = None,
    tag: str | None = None,
    q: str | None = None,
    status: str | None = None,
    pillar: str | None = None,
    had_failures: bool = False,
    query_filter: str | None = None,
    query_sort: str | None = None,
    limit: int | None = 50,
    offset: int = 0,
    now: datetime | None = None,
) -> dict[str, Any]:
    evaluation = (
        _evaluate_fleet(domain_id=domain_id, tag=tag, q=q)
        if now is None
        else _evaluate_fleet_uncached(domain_id=domain_id, tag=tag, q=q, now=now)
    )
    built = _project(evaluation, window=window)
    posture = _posture(built)
    visible = [
        row
        for row in built
        if _keeps(row, status=status, pillar=pillar, had_failures=had_failures)
    ]
    query_since = _query_since(window, evaluation.evaluated_at)
    ids = frozenset(row.record.id for row in visible)
    costs = defaultdict(QueryTotals, get_stats_store().query_summaries(ids, query_since))
    if query_filter == "slow":
        visible = [row for row in visible if costs[row.record.id].slow_query_count]
    elif query_filter == "spill":
        visible = [row for row in visible if costs[row.record.id].temp_written_bytes]

    def rank(row: _Row) -> tuple[Any, ...]:
        health = _sort_key(row)
        if query_sort == "duration":
            totals = costs[row.record.id]
            return totals.query_count == 0, -totals.query_duration_ms, health
        if query_sort == "spill":
            totals = costs[row.record.id]
            return totals.measured_count == 0, -totals.temp_written_bytes, health
        return health

    visible.sort(key=rank)
    page = visible if limit is None else visible[offset : offset + limit]
    return {
        "generated_at": format_instant(evaluation.evaluated_at),
        "window": window,
        "posture": posture,
        "pillars": _pillar_counts(built),
        "totals": _fleet_totals(built),
        "trend": _fleet_trend(built),
        "query_since": format_instant(query_since),
        "items": [
            {**_row_dict(row), "query_performance": costs[row.record.id].public()}
            for row in page
        ],
        "total": len(visible),
    }


def assess_channel(
    channel_id: str,
    *,
    window: str = "24h",
    user: UserRecord | None = None,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    record = get_channel_store().get(channel_id)
    if record is None:
        return None
    moment = now or utc_now()
    wide, recent, evaluated = _evaluate_channels([record], now=moment)
    shown = _slices_for_window(
        [record], window=window, now=moment, wide=wide, recent=recent
    )
    writes = matched_runs(shown.facts, {record.id: record.published_version_number})
    row = _project_row(evaluated[0], shown, writes.get(record.id, []))
    row.entities = _entity_links(record.id, user)
    body = _detail_dict(row)
    query_since = _query_since(window, moment)
    facts = get_stats_store().query_facts(channel_id, query_since)
    retained_job_ids = get_run_store().retained_job_ids
    body["query_since"] = format_instant(query_since)
    body.update(query_detail(channel_id, facts, retained_job_ids))
    body["write_trend"] = write_trend(row.writes, window)
    body["write_runs"] = recent_writes(row.writes, retained_job_ids)
    body["window"] = window
    body["generated_at"] = format_instant(moment)
    return body


def collect_channel_monitoring_signals(
    user: UserRecord, perms: frozenset[str]
) -> list[dict[str, Any]]:
    """Home signals for channels that currently need a person."""
    del user
    if not permissions_include(perms, "channel:read"):
        return []
    evaluation = _evaluate_fleet(domain_id=None, tag=None, q=None)
    signals: list[dict[str, Any]] = []
    for row in evaluation.rows:
        if row.overall not in ("unhealthy", "attention"):
            continue
        primary = row.primary
        code = (None if primary is None else primary.reason_code) or row.overall
        issue_since = (
            None
            if primary is None or primary.issue_since is None
            else format_instant(primary.issue_since)
        )
        signals.append(
            {
                "id": f"channel_monitoring:{row.record.id}",
                "domain": "channel",
                "severity": "danger" if row.overall == "unhealthy" else "warning",
                "code": code,
                "title": row.record.name,
                "meta": None if primary is None else primary.reason_code,
                "href": f"/console/monitoring/channels/{row.record.id}",
                "occurred_at": issue_since,
            }
        )
    signals.sort(
        key=lambda item: (
            0 if item["severity"] == "danger" else 1,
            item["occurred_at"] is None,
            item["occurred_at"] or "",
            item["id"],
        )
    )
    return signals[:8]


@dataclass(frozen=True, slots=True)
class _EvaluatedChannel:
    record: ChannelRecord
    readings: tuple[PillarReading, ...]
    overall: str
    primary: PillarReading | None
    running: bool
    queued: bool
    activity_since: datetime | None
    next_run_at: datetime | None
    last_success_at: datetime | None
    unconsumed: int | None
    checkpoints: tuple[dict[str, Any], ...]


@dataclass(frozen=True, slots=True)
class _FleetEvaluation:
    evaluated_at: datetime
    channels: tuple[ChannelRecord, ...]
    wide: Any
    recent: Any
    rows: tuple[_EvaluatedChannel, ...]


class _Row:
    def __init__(self, record: ChannelRecord) -> None:
        self.record = record
        self.readings: list[PillarReading] = []
        self.overall = "unknown"
        self.primary: PillarReading | None = None
        self.window = RunTotals()
        self.draft_runs = 0
        self.running = False
        self.queued = False
        self.activity_since: datetime | None = None
        self.next_run_at: datetime | None = None
        self.last_success_at: datetime | None = None
        self.unconsumed: int | None = None
        self.trend: list[RunBucket] = []
        self.writes: list[RunFact] = []
        self.errors: list[CountSlice] = []
        self.nodes: list[CountSlice] = []
        self.inbound: list[CountSlice] = []
        self.entities: list[EntityLink] = []
        self.checkpoints: list[dict[str, Any]] = []


def _evaluate_fleet(
    *,
    domain_id: str | None,
    tag: str | None,
    q: str | None,
) -> _FleetEvaluation:
    key = (domain_id, tag, q)
    return _fleet_memo.get(
        key,
        lambda: _evaluate_fleet_uncached(
            domain_id=domain_id, tag=tag, q=q, now=utc_now()
        ),
    )


def _evaluate_fleet_uncached(
    *,
    domain_id: str | None,
    tag: str | None,
    q: str | None,
    now: datetime,
) -> _FleetEvaluation:
    channels = _load_channels(domain_id=domain_id, tag=tag, q=q)
    if not channels:
        return _FleetEvaluation(
            evaluated_at=now,
            channels=(),
            wide=None,
            recent=None,
            rows=(),
        )
    wide, recent, evaluated = _evaluate_channels(channels, now=now)
    return _FleetEvaluation(
        evaluated_at=now,
        channels=tuple(channels),
        wide=wide,
        recent=recent,
        rows=evaluated,
    )


def _evaluate_channels(
    channels: list[ChannelRecord],
    *,
    now: datetime,
) -> tuple[Any, Any, tuple[_EvaluatedChannel, ...]]:
    ids = frozenset(channel.id for channel in channels)
    graphs = get_channel_store().published_graphs([channel.id for channel in channels])
    points = get_checkpoint_store().list_for_channels([channel.id for channel in channels])
    schedules = _schedules()
    queued, running, retrying = _open_jobs(ids)
    since_30 = truncate_day(now) - timedelta(days=29)
    since_24 = truncate_hour(now) - timedelta(hours=23)
    stats = get_stats_store()
    wide = stats.read_slices(channel_ids=ids, since=since_30, bucket="day")
    recent = stats.read_slices(channel_ids=ids, since=since_24, bucket="hour")
    by_channel: dict[str, list[StoredCheckpoint]] = defaultdict(list)
    for point in points:
        by_channel[point.channel_id].append(point)
    bindings = {
        channel_id: checkpoint_bindings(graphs.get(channel_id), by_channel[channel_id])
        for channel_id in ids
    }
    logs = _change_logs(bindings)
    by_fact: dict[str, list[RunFact]] = defaultdict(list)
    for fact in wide.facts:
        by_fact[fact.channel_id].append(fact)
    evaluated: list[_EvaluatedChannel] = []
    for record in channels:
        row = _Row(record)
        graph = graphs.get(record.id)
        own_facts = by_fact.get(record.id, [])
        _fill_live(
            row,
            queued.get(record.id, []),
            running.get(record.id, []),
            retrying.get(record.id, False),
        )
        cadence = _cadence_for(record, now, schedules)
        schedule = schedules.get(schedule_key_for(record.id))
        row.next_run_at = schedule.next_run_at if schedule is not None else None
        row.last_success_at = _last_success(own_facts)
        p95_ms = _published_totals(wide.runs, record.id).p95_ms
        readings = [
            _runs_reading(
                row,
                own_facts,
                cadence,
                now,
                retrying=retrying.get(record.id, False),
            ),
            assess_cadence(
                scheduled=record.published_trigger_type == "trigger.scheduled",
                active=record.active,
                now=now,
                next_run_at=row.next_run_at,
                last_success_at=row.last_success_at,
                running=row.running,
                cadence_seconds=cadence,
                p95_ms=p95_ms,
            ),
            _checkpoint_reading(
                row,
                bindings[record.id],
                logs,
                cadence,
                now,
                last_success_at=row.last_success_at,
                p95_ms=p95_ms,
            ),
            _admission_reading(row, graph, wide, recent, cadence, now),
        ]
        evaluated.append(
            _EvaluatedChannel(
                record=record,
                readings=tuple(readings),
                overall=worst_status(readings),
                primary=primary_reading(readings),
                running=row.running,
                queued=row.queued,
                activity_since=row.activity_since,
                next_run_at=row.next_run_at,
                last_success_at=row.last_success_at,
                unconsumed=row.unconsumed,
                checkpoints=tuple(row.checkpoints),
            )
        )
    return wide, recent, tuple(evaluated)


def _slices_for_window(
    channels: tuple[ChannelRecord, ...] | list[ChannelRecord],
    *,
    window: str,
    now: datetime,
    wide: Any,
    recent: Any,
) -> Any:
    since_30 = truncate_day(now) - timedelta(days=29)
    since_24 = truncate_hour(now) - timedelta(hours=23)
    window_since, window_bucket = _window_bounds(window, now)
    if (window_since, window_bucket) == (since_30, "day"):
        return wide
    if (window_since, window_bucket) == (since_24, "hour"):
        return recent
    ids = frozenset(channel.id for channel in channels)
    return get_stats_store().read_slices(
        channel_ids=ids, since=window_since, bucket=window_bucket
    )


def _project_row(ev: _EvaluatedChannel, shown: Any, writes: list[RunFact]) -> _Row:
    row = _Row(ev.record)
    row.writes = writes
    row.readings = list(ev.readings)
    row.overall = ev.overall
    row.primary = ev.primary
    row.running = ev.running
    row.queued = ev.queued
    row.activity_since = ev.activity_since
    row.next_run_at = ev.next_run_at
    row.last_success_at = ev.last_success_at
    row.unconsumed = ev.unconsumed
    row.checkpoints = list(ev.checkpoints)
    _fill_runs(row, shown)
    row.errors = [item for item in shown.errors if item.channel_id == ev.record.id]
    row.nodes = [item for item in shown.failed_nodes if item.channel_id == ev.record.id]
    row.inbound = [item for item in shown.inbound if item.channel_id == ev.record.id]
    row.trend = [
        bucket
        for bucket in shown.runs
        if bucket.channel_id == ev.record.id
        and bucket.target == "published"
        and bucket.trigger_kind not in ROOT_EXCLUDED
    ]
    return row


def _project(evaluation: _FleetEvaluation, *, window: str) -> list[_Row]:
    if not evaluation.channels:
        return []
    shown = _slices_for_window(
        evaluation.channels,
        window=window,
        now=evaluation.evaluated_at,
        wide=evaluation.wide,
        recent=evaluation.recent,
    )
    writes = matched_runs(
        shown.facts, {record.id: record.published_version_number for record in evaluation.channels}
    )
    return [_project_row(ev, shown, writes.get(ev.record.id, [])) for ev in evaluation.rows]


def _fill_runs(row: _Row, shown: Any) -> None:
    for bucket in shown.runs:
        if bucket.channel_id != row.record.id:
            continue
        if bucket.target == "draft":
            row.draft_runs += (
                bucket.succeeded + bucket.failed + bucket.retried
                + bucket.cancelled + bucket.skipped
            )
            continue
        if bucket.trigger_kind in ROOT_EXCLUDED:
            continue
        add_bucket(
            row.window,
            succeeded=bucket.succeeded,
            failed=bucket.failed,
            retried=bucket.retried,
            cancelled=bucket.cancelled,
            skipped=bucket.skipped,
            rows=bucket.rows_inserted + bucket.rows_updated + bucket.rows_deleted,
            buckets=bucket.duration_buckets,
        )


def _fill_live(
    row: _Row, queued: list[JobRecord], running: list[JobRecord], retrying: bool
) -> None:
    del retrying
    roots_q = [job for job in queued if job.trigger_kind not in ROOT_EXCLUDED]
    roots_r = [job for job in running if job.trigger_kind not in ROOT_EXCLUDED]
    row.queued = bool(roots_q)
    row.running = bool(roots_r)
    stamps = [job.created_at for job in roots_q + roots_r]
    row.activity_since = min(stamps) if stamps else None


def _runs_reading(
    row: _Row,
    facts: list[RunFact],
    cadence: int | None,
    now: datetime,
    *,
    retrying: bool,
) -> PillarReading:
    record = row.record
    published = [
        fact
        for fact in facts
        if fact.target == "published" and not fact.retry_pending
    ]
    failures = [fact for fact in published if fact.status == "failed"]
    successes = [fact for fact in published if _succeeded(fact)]
    base_failures, base_total = _baseline_counts(facts, record.failure_streak)
    day_ago = now - timedelta(hours=24)
    recent_facts = [fact for fact in published if fact.finished_at >= day_ago]
    older = [fact for fact in published if fact.finished_at < day_ago]
    recent_failed = sum(1 for fact in recent_facts if fact.status == "failed")
    older_failed = sum(1 for fact in older if fact.status == "failed")
    episode = _episode_start(failures, record.failure_streak)
    job_id = _latest_failed_job(failures, record.failure_streak)
    href = _failure_href(record.id, job_id) if job_id else None
    del successes
    return assess_runs(
        channel_id=record.id,
        published=record.published_version_number is not None,
        active=record.active,
        streak=record.failure_streak,
        retrying=retrying,
        baseline_failures=base_failures,
        baseline_total=base_total,
        recent_failures=recent_failed,
        recent_total=len(recent_facts),
        history_failures=older_failed,
        history_total=len(older),
        cadence_seconds=cadence,
        issue_since=episode,
        evidence_href=href,
    )


def _checkpoint_reading(
    row: _Row,
    bindings: CheckpointBindings,
    logs: dict[str, ChangeLogInspection] | None,
    cadence: int | None,
    now: datetime,
    *,
    last_success_at: datetime | None,
    p95_ms: int | None,
) -> PillarReading:
    reading, row.unconsumed = assess_checkpoint(
        active=row.record.active,
        bindings=bindings,
        logs=logs,
        last_success_at=last_success_at,
        cadence_seconds=cadence,
        p95_ms=p95_ms,
        now=now,
    )
    row.checkpoints = [reading.detail] if reading.detail else []
    return reading


def _admission_reading(
    row: _Row,
    graph: dict[str, Any] | None,
    wide: Any,
    recent: Any,
    cadence: int | None,
    now: datetime,
) -> PillarReading:
    record = row.record
    recent_in = _inbound_counts(recent.inbound, record.id)
    wide_in = _inbound_counts(wide.inbound, record.id)
    base_in = {
        key: max(0, wide_in.get(key, 0) - recent_in.get(key, 0)) for key in set(wide_in) | set(recent_in)
    }
    recent_rejects = sum(count for key, count in recent_in.items() if key not in ACCEPTED_INBOUND)
    base_rejects = sum(count for key, count in base_in.items() if key not in ACCEPTED_INBOUND)
    recent_total = sum(recent_in.values())
    base_total = sum(base_in.values())
    window_totals = _published_totals(recent.runs, record.id)
    base_totals = _published_totals(wide.runs, record.id)
    queued_since = row.activity_since if row.queued else None
    return assess_admission(
        channel_id=record.id,
        published=record.published_version_number is not None,
        active=record.active,
        inbound=record.published_trigger_type == "trigger.inbound",
        forbid=concurrency_forbid(graph),
        queued_since=queued_since,
        now=now,
        p95_ms=base_totals.p95_ms,
        cadence_seconds=cadence,
        recent_rejects=recent_rejects,
        recent_inbound=recent_total,
        recent_busy=recent_in.get("busy", 0),
        base_rejects=base_rejects,
        base_inbound=base_total,
        recent_skipped=window_totals.skipped,
        recent_attempts=window_totals.attempts,
        base_skipped=max(0, base_totals.skipped - window_totals.skipped),
        base_attempts=max(0, base_totals.attempts - window_totals.attempts),
    )


def _entity_links(channel_id: str, user: UserRecord | None) -> list[EntityLink]:
    if user is None:
        return []
    from backend.channel.entity_refs import resolve

    refs = resolve(channel_ids=[channel_id], scope="published")
    viewer = viewer_for(user)
    links: list[EntityLink] = []
    seen: set[tuple[str, str]] = set()
    for ref in refs:
        key = (ref.entity_id, ref.role)
        if key in seen or ref.entity_id not in viewer.visible_entity_ids:
            continue
        seen.add(key)
        assessed = assess_entity(viewer, ref.entity_id, window="24h", user=user)
        links.append(
            EntityLink(
                entity_id=ref.entity_id,
                role=ref.role,
                name=assessed.name,
                status=assessed.overall_status,
            )
        )
    return links


def _load_channels(
    *, domain_id: str | None, tag: str | None, q: str | None
) -> list[ChannelRecord]:
    domain_ids = (
        expand_domain_ids(domain_id, include_subdomains=True) if domain_id else None
    )
    subject_ids = None
    if tag:
        subject_ids = frozenset(
            list_subject_ids(kind=KIND_CHANNEL, tag_ids=[tag], match="any")
        )
    store = get_channel_store()
    offset = 0
    found: list[ChannelRecord] = []
    while True:
        rows, total = store.list_channels(
            q=(q or "").strip() or None,
            active=None,
            subject_ids=subject_ids,
            domain_ids=domain_ids,
            limit=_PAGE,
            offset=offset,
        )
        found.extend(rows)
        offset += len(rows)
        if not rows or offset >= total:
            break
    return found


def _schedules() -> dict[str, Any]:
    rows, _total = get_schedule_store().list(include_hidden=True, limit=None)
    return {row.key: row for row in rows}


def _open_jobs(
    channel_ids: frozenset[str],
) -> tuple[dict[str, list[JobRecord]], dict[str, list[JobRecord]], dict[str, bool]]:
    queued, _q = get_job_store().list(kind="channel_run", status="queued", limit=None)
    running, _r = get_job_store().list(kind="channel_run", status="running", limit=None)
    by_q: dict[str, list[JobRecord]] = defaultdict(list)
    by_r: dict[str, list[JobRecord]] = defaultdict(list)
    retrying: dict[str, bool] = {}
    for job in queued:
        channel_id = _job_channel(job)
        if channel_id in channel_ids:
            by_q[channel_id].append(job)
            if job.trigger_kind == "retry" and (job.input or {}).get("retry_of_job_id"):
                retrying[channel_id] = True
    for job in running:
        channel_id = _job_channel(job)
        if channel_id in channel_ids:
            by_r[channel_id].append(job)
            if job.trigger_kind == "retry" and (job.input or {}).get("retry_of_job_id"):
                retrying[channel_id] = True
    return by_q, by_r, retrying


def _change_logs(
    bindings: dict[str, CheckpointBindings],
) -> dict[str, ChangeLogInspection] | None:
    ids: set[str] = set()
    cursors = set()
    for channel in bindings.values():
        for stream in channel.streams:
            ids.add(stream.entity_id)
            if stream.stored is not None:
                cursors.add((stream.entity_id, stream.stored.position))
    if not ids:
        return {}
    try:
        return inspect_change_logs(sorted(ids), cursors=cursors)
    except Exception:
        logger.exception("change log inspection failed")
        return None


def _cadence_for(
    record: ChannelRecord,
    now: datetime,
    schedules: dict[str, Any],
) -> int | None:
    if record.published_trigger_type != "trigger.scheduled":
        return None
    schedule = schedules.get(schedule_key_for(record.id))
    if schedule is None:
        return None
    return expected_cadence_seconds(schedule, now)


def _baseline_counts(facts: list[RunFact], streak: int) -> tuple[int, int]:
    terminal = [
        fact
        for fact in facts
        if fact.target == "published" and not fact.retry_pending and _terminal_episode(fact)
    ]
    terminal.sort(key=lambda fact: fact.finished_at, reverse=True)
    excluded = 0
    failures = 0
    total = 0
    for fact in terminal:
        if excluded < streak and fact.status == "failed":
            excluded += 1
            continue
        total += 1
        if fact.status == "failed":
            failures += 1
    return failures, total


def _episode_start(failures: list[RunFact], streak: int) -> datetime | None:
    if streak <= 0 or not failures:
        return None
    ordered = sorted(failures, key=lambda fact: fact.finished_at, reverse=True)
    chosen = ordered[:streak]
    return min(fact.finished_at for fact in chosen)


def _latest_failed_job(failures: list[RunFact], streak: int) -> str | None:
    if streak <= 0 or not failures:
        return None
    ordered = sorted(failures, key=lambda fact: fact.finished_at, reverse=True)
    return ordered[0].job_id


def _failure_href(channel_id: str, job_id: str) -> str:
    if get_run_store().get_run(job_id) is not None:
        return f"/console/channels/{channel_id}/runs/{job_id}"
    return f"/console/channels/{channel_id}?run_panel=runs&run_status=failed"


def _last_success(facts: list[RunFact]) -> datetime | None:
    stamps = [fact.finished_at for fact in facts if _succeeded(fact) and fact.target == "published"]
    return max(stamps) if stamps else None


def _succeeded(fact: RunFact) -> bool:
    return fact.status == "succeeded" or fact.outcome in ("completed", "skipped")


def _terminal_episode(fact: RunFact) -> bool:
    return fact.status in ("succeeded", "failed", "cancelled") or fact.outcome == "skipped"


def _published_totals(buckets: Any, channel_id: str) -> RunTotals:
    totals = RunTotals()
    for bucket in buckets:
        if bucket.channel_id != channel_id or bucket.target != "published":
            continue
        add_bucket(
            totals,
            succeeded=bucket.succeeded,
            failed=bucket.failed,
            retried=bucket.retried,
            cancelled=bucket.cancelled,
            skipped=bucket.skipped,
            rows=bucket.rows_inserted + bucket.rows_updated + bucket.rows_deleted,
            buckets=bucket.duration_buckets,
        )
    return totals


def _inbound_counts(slices: Any, channel_id: str) -> dict[str, int]:
    found: dict[str, int] = {}
    for item in slices:
        if item.channel_id != channel_id:
            continue
        found[item.key] = found.get(item.key, 0) + int(item.count)
    return found


def _query_since(window: str, now: datetime) -> datetime:
    retained = truncate_hour(now - timedelta(days=channel_run_facts_retention_days()))
    return max(_window_bounds(window, now)[0], retained)


def _window_bounds(window: str, now: datetime) -> tuple[datetime, str]:
    if window == "7d":
        return truncate_day(now) - timedelta(days=6), "day"
    if window == "30d":
        return truncate_day(now) - timedelta(days=29), "day"
    return truncate_hour(now) - timedelta(hours=23), "hour"


def _job_channel(job: JobRecord) -> str | None:
    raw = (job.input or {}).get("channel_id")
    return raw if isinstance(raw, str) and raw else None


def _posture(rows: list[_Row]) -> dict[str, int]:
    counts = {"unhealthy": 0, "attention": 0, "running": 0, "healthy": 0, "unknown": 0}
    for row in rows:
        if row.overall == "unhealthy":
            counts["unhealthy"] += 1
        elif row.overall == "attention":
            counts["attention"] += 1
        elif row.running or row.queued:
            counts["running"] += 1
        elif row.overall == "healthy":
            counts["healthy"] += 1
        else:
            counts["unknown"] += 1
    return counts


def _pillar_counts(rows: list[_Row]) -> dict[str, int]:
    counts = {"runs": 0, "cadence": 0, "checkpoint": 0, "admission": 0}
    for row in rows:
        for reading in row.readings:
            if reading.status in ("unhealthy", "attention"):
                counts[reading.pillar] += 1
    return counts


def _fleet_totals(rows: list[_Row]) -> dict[str, Any]:
    merged = RunTotals()
    for row in rows:
        add_bucket(
            merged,
            succeeded=row.window.succeeded,
            failed=row.window.failed,
            retried=row.window.retried,
            cancelled=row.window.cancelled,
            skipped=row.window.skipped,
            rows=row.window.rows_written,
            buckets=tuple(row.window.buckets),
        )
    return {
        "succeeded": merged.succeeded,
        "failed": merged.failed,
        "retried": merged.retried,
        "cancelled": merged.cancelled,
        "skipped": merged.skipped,
        "success_rate": merged.success_rate,
        "rows_written": merged.rows_written,
        "p95_ms": merged.p95_ms,
        "running": sum(1 for row in rows if row.running),
        "queued": sum(1 for row in rows if row.queued),
    }


def _fleet_trend(rows: list[_Row]) -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, int]] = {}
    for row in rows:
        for bucket in row.trend:
            key = format_instant(bucket.bucket_start)
            cell = grouped.setdefault(key, {"succeeded": 0, "failed": 0})
            cell["succeeded"] += bucket.succeeded
            cell["failed"] += bucket.failed
    return [
        {"bucket_start": key, "succeeded": value["succeeded"], "failed": value["failed"]}
        for key, value in sorted(grouped.items())
    ]


def _keeps(row: _Row, *, status: str | None, pillar: str | None, had_failures: bool) -> bool:
    if status and row.overall != status:
        return False
    if pillar:
        matched = any(
            reading.pillar == pillar and reading.status in ("unhealthy", "attention")
            for reading in row.readings
        )
        if not matched:
            return False
    if had_failures and row.window.failed <= 0:
        return False
    return True


def _sort_key(row: _Row) -> tuple[Any, ...]:
    if row.overall == "unhealthy":
        bucket = 0
        since = row.primary.issue_since if row.primary else None
    elif row.overall == "attention":
        bucket = 1
        since = row.primary.issue_since if row.primary else None
    elif row.running or row.queued:
        bucket = 2
        since = row.activity_since
    elif row.overall == "healthy":
        bucket = 3
        since = None
    else:
        bucket = 4
        since = None
    return (bucket, since is None, since or _EPOCH, row.record.id)


def _row_dict(row: _Row) -> dict[str, Any]:
    primary = row.primary
    return {
        "channel_id": row.record.id,
        "name": row.record.name,
        "domain_id": row.record.domain_id,
        "active": row.record.active,
        "trigger_type": row.record.published_trigger_type,
        "draft_ahead": row.record.draft_ahead,
        "overall_status": row.overall,
        "primary_pillar": None if primary is None else primary.pillar,
        "primary_reason_code": None if primary is None else primary.reason_code,
        "issue_since": None if primary is None or primary.issue_since is None else format_instant(primary.issue_since),
        "primary_evidence_href": None if primary is None else primary.evidence_href,
        "running": row.running,
        "queued": row.queued,
        "next_run_at": None if row.next_run_at is None else format_instant(row.next_run_at),
        "last_success_at": None
        if row.last_success_at is None
        else format_instant(row.last_success_at),
        "unconsumed": row.unconsumed,
        "success_rate": row.window.success_rate,
        "p95_ms": row.window.p95_ms,
        "retried": row.window.retried,
        "failed": row.window.failed,
        "succeeded": row.window.succeeded,
        "runs_unhealthy": row.record.runs_unhealthy,
        "write_quality": write_summary(row.record.published_version_number, row.writes),
    }


def _detail_dict(row: _Row) -> dict[str, Any]:
    body = _row_dict(row)
    body["pillars"] = [
        {
            "pillar": reading.pillar,
            "status": reading.status,
            "reason_code": reading.reason_code,
            "issue_since": None
            if reading.issue_since is None
            else format_instant(reading.issue_since),
            "evidence_href": reading.evidence_href,
            "detail": reading.detail,
        }
        for reading in row.readings
    ]
    body["draft_runs"] = row.draft_runs
    body["rows_written"] = row.window.rows_written
    body["trend"] = [
        {
            "bucket_start": format_instant(bucket.bucket_start),
            "succeeded": bucket.succeeded,
            "failed": bucket.failed,
        }
        for bucket in sorted(row.trend, key=lambda item: item.bucket_start)
    ]
    body["errors"] = [
        {"key": item.key, "count": item.count}
        for item in sorted(row.errors, key=lambda item: item.count, reverse=True)
    ]
    body["failed_nodes"] = [
        {"key": item.key, "count": item.count}
        for item in sorted(row.nodes, key=lambda item: item.count, reverse=True)
    ]
    body["inbound"] = [{"key": item.key, "count": item.count} for item in row.inbound]
    body["entities"] = [
        {
            "entity_id": link.entity_id,
            "role": link.role,
            "name": link.name,
            "status": link.status,
        }
        for link in row.entities
    ]
    body["checkpoints"] = row.checkpoints
    return body
