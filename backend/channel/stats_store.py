"""Persistence for channel run facts, hour rollups, and inbound counts.

Memory and SQL adapters share the stitch: a compacted hour is read from the
hour table, and any hour that still has facts but no rollup (including the
current hour) is read from the facts.
"""

from __future__ import annotations

import threading
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from backend.admin.service_health.usage import DURATION_BUCKET_BOUNDS_MS
from backend.channel.models import (
    ChannelInboundStatsHourlyRow,
    ChannelRunFactRow,
    ChannelRunStatsHourlyRow,
)
from backend.core.config import get_settings
from backend.core.db import session_scope
from backend.core.time import utc_now

__all__ = [
    "CountSlice",
    "Freshness",
    "HealthSlices",
    "RunBucket",
    "RunFact",
    "compact_run_facts",
    "get_stats_store",
    "reset_stats_store",
    "summarize_published_activity_from",
    "run_outcome_key",
    "truncate_day",
    "truncate_hour",
]

_BUCKETS = len(DURATION_BUCKET_BOUNDS_MS)


def truncate_hour(value: datetime) -> datetime:
    return value.replace(minute=0, second=0, microsecond=0)


def truncate_day(value: datetime) -> datetime:
    return value.replace(hour=0, minute=0, second=0, microsecond=0)


def duration_bucket(duration_ms: int) -> int:
    finite_bounds = cast(tuple[int, ...], DURATION_BUCKET_BOUNDS_MS[:-1])
    for index, bound in enumerate(finite_bounds):
        if duration_ms <= bound:
            return index
    return _BUCKETS - 1


def run_outcome_key(status: str, outcome: str | None) -> str:
    """One terminal run is succeeded, failed, cancelled, or skipped.

    A status outside those three does not count as a success.
    """
    if status == "failed":
        return "failed"
    if status == "succeeded" and outcome == "skipped":
        return "skipped"
    if status == "succeeded":
        return "succeeded"
    return "cancelled"


def _zero_buckets() -> list[int]:
    return [0] * _BUCKETS


def _as_buckets(raw: Sequence[int] | None) -> tuple[int, ...]:
    values = [int(item) for item in (raw or ())]
    if len(values) < _BUCKETS:
        values.extend([0] * (_BUCKETS - len(values)))
    return tuple(values[:_BUCKETS])


@dataclass(frozen=True, slots=True)
class RunFact:
    job_id: str
    channel_id: str
    finished_at: datetime
    trigger_kind: str
    status: str
    outcome: str | None
    duration_ms: int
    error_code: str | None
    failed_node_id: str | None
    rows_inserted: int
    rows_updated: int
    rows_deleted: int
    rows_unchanged: int
    target: str = "published"
    retry_pending: bool = False


@dataclass(frozen=True, slots=True)
class RunBucket:
    bucket_start: datetime
    channel_id: str
    trigger_kind: str
    succeeded: int
    failed: int
    cancelled: int
    skipped: int
    duration_buckets: tuple[int, ...]
    rows_inserted: int
    rows_updated: int
    rows_deleted: int
    rows_unchanged: int
    target: str = "published"
    retried: int = 0
    error_counts: tuple[tuple[str, int], ...] = ()


@dataclass(frozen=True, slots=True)
class CountSlice:
    channel_id: str
    key: str
    count: int


@dataclass(frozen=True, slots=True)
class Freshness:
    channel_id: str
    last_succeeded_at: datetime | None
    last_failed_at: datetime | None
    last_run_at: datetime | None


@dataclass(frozen=True, slots=True)
class HealthSlices:
    runs: tuple[RunBucket, ...]
    errors: tuple[CountSlice, ...]
    failed_nodes: tuple[CountSlice, ...]
    inbound: tuple[CountSlice, ...]
    freshness: tuple[Freshness, ...]


def _hour_key(row: RunBucket) -> tuple[datetime, str, str, str]:
    return (row.bucket_start, row.channel_id, row.target, row.trigger_kind)


def _counts(raw: Any) -> tuple[tuple[str, int], ...]:
    if isinstance(raw, dict):
        pairs = ((str(key), int(value)) for key, value in raw.items())
    else:
        pairs = ((str(key), int(value)) for key, value in (raw or ()))
    return tuple(sorted(pairs))


