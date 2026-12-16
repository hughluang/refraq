"""Entity Monitoring reads for the two Access Store adapters."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import datetime

from sqlalchemy import case, func, select, text, tuple_
from sqlalchemy.orm import Session

from backend.core.time import UTC, UtcDateTime
from backend.entity.access.models import LAST_SUCCESSFUL_WRITE_PREDICATE_SQL
from backend.entity.access.models import EntityAccessLogRow as Log
from backend.entity.access.records import (
    OUTCOME_OK,
    WRITE_VERBS,
    AccessLogRecord,
    ActorUsageCount,
    LogHourlyBucket,
    LogVerbOutcomeCount,
    McpEntityLogCount,
    MonitoringEntityFacts,
    MonitoringFleetFacts,
    MonitoringMcpFacts,
    SqlDigestCount,
)

_TOP_CONSUMERS = 10
_TOP_ENTITIES = 10
_TOP_DIGESTS = 20


def _p95_at(values: list[int]) -> int:
    return sorted(values)[math.ceil(len(values) * 0.95) - 1]


def _p95(values: list[int]) -> int | None:
    return _p95_at(values) if values else None


def _window_and_writes(
    logs: Sequence[AccessLogRecord], wanted: set[str], since: datetime
) -> tuple[list[AccessLogRecord], dict[str, datetime]]:
    window = []
    latest: dict[str, datetime] = {}
    for log in logs:
        if log.entity_id not in wanted:
            continue
        if log.created_at >= since:
            window.append(log)
        if (
            log.outcome_code == OUTCOME_OK
            and log.verb in WRITE_VERBS
            and (
                (log.row_count or 0) > 0
                or (log.verb == "channel-write" and (log.unchanged_rows or 0) > 0)
            )
        ):
            previous = latest.get(log.entity_id)
            if previous is None or previous < log.created_at:
                latest[log.entity_id] = log.created_at
    return window, latest


def _counts(rows: Iterable[LogVerbOutcomeCount]) -> tuple[LogVerbOutcomeCount, ...]:
    # Detail rows have an extra hour dimension. Fold them into the same counts
    # the pillar evaluator consumes for the fleet.
    totals: dict[tuple[str, str, str, str], tuple[int, int]] = {}
    for row in rows:
        key = row.entity_id, row.verb, row.outcome_code, row.surface
        calls, volume = totals.get(key, (0, 0))
        totals[key] = calls + row.count, volume + row.row_sum
    return tuple(
        LogVerbOutcomeCount(eid, verb, outcome, calls, volume, surface)
        for (eid, verb, outcome, surface), (calls, volume) in sorted(totals.items())
    )


def _memory_counts(logs: list[AccessLogRecord]) -> tuple[LogVerbOutcomeCount, ...]:
    return _counts(
        LogVerbOutcomeCount(
            log.entity_id,
            log.verb,
            log.outcome_code,
            1,
            log.row_count or 0,
            log.surface,
        )
        for log in logs
    )


def _hourly(
    groups: Iterable[tuple[datetime, str, int]],
) -> tuple[LogHourlyBucket, ...]:
    totals: dict[datetime, tuple[int, int]] = {}
    for hour, outcome, count in groups:
        calls, errors = totals.get(hour, (0, 0))
        totals[hour] = (
            calls + count,
            errors + (0 if outcome == OUTCOME_OK else count),
        )
    return tuple(
        LogHourlyBucket(hour, calls, errors)
        for hour, (calls, errors) in sorted(totals.items())
    )


def _actors(logs: list[AccessLogRecord]) -> tuple[ActorUsageCount, ...]:
    totals: dict[tuple[str, str | None], tuple[int, int, int]] = {}
    for log in logs:
        key = log.user_id, log.pat_id
        calls, errors, rows = totals.get(key, (0, 0, 0))
        if log.verb not in WRITE_VERBS:
            rows += log.row_count or 0
        totals[key] = calls + 1, errors + (log.outcome_code != OUTCOME_OK), rows
    ranked = sorted(
        (ActorUsageCount(*key, *counts) for key, counts in totals.items()),
        key=lambda a: (-a.calls, a.user_id, a.pat_id is not None, a.pat_id),
    )
    return tuple(ranked[:_TOP_CONSUMERS])


def memory_fleet(
    logs: Sequence[AccessLogRecord], wanted: set[str], since: datetime
) -> MonitoringFleetFacts:
    window, latest = _window_and_writes(logs, wanted, since)
    durations: dict[str, list[int]] = defaultdict(list)
    for log in window:
        if log.duration_ms is not None:
            durations[log.entity_id].append(log.duration_ms)
    return MonitoringFleetFacts(
        counts=_memory_counts(window),
        p95_overall_ms=_p95([ms for group in durations.values() for ms in group]),
        p95_by_entity_ms={eid: _p95_at(group) for eid, group in durations.items()},
        last_write_ok_by_entity=latest,
        actors=_actors(window),
    )


def memory_entity(
    logs: Sequence[AccessLogRecord], entity_id: str, since: datetime
) -> MonitoringEntityFacts:
    window, latest = _window_and_writes(logs, {entity_id}, since)
    return MonitoringEntityFacts(
        counts=_memory_counts(window),
        p95_ms=_p95([log.duration_ms for log in window if log.duration_ms is not None]),
        last_write_at=latest.get(entity_id),
        actors=_actors(window),
        hourly=_hourly(
            (
                log.created_at.astimezone(UTC).replace(
                    minute=0, second=0, microsecond=0
                ),
                log.outcome_code,
                1,
            )
            for log in window
        ),
    )


def memory_mcp(
    logs: Sequence[AccessLogRecord], wanted: set[str], since: datetime
) -> MonitoringMcpFacts:
    entities: dict[str, tuple[int, int]] = {}
    digests: dict[str, list[AccessLogRecord]] = defaultdict(list)
    for log in logs:
        if log.verb != "sql" or log.entity_id not in wanted or log.created_at < since:
            continue
        calls, errors = entities.get(log.entity_id, (0, 0))
        entities[log.entity_id] = calls + 1, errors + (log.outcome_code != OUTCOME_OK)
        if log.sql_sha256 is not None:
            digests[log.sql_sha256].append(log)

    def summarize(key: str) -> SqlDigestCount:
        group = digests[key]
        durations = [r.duration_ms for r in group if r.duration_ms is not None]
        return SqlDigestCount(
            key,
            max(
                (r.statement_summary for r in group if r.statement_summary is not None),
                default=None,
            ),
            len(group),
            sum(r.outcome_code != OUTCOME_OK for r in group),
            round(sum(durations) / len(durations)) if durations else None,
        )

    ranked = sorted(entities, key=lambda eid: (-entities[eid][0], eid))
    keys = sorted(digests, key=lambda key: (-len(digests[key]), key))
    return MonitoringMcpFacts(
        entities=tuple(
            McpEntityLogCount(eid, *entities[eid]) for eid in ranked[:_TOP_ENTITIES]
        ),
        sql_digests=tuple(summarize(key) for key in keys[:_TOP_DIGESTS]),
    )


# The only bind is the visible ID array. A generic plan must also be able to
# prove that each lateral probe satisfies the partial index predicate.
_LAST_WRITES = text(f"""
    SELECT wanted.entity_id, latest.created_at
    FROM unnest(CAST(:entity_ids AS varchar[])) AS wanted(entity_id)
    CROSS JOIN LATERAL (
        SELECT created_at
        FROM entity_access_logs
        WHERE entity_access_logs.entity_id = wanted.entity_id
          AND {LAST_SUCCESSFUL_WRITE_PREDICATE_SQL}
        ORDER BY created_at DESC
        LIMIT 1
    ) AS latest
