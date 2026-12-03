"""Channel health. One read, one shape, for the fleet and for one channel.

Counts and the trend come from compacted hours plus any hour that still only
exists as facts. Error and failed-node rankings come from facts that have not
been purged yet. Rates, the percentile, and the attention list are pure.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from backend.admin.service_health.usage import estimate_p95_from_buckets
from backend.channel.channel_run import schedule_key_for
from backend.channel.checkpoints import get_checkpoint_store
from backend.channel.errors import ChannelNotFound
from backend.channel.recovery import PERSISTENT_FAILURE_STREAK
from backend.channel.stats_store import (
    CountSlice,
    HealthSlices,
    RunBucket,
    get_stats_store,
    truncate_day,
    truncate_hour,
)
from backend.channel.store import ChannelRecord, get_channel_store
from backend.core.time import utc_now
from backend.domains.api import expand_domain_ids
from backend.jobs.store import get_job_store
from backend.worker.schedules import get_schedule_store

__all__ = [
    "ATTENTION_LIMIT",
    "HIGH_FAILURE_MIN_ATTEMPTS",
    "HIGH_FAILURE_RATE",
    "Fleet",
    "One",
    "assemble_health",
    "attention_rows",
    "read_health",
    "success_rate",
    "window_bounds",
]

HIGH_FAILURE_MIN_ATTEMPTS = 3
HIGH_FAILURE_RATE = 0.5
ATTENTION_LIMIT = 8
_ERROR_LIMIT = 8
_NODE_LIMIT = 8
_REASONS = ("persistent_failure", "high_failure_rate", "no_success")


@dataclass(frozen=True, slots=True)
class Fleet:
    domain_id: str | None = None


@dataclass(frozen=True, slots=True)
class One:
    channel_id: str


def window_bounds(window: str, now: datetime) -> tuple[datetime, datetime, str]:
    """Align the left edge to a UTC hour or day so the chart has full buckets.

    ``24h`` is the current hour and the 23 hours before it. ``7d`` and ``30d``
    are the current UTC day and the days before it.
    """
    if window == "24h":
        until = truncate_hour(now)
        return until - timedelta(hours=23), until, "hour"
    if window == "7d":
        until = truncate_day(now)
        return until - timedelta(days=6), until, "day"
    if window == "30d":
        until = truncate_day(now)
        return until - timedelta(days=29), until, "day"
    raise ValueError(window)


def success_rate(succeeded: int, failed: int) -> float | None:
    attempts = succeeded + failed
    if attempts <= 0:
        return None
    return round(succeeded / attempts, 4)


def _bucket_starts(since: datetime, until: datetime, bucket: str) -> list[datetime]:
    step = timedelta(hours=1) if bucket == "hour" else timedelta(days=1)
    points: list[datetime] = []
    cursor = since
    while cursor <= until:
        points.append(cursor)
        cursor = cursor + step
    return points


def _population(channels: list[ChannelRecord]) -> dict[str, int]:
    return {
        "total": len(channels),
        "active": sum(1 for channel in channels if channel.active),
        "inactive": sum(1 for channel in channels if not channel.active),
        "never_published": sum(
            1 for channel in channels if channel.published_version_number is None
        ),
        "draft_ahead": sum(1 for channel in channels if channel.draft_ahead),
    }


def _sum_runs(rows: list[RunBucket]) -> dict[str, int]:
    totals = {
        "succeeded": 0,
        "failed": 0,
        "cancelled": 0,
        "skipped": 0,
        "rows_inserted": 0,
        "rows_updated": 0,
        "rows_deleted": 0,
        "rows_unchanged": 0,
    }
    for row in rows:
        totals["succeeded"] += row.succeeded
        totals["failed"] += row.failed
        totals["cancelled"] += row.cancelled
        totals["skipped"] += row.skipped
        totals["rows_inserted"] += row.rows_inserted
        totals["rows_updated"] += row.rows_updated
        totals["rows_deleted"] += row.rows_deleted
        totals["rows_unchanged"] += row.rows_unchanged
    return totals


def _merged_buckets(rows: list[RunBucket]) -> list[int]:
    width = 0
    for row in rows:
        width = max(width, len(row.duration_buckets))
    merged = [0] * width
    for row in rows:
        for index, count in enumerate(row.duration_buckets):
            merged[index] += count
    return merged


def attention_rows(
    channels: list[ChannelRecord],
    by_channel: dict[str, dict[str, int]],
    *,
    limit: int = ATTENTION_LIMIT,
) -> list[dict[str, Any]]:
    """One reason per channel. Persistent failure wins, then a high failure rate."""
    found: list[tuple[int, int, str, dict[str, Any]]] = []
    for channel in channels:
        counts = by_channel.get(channel.id, {})
        succeeded = int(counts.get("succeeded", 0))
        failed = int(counts.get("failed", 0))
        total = succeeded + failed + int(counts.get("cancelled", 0)) + int(
            counts.get("skipped", 0)
        )
        attempts = succeeded + failed
        reason: str | None = None
        if channel.failure_streak >= PERSISTENT_FAILURE_STREAK:
            reason = "persistent_failure"
        elif (
            attempts >= HIGH_FAILURE_MIN_ATTEMPTS
            and failed / attempts >= HIGH_FAILURE_RATE
        ):
            reason = "high_failure_rate"
        elif channel.active and total > 0 and succeeded == 0:
            reason = "no_success"
        if reason is None:
            continue
        found.append(
            (
                _REASONS.index(reason),
                -failed,
                channel.name,
                {
                    "channel_id": channel.id,
                    "name": channel.name,
                    "reason": reason,
                    "failure_streak": channel.failure_streak,
                    "failed": failed,
                    "succeeded": succeeded,
                    "total": total,
                },
            )
        )
    found.sort(key=lambda item: (item[0], item[1], item[2]))
    return [item[3] for item in found[:limit]]


def _by_trigger(rows: list[RunBucket]) -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, int]] = {}
    for row in rows:
        bucket = grouped.setdefault(
            row.trigger_kind,
            {"total": 0, "succeeded": 0, "failed": 0, "cancelled": 0, "skipped": 0},
        )
        bucket["succeeded"] += row.succeeded
        bucket["failed"] += row.failed
        bucket["cancelled"] += row.cancelled
        bucket["skipped"] += row.skipped
        bucket["total"] += row.succeeded + row.failed + row.cancelled + row.skipped
    ordered = sorted(grouped.items(), key=lambda item: (-item[1]["total"], item[0]))
    return [
        {
            "trigger_kind": kind,
            "total": counts["total"],
            "succeeded": counts["succeeded"],
            "failed": counts["failed"],
            "cancelled": counts["cancelled"],
            "skipped": counts["skipped"],
            "success_rate": success_rate(counts["succeeded"], counts["failed"]),
        }
        for kind, counts in ordered
    ]


def _by_channel(rows: list[RunBucket]) -> dict[str, dict[str, int]]:
    grouped: dict[str, dict[str, int]] = {}
    for row in rows:
        bucket = grouped.setdefault(
            row.channel_id,
            {"succeeded": 0, "failed": 0, "cancelled": 0, "skipped": 0},
        )
        bucket["succeeded"] += row.succeeded
        bucket["failed"] += row.failed
        bucket["cancelled"] += row.cancelled
        bucket["skipped"] += row.skipped
    return grouped


def _trend(rows: list[RunBucket], since: datetime, until: datetime, bucket: str) -> list[dict[str, Any]]:
    by_start: dict[datetime, dict[str, int]] = {}
    for row in rows:
        point = by_start.setdefault(row.bucket_start, {"succeeded": 0, "failed": 0})
        point["succeeded"] += row.succeeded
        point["failed"] += row.failed
    return [
        {
            "bucket_start": start,
            "succeeded": by_start.get(start, {}).get("succeeded", 0),
            "failed": by_start.get(start, {}).get("failed", 0),
        }
        for start in _bucket_starts(since, until, bucket)
    ]


def _top_counts(rows: list[CountSlice], *, limit: int) -> list[dict[str, Any]]:
    grouped: dict[str, int] = {}
    for row in rows:
        grouped[row.key] = grouped.get(row.key, 0) + row.count
    ordered = sorted(grouped.items(), key=lambda item: (-item[1], item[0]))
    return [{"code": key, "count": count} for key, count in ordered[:limit]]


def _inbound(rows: list[CountSlice]) -> list[dict[str, Any]]:
    grouped: dict[str, int] = {}
    for row in rows:
        grouped[row.key] = grouped.get(row.key, 0) + row.count
    ordered = sorted(grouped.items(), key=lambda item: (-item[1], item[0]))
    return [{"outcome": key, "count": count} for key, count in ordered]


def _node_names(channel: ChannelRecord) -> dict[str, str]:
    graph = channel.draft_graph
    if channel.published_version_number is not None:
        versions, _total = get_channel_store().list_versions(
            channel.id, limit=1, offset=0
        )
        if versions:
            graph = versions[0].graph
    nodes = graph.get("nodes") if isinstance(graph, dict) else None
    names: dict[str, str] = {}
    if not isinstance(nodes, list):
        return names
    for node in nodes:
        if not isinstance(node, dict):
            continue
        node_id = node.get("id")
        name = node.get("name")
        if isinstance(node_id, str) and isinstance(name, str) and name:
            names[node_id] = name
    return names


def _failed_nodes(rows: list[CountSlice], names: dict[str, str]) -> list[dict[str, Any]]:
    grouped: dict[str, int] = {}
    for row in rows:
        grouped[row.key] = grouped.get(row.key, 0) + row.count
    ordered = sorted(grouped.items(), key=lambda item: (-item[1], item[0]))
    return [
        {"node_id": node_id, "name": names.get(node_id) or node_id, "count": count}
        for node_id, count in ordered[:_NODE_LIMIT]
    ]


def _occupancy(channel_id: str) -> tuple[int, int]:
    jobs = get_job_store()
    queued, _queued_total = jobs.list(kind="channel_run", status="queued")
    running, _running_total = jobs.list(kind="channel_run", status="running")

    def matches(records: list[Any]) -> int:
        return sum(
            1
            for record in records
            if (record.input or {}).get("channel_id") == channel_id
        )

    return matches(queued), matches(running)


def _next_run_at(channel_id: str) -> datetime | None:
    task = get_schedule_store().get_by_key(schedule_key_for(channel_id))
    if task is None or not task.enabled:
        return None
    return task.next_run_at


def _channel_block(
    channel: ChannelRecord, slices: HealthSlices
) -> dict[str, Any]:
    fresh = next(
        (item for item in slices.freshness if item.channel_id == channel.id),
        None,
    )
    queued, running = _occupancy(channel.id)
    return {
        "id": channel.id,
        "name": channel.name,
        "last_succeeded_at": fresh.last_succeeded_at if fresh else None,
        "last_failed_at": fresh.last_failed_at if fresh else None,
        "last_run_at": fresh.last_run_at if fresh else None,
        "next_run_at": _next_run_at(channel.id),
        "queued": queued,
        "running": running,
        "failure_streak": channel.failure_streak,
        "failed_nodes": _failed_nodes(
            [row for row in slices.failed_nodes if row.channel_id == channel.id],
            _node_names(channel),
        ),
        "checkpoint_advanced_at": get_checkpoint_store().latest_advanced_at(channel.id),
    }


def assemble_health(
    *,
    window: str,
    since: datetime,
    until: datetime,
    bucket: str,
    channels: list[ChannelRecord],
    slices: HealthSlices,
    channel: ChannelRecord | None = None,
) -> dict[str, Any]:
    """Turn stored slices and channel rows into the one health document."""
    known = {item.id for item in channels}
    rows = [row for row in slices.runs if row.channel_id in known]
    totals = _sum_runs(rows)
    errors = _top_counts(
        [row for row in slices.errors if row.channel_id in known],
        limit=_ERROR_LIMIT,
    )
    return {
        "window": window,
        "since": since,
        "until": until,
        "bucket": bucket,
        "population": _population(channels),
        "runs": {
            "total": totals["succeeded"]
            + totals["failed"]
            + totals["cancelled"]
            + totals["skipped"],
            "succeeded": totals["succeeded"],
            "failed": totals["failed"],
            "cancelled": totals["cancelled"],
            "skipped": totals["skipped"],
            "success_rate": success_rate(totals["succeeded"], totals["failed"]),
            "p95_duration_ms": estimate_p95_from_buckets(_merged_buckets(rows)),
            "rows_inserted": totals["rows_inserted"],
            "rows_updated": totals["rows_updated"],
            "rows_deleted": totals["rows_deleted"],
            "rows_unchanged": totals["rows_unchanged"],
        },
        "by_trigger": _by_trigger(rows),
        "inbound": _inbound(
            [row for row in slices.inbound if row.channel_id in known]
        ),
        "trend": _trend(rows, since, until, bucket),
        "errors": errors,
        "attention": attention_rows(channels, _by_channel(rows)),
        "channel": None if channel is None else _channel_block(channel, slices),
    }


def _fleet_channels(scope: Fleet) -> list[ChannelRecord]:
    channels = get_channel_store().list_all_channels()
    if scope.domain_id is None:
        return channels
    domain_ids = expand_domain_ids(scope.domain_id, include_subdomains=True)
    if not domain_ids:
        return []
    return [
        channel
        for channel in channels
        if channel.domain_id is not None and channel.domain_id in domain_ids
    ]


def read_health(scope: Fleet | One, window: str) -> dict[str, Any]:
    """Read health for every visible channel, or for one channel."""
    now = utc_now()
    since, until, bucket = window_bounds(window, now)
    if isinstance(scope, One):
        channel = get_channel_store().get(scope.channel_id)
        if channel is None:
            raise ChannelNotFound()
        channels = [channel]
        channel_ids: frozenset[str] | None = frozenset({channel.id})
    else:
        channels = _fleet_channels(scope)
        channel = None
        channel_ids = None if scope.domain_id is None else frozenset(
            item.id for item in channels
        )
    slices = get_stats_store().read_slices(
        channel_ids=channel_ids, since=since, bucket=bucket
    )
    return assemble_health(
        window=window,
        since=since,
        until=until,
        bucket=bucket,
        channels=channels,
        slices=slices,
        channel=channel,
    )