def _merge_counts(
    left: tuple[tuple[str, int], ...], right: tuple[tuple[str, int], ...]
) -> tuple[tuple[str, int], ...]:
    merged: dict[str, int] = dict(left)
    for key, value in right:
        merged[key] = merged.get(key, 0) + value
    return tuple(sorted(merged.items()))


def _empty_bucket(
    *,
    bucket_start: datetime,
    channel_id: str,
    trigger_kind: str,
    target: str = "published",
) -> dict[str, Any]:
    return {
        "bucket_start": bucket_start,
        "channel_id": channel_id,
        "trigger_kind": trigger_kind,
        "target": target,
        "succeeded": 0,
        "failed": 0,
        "retried": 0,
        "cancelled": 0,
        "skipped": 0,
        "duration_buckets": _zero_buckets(),
        "rows_inserted": 0,
        "rows_updated": 0,
        "rows_deleted": 0,
        "rows_unchanged": 0,
        "error_counts": {},
    }


def _bucket_from_parts(parts: dict[str, Any]) -> RunBucket:
    return RunBucket(
        bucket_start=parts["bucket_start"],
        channel_id=parts["channel_id"],
        trigger_kind=parts["trigger_kind"],
        succeeded=int(parts["succeeded"]),
        failed=int(parts["failed"]),
        cancelled=int(parts["cancelled"]),
        skipped=int(parts["skipped"]),
        duration_buckets=_as_buckets(parts["duration_buckets"]),
        rows_inserted=int(parts["rows_inserted"]),
        rows_updated=int(parts["rows_updated"]),
        rows_deleted=int(parts["rows_deleted"]),
        rows_unchanged=int(parts["rows_unchanged"]),
        target=str(parts.get("target") or "published"),
        retried=int(parts.get("retried") or 0),
        error_counts=_counts(parts.get("error_counts")),
    )


def compact_run_facts(facts: Iterable[RunFact]) -> list[RunBucket]:
    """Group facts into hour buckets. The caller decides which facts belong.

    A failed run that will still mint a retry Job counts as ``retried``.
    ``failed`` and ``error_counts`` keep the episode that mints no further retry.
    """
    grouped: dict[tuple[datetime, str, str, str], dict[str, Any]] = {}
    for fact in facts:
        hour = truncate_hour(fact.finished_at)
        target = fact.target or "published"
        key = (hour, fact.channel_id, target, fact.trigger_kind)
        parts = grouped.get(key)
        if parts is None:
            parts = _empty_bucket(
                bucket_start=hour,
                channel_id=fact.channel_id,
                trigger_kind=fact.trigger_kind,
                target=target,
            )
            grouped[key] = parts
        kind = run_outcome_key(fact.status, fact.outcome)
        if kind == "failed" and fact.retry_pending:
            parts["retried"] += 1
        else:
            parts[kind] += 1
            if kind == "failed" and fact.error_code:
                counts = parts["error_counts"]
                counts[fact.error_code] = int(counts.get(fact.error_code, 0)) + 1
        parts["duration_buckets"][duration_bucket(fact.duration_ms)] += 1
        parts["rows_inserted"] += fact.rows_inserted
        parts["rows_updated"] += fact.rows_updated
        parts["rows_deleted"] += fact.rows_deleted
        parts["rows_unchanged"] += fact.rows_unchanged
    return [_bucket_from_parts(parts) for parts in grouped.values()]


def _add_buckets(
    left: tuple[int, ...], right: tuple[int, ...]
) -> tuple[int, ...]:
    return tuple(a + b for a, b in zip(_as_buckets(left), _as_buckets(right), strict=True))