""").columns(created_at=UtcDateTime())


def _last_writes(session: Session, wanted: list[str]) -> dict[str, datetime]:
    rows = session.execute(_LAST_WRITES, {"entity_ids": wanted})
    return {row.entity_id: row.created_at for row in rows}


_ERRORS = func.count().filter(Log.outcome_code != OUTCOME_OK)
_P95 = func.percentile_disc(0.95).within_group(Log.duration_ms)
_DIMENSIONS = (Log.entity_id, Log.verb, Log.outcome_code, Log.surface)
_TOTALS = (
    func.count().label("calls"),
    func.coalesce(func.sum(Log.row_count), 0).label("volume"),
)


def _sql_actors(
    session: Session, wanted: list[str], since: datetime
) -> tuple[ActorUsageCount, ...]:
    reads = case((Log.verb.in_(tuple(WRITE_VERBS)), 0), else_=Log.row_count)
    rows = session.execute(
        select(
            Log.user_id,
            Log.pat_id,
            func.count(),
            _ERRORS,
            func.coalesce(func.sum(reads), 0),
        )
        .where(Log.entity_id.in_(wanted), Log.created_at >= since)
        .group_by(Log.user_id, Log.pat_id)
        .order_by(func.count().desc(), Log.user_id, Log.pat_id.nulls_first())
        .limit(_TOP_CONSUMERS)
    )
    return tuple(ActorUsageCount(*row) for row in rows)


def sql_fleet(
    session: Session, entity_ids: Sequence[str], since: datetime
) -> MonitoringFleetFacts:
    wanted = list(dict.fromkeys(entity_ids))
    filters = (Log.entity_id.in_(wanted), Log.created_at >= since)
    rows = session.execute(
        select(*_DIMENSIONS, *_TOTALS).where(*filters).group_by(*_DIMENSIONS)
    )
    counts = _counts(
        LogVerbOutcomeCount(eid, verb, outcome, calls, volume, surface)
        for eid, verb, outcome, surface, calls, volume in rows
    )
    percentiles = session.execute(
        select(Log.entity_id, _P95)
        .where(*filters, Log.duration_ms.is_not(None))
        .group_by(func.grouping_sets(tuple_(Log.entity_id), tuple_()))
    )
    # entity_id is NOT NULL, so only the grand total has a null key.
    by_entity = {eid: ms for eid, ms in percentiles}
    return MonitoringFleetFacts(
        counts=counts,
        p95_overall_ms=by_entity.pop(None, None),
        p95_by_entity_ms=by_entity,
        last_write_ok_by_entity=_last_writes(session, wanted),
        actors=_sql_actors(session, wanted, since),
    )


def sql_entity(
    session: Session, entity_id: str, since: datetime
) -> MonitoringEntityFacts:
    filters = (Log.entity_id == entity_id, Log.created_at >= since)
    hour = func.date_trunc("hour", Log.created_at, "UTC").label("hour")
    rows = session.execute(
        select(hour, *_DIMENSIONS, *_TOTALS)
        .where(*filters)
        .group_by(hour, *_DIMENSIONS)
    ).all()
    return MonitoringEntityFacts(
        counts=_counts(
            LogVerbOutcomeCount(
                entity_id, r.verb, r.outcome_code, r.calls, r.volume, r.surface
            )
            for r in rows
        ),
        hourly=_hourly((r.hour, r.outcome_code, r.calls) for r in rows),
        p95_ms=session.scalar(
            select(_P95).where(*filters, Log.duration_ms.is_not(None))
        ),
        last_write_at=_last_writes(session, [entity_id]).get(entity_id),
        actors=_sql_actors(session, [entity_id], since),
    )


def sql_mcp(
    session: Session, entity_ids: Sequence[str], since: datetime
) -> MonitoringMcpFacts:
    wanted = list(dict.fromkeys(entity_ids))
    filters = (Log.entity_id.in_(wanted), Log.created_at >= since, Log.verb == "sql")
    entities = session.execute(
        select(Log.entity_id, func.count(), _ERRORS)
        .where(*filters)
        .group_by(Log.entity_id)
        .order_by(func.count().desc(), Log.entity_id)
        .limit(_TOP_ENTITIES)
    )
    digests = session.execute(
        select(
            Log.sql_sha256,
            func.max(Log.statement_summary),
            func.count(),
            _ERRORS,
            func.avg(Log.duration_ms),
        )
        .where(*filters, Log.sql_sha256.is_not(None))
        .group_by(Log.sql_sha256)
        .order_by(func.count().desc(), Log.sql_sha256)
        .limit(_TOP_DIGESTS)
    )
    return MonitoringMcpFacts(
        entities=tuple(McpEntityLogCount(*row) for row in entities),
        sql_digests=tuple(
            SqlDigestCount(
                key,
                summary,
                calls,
                errors,
                round(float(avg)) if avg is not None else None,
            )
            for key, summary, calls, errors, avg in digests
        ),
    )