def rollup_runs(rows: Iterable[RunBucket], bucket: str) -> tuple[RunBucket, ...]:
    """Sum hour buckets into hour or UTC-day buckets."""
    grouped: dict[tuple[datetime, str, str, str], dict[str, Any]] = {}
    for row in rows:
        start = truncate_day(row.bucket_start) if bucket == "day" else truncate_hour(
            row.bucket_start
        )
        key = (start, row.channel_id, row.target, row.trigger_kind)
        parts = grouped.get(key)
        if parts is None:
            parts = _empty_bucket(
                bucket_start=start,
                channel_id=row.channel_id,
                trigger_kind=row.trigger_kind,
                target=row.target,
            )
            grouped[key] = parts
        parts["succeeded"] += row.succeeded
        parts["failed"] += row.failed
        parts["retried"] += row.retried
        parts["cancelled"] += row.cancelled
        parts["skipped"] += row.skipped
        parts["error_counts"] = dict(
            _merge_counts(_counts(parts["error_counts"]), row.error_counts)
        )
        parts["duration_buckets"] = list(
            _add_buckets(tuple(parts["duration_buckets"]), row.duration_buckets)
        )
        parts["rows_inserted"] += row.rows_inserted
        parts["rows_updated"] += row.rows_updated
        parts["rows_deleted"] += row.rows_deleted
        parts["rows_unchanged"] += row.rows_unchanged
    ordered = sorted(grouped.values(), key=lambda item: (item["bucket_start"], item["channel_id"]))
    return tuple(_bucket_from_parts(parts) for parts in ordered)


def _keeps_channel(channel_id: str, channel_ids: frozenset[str] | None) -> bool:
    return channel_ids is None or channel_id in channel_ids


def _later(current: datetime | None, candidate: datetime | None) -> datetime | None:
    if candidate is None:
        return current
    if current is None or candidate > current:
        return candidate
    return current


def _merge_freshness(
    facts: dict[str, Freshness], hourly: dict[str, Freshness]
) -> tuple[Freshness, ...]:
    """Prefer an exact fact timestamp. An hour start fills a gap the facts no longer hold."""
    merged: list[Freshness] = []
    for channel_id in sorted(set(facts) | set(hourly)):
        fact = facts.get(channel_id)
        hour = hourly.get(channel_id)
        merged.append(
            Freshness(
                channel_id=channel_id,
                last_succeeded_at=(fact.last_succeeded_at if fact else None)
                or (hour.last_succeeded_at if hour else None),
                last_failed_at=(fact.last_failed_at if fact else None)
                or (hour.last_failed_at if hour else None),
                last_run_at=(fact.last_run_at if fact else None)
                or (hour.last_run_at if hour else None),
            )
        )
    return tuple(merged)


def summarize_published_activity_from(
    hourly: Iterable[RunBucket],
    facts: Iterable[RunFact],
    *,
    since: datetime,
    now: datetime,
) -> dict[str, tuple[int, int]]:
    """Published runs and written rows per channel, stitched like monitoring slices.

    ``runs`` counts succeeded and failed published runs, including sub-channel
    and error triggers. ``rows`` sums inserted, updated, and deleted rows on
    those same published buckets. Draft runs stay out.
    """
    totals: dict[str, list[int]] = {}
    for row in _stitch_runs(hourly, facts, since=since, bucket="hour", now=now):
        if row.target != "published":
            continue
        bucket = totals.setdefault(row.channel_id, [0, 0])
        bucket[0] += row.succeeded + row.failed
        bucket[1] += row.rows_inserted + row.rows_updated + row.rows_deleted
    return {
        channel_id: (runs, rows)
        for channel_id, (runs, rows) in totals.items()
        if runs or rows
    }


def _stitch_runs(
    hourly: Iterable[RunBucket],
    facts: Iterable[RunFact],
    *,
    since: datetime,
    bucket: str,
    now: datetime,
) -> tuple[RunBucket, ...]:
    current = truncate_hour(now)
    hourly_rows = [row for row in hourly if row.bucket_start < current]
    covered = {truncate_hour(row.bucket_start) for row in hourly_rows}
    loose = [
        fact
        for fact in facts
        if fact.finished_at >= since
        and (
            truncate_hour(fact.finished_at) >= current
            or truncate_hour(fact.finished_at) not in covered
        )
    ]
    return rollup_runs([*hourly_rows, *compact_run_facts(loose)], bucket)


class MemoryStatsStore:
    def __init__(self) -> None:
        self._facts: dict[str, RunFact] = {}
        self._hourly: dict[tuple[datetime, str, str, str], RunBucket] = {}
        self._inbound: dict[tuple[datetime, str, str], int] = {}
        self._lock = threading.Lock()

    def add_fact(self, fact: RunFact, session: Session | None = None) -> bool:
        del session
        with self._lock:
            if fact.job_id in self._facts:
                return False
            self._facts[fact.job_id] = fact
            return True

    def count_inbound(self, channel_id: str, outcome: str, *, at: datetime | None = None) -> None:
        hour = truncate_hour(at or utc_now())
        key = (hour, channel_id, outcome)
        with self._lock:
            self._inbound[key] = self._inbound.get(key, 0) + 1

    def compact_hours(self, since: datetime) -> int:
        start = truncate_hour(since)
        current = truncate_hour(utc_now())
        with self._lock:
            facts = [
                fact
                for fact in self._facts.values()
                if start <= fact.finished_at < current
            ]
            doomed = [
                key for key in self._hourly if start <= key[0] < current
            ]
            for key in doomed:
                del self._hourly[key]
            built = compact_run_facts(facts)
            for row in built:
                self._hourly[_hour_key(row)] = row
            return len(built)

    def fact_ids(self, job_ids: Iterable[str]) -> set[str]:
        wanted = set(job_ids)
        with self._lock:
            return wanted & set(self._facts)

    def hourly_keys_before(
        self, before: datetime
    ) -> set[tuple[datetime, str, str, str]]:
        cutoff = truncate_hour(before)
        with self._lock:
            return {key for key in self._hourly if key[0] < cutoff}

    def seal_hours_before(self, before: datetime) -> int:
        """Write hour rows for facts older than ``before`` without touching sealed hours.

        Hours that still have facts are replaced from those facts. Hours that
        no longer have facts keep the row written by an earlier pass.
        """
        limit = min(truncate_hour(before), truncate_hour(utc_now()))
        with self._lock:
            facts = [
                fact for fact in self._facts.values() if fact.finished_at < limit
            ]
            built = compact_run_facts(facts)
            for row in built:
                self._hourly[_hour_key(row)] = row
            return len(built)

    def purge(self, *, facts_before: datetime, hourly_before: datetime) -> None:
        with self._lock:
            for job_id, fact in list(self._facts.items()):
                if fact.finished_at < facts_before:
                    del self._facts[job_id]
            for key in list(self._hourly):
                if key[0] < hourly_before:
                    del self._hourly[key]
            for key in list(self._inbound):
                if key[0] < hourly_before:
                    del self._inbound[key]

    def list_facts(
        self, *, since: datetime, channel_ids: frozenset[str] | None
    ) -> tuple[RunFact, ...]:
        if channel_ids is not None and not channel_ids:
            return ()
        with self._lock:
            return tuple(
                fact
                for fact in self._facts.values()
                if fact.finished_at >= since
                and _keeps_channel(fact.channel_id, channel_ids)
            )

    def read_slices(
        self,
        *,
        channel_ids: frozenset[str] | None,
        since: datetime,
        bucket: str,
    ) -> HealthSlices:
        if channel_ids is not None and not channel_ids:
            return _empty_slices()
        now = utc_now()
        current = truncate_hour(now)
        with self._lock:
            facts = [
                fact
                for fact in self._facts.values()
                if fact.finished_at >= since and _keeps_channel(fact.channel_id, channel_ids)
            ]
            hourly = [
                row
                for key, row in self._hourly.items()
                if since <= key[0] < current and _keeps_channel(key[1], channel_ids)
            ]
            inbound_rows = [
                CountSlice(channel_id=channel_id, key=outcome, count=count)
                for (hour, channel_id, outcome), count in self._inbound.items()
                if hour >= truncate_hour(since)
                and hour <= current
                and _keeps_channel(channel_id, channel_ids)
            ]
            fact_fresh = _freshness_from_facts(self._facts.values(), channel_ids)
            hour_fresh = _freshness_from_hourly(self._hourly.values(), channel_ids)
        errors, nodes = _errors_for_window(facts, hourly)
        return HealthSlices(
            runs=_stitch_runs(hourly, facts, since=since, bucket=bucket, now=now),
            errors=errors,
            failed_nodes=nodes,
            inbound=tuple(inbound_rows),
            freshness=_merge_freshness(fact_fresh, hour_fresh),
        )

    def summarize_published_activity(
        self, channel_ids: frozenset[str], *, since: datetime
    ) -> dict[str, tuple[int, int]]:
        if not channel_ids:
            return {}
        now = utc_now()
        current = truncate_hour(now)
        with self._lock:
            facts = [
                fact
                for fact in self._facts.values()
                if fact.finished_at >= since and fact.channel_id in channel_ids
            ]
            hourly = [
                row
                for key, row in self._hourly.items()
                if since <= key[0] < current and key[1] in channel_ids
            ]
        return summarize_published_activity_from(
            hourly, facts, since=since, now=now
        )


def _errors_for_window(
    facts: Iterable[RunFact], hourly: Iterable[RunBucket]
) -> tuple[tuple[CountSlice, ...], tuple[CountSlice, ...]]:
    """Rank terminal failures from facts, and sealed hours from ``error_counts``."""
    fact_list = list(facts)
    covered = {truncate_hour(fact.finished_at) for fact in fact_list}
    errors, nodes = _rank_facts(fact_list)
    extra: dict[tuple[str, str], int] = {
        (item.channel_id, item.key): item.count for item in errors
    }
    for row in hourly:
        if truncate_hour(row.bucket_start) in covered:
            continue
        for code, count in row.error_counts:
            key = (row.channel_id, code)
            extra[key] = extra.get(key, 0) + count
    return (
        tuple(
            CountSlice(channel_id=channel_id, key=code, count=count)
            for (channel_id, code), count in extra.items()
        ),
        nodes,
    )


def _rank_facts(
    facts: Iterable[RunFact],
) -> tuple[tuple[CountSlice, ...], tuple[CountSlice, ...]]:
    errors: dict[tuple[str, str], int] = {}
    nodes: dict[tuple[str, str], int] = {}
    for fact in facts:
        if fact.status != "failed" or fact.retry_pending:
            continue
        if fact.error_code:
            key = (fact.channel_id, fact.error_code)
            errors[key] = errors.get(key, 0) + 1
        if fact.failed_node_id:
            key = (fact.channel_id, fact.failed_node_id)
            nodes[key] = nodes.get(key, 0) + 1
    return (
        tuple(
            CountSlice(channel_id=channel_id, key=code, count=count)
            for (channel_id, code), count in errors.items()
        ),
        tuple(
            CountSlice(channel_id=channel_id, key=node_id, count=count)
            for (channel_id, node_id), count in nodes.items()
        ),
    )


def _freshness_from_facts(
    facts: Iterable[RunFact], channel_ids: frozenset[str] | None
) -> dict[str, Freshness]:
    found: dict[str, Freshness] = {}
    for fact in facts:
        if not _keeps_channel(fact.channel_id, channel_ids):
            continue
        current = found.get(fact.channel_id)
        succeeded = current.last_succeeded_at if current else None
        failed = current.last_failed_at if current else None
        last = current.last_run_at if current else None
        if run_outcome_key(fact.status, fact.outcome) == "succeeded":
            succeeded = _later(succeeded, fact.finished_at)
        if fact.status == "failed":
            failed = _later(failed, fact.finished_at)
        last = _later(last, fact.finished_at)
        found[fact.channel_id] = Freshness(
            channel_id=fact.channel_id,
            last_succeeded_at=succeeded,
            last_failed_at=failed,
            last_run_at=last,
        )
    return found


def _freshness_from_hourly(
    rows: Iterable[RunBucket], channel_ids: frozenset[str] | None
) -> dict[str, Freshness]:
    found: dict[str, Freshness] = {}
    for row in rows:
        if not _keeps_channel(row.channel_id, channel_ids):
            continue
        current = found.get(row.channel_id)
        succeeded = current.last_succeeded_at if current else None
        failed = current.last_failed_at if current else None
        last = current.last_run_at if current else None
        if row.succeeded:
            succeeded = _later(succeeded, row.bucket_start)
        if row.failed:
            failed = _later(failed, row.bucket_start)
        if row.succeeded or row.failed or row.cancelled or row.skipped:
            last = _later(last, row.bucket_start)
        found[row.channel_id] = Freshness(
            channel_id=row.channel_id,
            last_succeeded_at=succeeded,
            last_failed_at=failed,
            last_run_at=last,
        )
    return found


def _empty_slices() -> HealthSlices:
    return HealthSlices(runs=(), errors=(), failed_nodes=(), inbound=(), freshness=())


def _fact_from_row(row: ChannelRunFactRow) -> RunFact:
    return RunFact(
        job_id=row.job_id,
        channel_id=row.channel_id,
        finished_at=row.finished_at,
        trigger_kind=row.trigger_kind,
        status=row.status,
        outcome=row.outcome,
        duration_ms=int(row.duration_ms),
        error_code=row.error_code,
        failed_node_id=row.failed_node_id,
        rows_inserted=int(row.rows_inserted),
        rows_updated=int(row.rows_updated),
        rows_deleted=int(row.rows_deleted),
        rows_unchanged=int(row.rows_unchanged),
        target=row.target or "published",
        retry_pending=bool(row.retry_pending),
    )


def _bucket_from_hourly(row: ChannelRunStatsHourlyRow) -> RunBucket:
    return RunBucket(
        bucket_start=row.hour,
        channel_id=row.channel_id,
        trigger_kind=row.trigger_kind,
        succeeded=int(row.succeeded_count),
        failed=int(row.failed_count),
        cancelled=int(row.cancelled_count),
        skipped=int(row.skipped_count),
        duration_buckets=_as_buckets(row.duration_buckets),
        rows_inserted=int(row.rows_inserted),
        rows_updated=int(row.rows_updated),
        rows_deleted=int(row.rows_deleted),
        rows_unchanged=int(row.rows_unchanged),
        target=row.target or "published",
        retried=int(row.retried_count),
        error_counts=_counts(row.error_counts),
    )


def _hourly_row(row: RunBucket) -> ChannelRunStatsHourlyRow:
    return ChannelRunStatsHourlyRow(
        hour=row.bucket_start,
        channel_id=row.channel_id,
        target=row.target,
        trigger_kind=row.trigger_kind,
        succeeded_count=row.succeeded,
        failed_count=row.failed,
        retried_count=row.retried,
        cancelled_count=row.cancelled,
        skipped_count=row.skipped,
        duration_buckets=list(row.duration_buckets),
        rows_inserted=row.rows_inserted,
        rows_updated=row.rows_updated,
        rows_deleted=row.rows_deleted,
        rows_unchanged=row.rows_unchanged,
        error_counts=dict(row.error_counts),
    )


class SqlStatsStore:
    def add_fact(self, fact: RunFact, session: Session | None = None) -> bool:
        if session is not None:
            return _insert_fact(session, fact)
        with session_scope() as owned:
            return _insert_fact(owned, fact)

    def count_inbound(
        self, channel_id: str, outcome: str, *, at: datetime | None = None
    ) -> None:
        hour = truncate_hour(at or utc_now())
        with session_scope() as session:
            session.execute(
                pg_insert(ChannelInboundStatsHourlyRow)
                .values(hour=hour, channel_id=channel_id, outcome=outcome, count=1)
                .on_conflict_do_update(
                    index_elements=["hour", "channel_id", "outcome"],
                    set_={"count": ChannelInboundStatsHourlyRow.count + 1},
                )
            )

    def compact_hours(self, since: datetime) -> int:
        start = truncate_hour(since)
        current = truncate_hour(utc_now())
        with session_scope() as session:
            rows = session.scalars(
                select(ChannelRunFactRow).where(
                    ChannelRunFactRow.finished_at >= start,
                    ChannelRunFactRow.finished_at < current,
                )
            ).all()
            built = compact_run_facts(_fact_from_row(row) for row in rows)
            session.execute(
                delete(ChannelRunStatsHourlyRow).where(
                    ChannelRunStatsHourlyRow.hour >= start,
                    ChannelRunStatsHourlyRow.hour < current,
                )
            )
            for row in built:
                session.add(_hourly_row(row))
            return len(built)

    def fact_ids(self, job_ids: Iterable[str]) -> set[str]:
        ids = list(job_ids)
        if not ids:
            return set()
        with session_scope() as session:
            found = session.scalars(
                select(ChannelRunFactRow.job_id).where(ChannelRunFactRow.job_id.in_(ids))
            ).all()
            return set(found)

    def hourly_keys_before(
        self, before: datetime
    ) -> set[tuple[datetime, str, str, str]]:
        cutoff = truncate_hour(before)
        with session_scope() as session:
            rows = session.execute(
                select(
                    ChannelRunStatsHourlyRow.hour,
                    ChannelRunStatsHourlyRow.channel_id,
                    ChannelRunStatsHourlyRow.target,
                    ChannelRunStatsHourlyRow.trigger_kind,
                ).where(ChannelRunStatsHourlyRow.hour < cutoff)
            ).all()
            return {
                (row.hour, row.channel_id, row.target, row.trigger_kind) for row in rows
            }

    def seal_hours_before(self, before: datetime) -> int:
        """Write hour rows for facts older than ``before`` without touching sealed hours."""
        limit = min(truncate_hour(before), truncate_hour(utc_now()))
        with session_scope() as session:
            rows = session.scalars(
                select(ChannelRunFactRow).where(ChannelRunFactRow.finished_at < limit)
            ).all()
            built = compact_run_facts(_fact_from_row(row) for row in rows)
            for row in built:
                stmt = pg_insert(ChannelRunStatsHourlyRow).values(
                    hour=row.bucket_start,
                    channel_id=row.channel_id,
                    target=row.target,
                    trigger_kind=row.trigger_kind,
                    succeeded_count=row.succeeded,
                    failed_count=row.failed,
                    retried_count=row.retried,
                    cancelled_count=row.cancelled,
                    skipped_count=row.skipped,
                    duration_buckets=list(row.duration_buckets),
                    rows_inserted=row.rows_inserted,
                    rows_updated=row.rows_updated,
                    rows_deleted=row.rows_deleted,
                    rows_unchanged=row.rows_unchanged,
                    error_counts=dict(row.error_counts),
                )
                excluded = stmt.excluded
                session.execute(
                    stmt.on_conflict_do_update(
                        index_elements=["hour", "channel_id", "target", "trigger_kind"],
                        set_={
                            "succeeded_count": excluded.succeeded_count,
                            "failed_count": excluded.failed_count,
                            "retried_count": excluded.retried_count,
                            "cancelled_count": excluded.cancelled_count,
                            "skipped_count": excluded.skipped_count,
                            "duration_buckets": excluded.duration_buckets,
                            "rows_inserted": excluded.rows_inserted,
                            "rows_updated": excluded.rows_updated,
                            "rows_deleted": excluded.rows_deleted,
                            "rows_unchanged": excluded.rows_unchanged,
                            "error_counts": excluded.error_counts,
                        },
                    )
                )
            return len(built)

    def purge(self, *, facts_before: datetime, hourly_before: datetime) -> None:
        with session_scope() as session:
            session.execute(
                delete(ChannelRunFactRow).where(
                    ChannelRunFactRow.finished_at < facts_before
                )
            )
            session.execute(
                delete(ChannelRunStatsHourlyRow).where(
                    ChannelRunStatsHourlyRow.hour < hourly_before
                )
            )
            session.execute(
                delete(ChannelInboundStatsHourlyRow).where(
                    ChannelInboundStatsHourlyRow.hour < hourly_before
                )
            )

    def list_facts(
        self, *, since: datetime, channel_ids: frozenset[str] | None
    ) -> tuple[RunFact, ...]:
        if channel_ids is not None and not channel_ids:
            return ()
        with session_scope() as session:
            stmt = select(ChannelRunFactRow).where(
                ChannelRunFactRow.finished_at >= since
            )
            if channel_ids is not None:
                stmt = stmt.where(ChannelRunFactRow.channel_id.in_(channel_ids))
            return tuple(_fact_from_row(row) for row in session.scalars(stmt).all())

    def read_slices(
        self,
        *,
        channel_ids: frozenset[str] | None,
        since: datetime,
        bucket: str,
    ) -> HealthSlices:
        if channel_ids is not None and not channel_ids:
            return _empty_slices()
        now = utc_now()
        current = truncate_hour(now)
        with session_scope() as session:
            fact_stmt = select(ChannelRunFactRow).where(
                ChannelRunFactRow.finished_at >= since
            )
            hour_stmt = select(ChannelRunStatsHourlyRow).where(
                ChannelRunStatsHourlyRow.hour >= since,
                ChannelRunStatsHourlyRow.hour < current,
            )
            inbound_stmt = select(ChannelInboundStatsHourlyRow).where(
                ChannelInboundStatsHourlyRow.hour >= truncate_hour(since),
                ChannelInboundStatsHourlyRow.hour <= current,
            )
            if channel_ids is not None:
                fact_stmt = fact_stmt.where(
                    ChannelRunFactRow.channel_id.in_(channel_ids)
                )
                hour_stmt = hour_stmt.where(
                    ChannelRunStatsHourlyRow.channel_id.in_(channel_ids)
                )
                inbound_stmt = inbound_stmt.where(
                    ChannelInboundStatsHourlyRow.channel_id.in_(channel_ids)
                )
            fact_rows = [_fact_from_row(row) for row in session.scalars(fact_stmt).all()]
            hourly_rows = [
                _bucket_from_hourly(row) for row in session.scalars(hour_stmt).all()
            ]
            inbound = tuple(
                CountSlice(channel_id=row.channel_id, key=row.outcome, count=int(row.count))
                for row in session.scalars(inbound_stmt).all()
            )
            if channel_ids is None:
                fact_source = session.scalars(select(ChannelRunFactRow)).all()
                hourly_source = session.scalars(select(ChannelRunStatsHourlyRow)).all()
            else:
                fact_source = session.scalars(
                    select(ChannelRunFactRow).where(
                        ChannelRunFactRow.channel_id.in_(channel_ids)
                    )
                ).all()
                hourly_source = session.scalars(
                    select(ChannelRunStatsHourlyRow).where(
                        ChannelRunStatsHourlyRow.channel_id.in_(channel_ids)
                    )
                ).all()
            fresh_facts = [_fact_from_row(row) for row in fact_source]
            fresh_hourly = [_bucket_from_hourly(row) for row in hourly_source]
        errors, nodes = _errors_for_window(fact_rows, hourly_rows)
        return HealthSlices(
            runs=_stitch_runs(hourly_rows, fact_rows, since=since, bucket=bucket, now=now),
            errors=errors,
            failed_nodes=nodes,
            inbound=inbound,
            freshness=_merge_freshness(
                _freshness_from_facts(fresh_facts, channel_ids),
                _freshness_from_hourly(fresh_hourly, channel_ids),
            ),
        )

    def summarize_published_activity(
        self, channel_ids: frozenset[str], *, since: datetime
    ) -> dict[str, tuple[int, int]]:
        if not channel_ids:
            return {}
        now = utc_now()
        current = truncate_hour(now)
        with session_scope() as session:
            fact_stmt = select(ChannelRunFactRow).where(
                ChannelRunFactRow.finished_at >= since,
                ChannelRunFactRow.channel_id.in_(channel_ids),
            )
            hour_stmt = select(ChannelRunStatsHourlyRow).where(
                ChannelRunStatsHourlyRow.hour >= since,
                ChannelRunStatsHourlyRow.hour < current,
                ChannelRunStatsHourlyRow.channel_id.in_(channel_ids),
            )
            facts = [_fact_from_row(row) for row in session.scalars(fact_stmt).all()]
            hourly = [
                _bucket_from_hourly(row) for row in session.scalars(hour_stmt).all()
            ]
        return summarize_published_activity_from(hourly, facts, since=since, now=now)


def _insert_fact(session: Session, fact: RunFact) -> bool:
    stmt = (
        pg_insert(ChannelRunFactRow)
        .values(
            job_id=fact.job_id,
            channel_id=fact.channel_id,
            finished_at=fact.finished_at,
            trigger_kind=fact.trigger_kind,
            status=fact.status,
            outcome=fact.outcome,
            duration_ms=fact.duration_ms,
            error_code=fact.error_code,
            failed_node_id=fact.failed_node_id,
            rows_inserted=fact.rows_inserted,
            rows_updated=fact.rows_updated,
            rows_deleted=fact.rows_deleted,
            rows_unchanged=fact.rows_unchanged,
            target=fact.target,
            retry_pending=fact.retry_pending,
        )
        .on_conflict_do_nothing(index_elements=["job_id"])
        .returning(ChannelRunFactRow.job_id)
    )
    return session.execute(stmt).first() is not None


_memory: MemoryStatsStore | None = None
_lock = threading.Lock()


def get_stats_store() -> MemoryStatsStore | SqlStatsStore:
    settings = get_settings()
    if settings.store_backend == "memory":
        global _memory
        with _lock:
            if _memory is None:
                _memory = MemoryStatsStore()
            return _memory
    return SqlStatsStore()


def reset_stats_store() -> None:
    global _memory
    with _lock:
        _memory = None
