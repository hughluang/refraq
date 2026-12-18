"""Record one fact per terminal channel_run Job, and count inbound admissions.

The fact is written from the Job terminal observer, before keeping settings
delete the run. The hour table is rebuilt from facts by the retention task.
The same task records a terminal Job that finished before the observer existed,
then seals hours that are about to lose their facts.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.channel.models import ChannelRow
from backend.channel.parameters import (
    channel_run_facts_retention_days,
    channel_run_stats_retention_days,
)
from backend.channel.query_stats import QueryTotals
from backend.channel.run_store import execution_totals, get_run_store
from backend.channel.stats_store import RunFact, get_stats_store, truncate_hour
from backend.core.config import get_settings
from backend.core.db import session_scope
from backend.core.time import utc_now
from backend.jobs.store import JobRecord, get_job_store, register_terminal_observer

__all__ = ["count_inbound", "maintain_channel_stats"]

logger = logging.getLogger(__name__)


def _clip(value: str | None, limit: int, default: str) -> str:
    if not isinstance(value, str) or not value:
        return default
    return value[:limit]


def _millis(start: datetime | None, end: datetime | None) -> int:
    if start is None or end is None:
        return 0
    return max(0, int((end - start).total_seconds() * 1000))


def _channel_id(record: JobRecord, run: object) -> str | None:
    if run is not None:
        channel_id = getattr(run, "channel_id", None)
        if isinstance(channel_id, str) and channel_id:
            return channel_id
    raw = (record.input or {}).get("channel_id")
    if isinstance(raw, str) and raw:
        return raw
    return None


def _facts_from_job(record: JobRecord) -> tuple[RunFact, dict[str, QueryTotals]] | None:
    from backend.channel.recovery import retry_still_due

    runs = get_run_store()
    run = runs.get_run(record.id)
    channel_id = _channel_id(record, run)
    if channel_id is None:
        return None
    totals, queries = execution_totals(
        run.graph if run is not None else None,
        runs.list_executions(record.id) if run is not None else [],
    )
    finished = record.finished_at or utc_now()
    anchor = record.started_at or record.created_at
    outcome = getattr(run, "outcome", None) if run is not None else None
    if not isinstance(outcome, str) or not outcome:
        outcome = None
    else:
        outcome = outcome[:16]
    failed_node = getattr(run, "failed_node_id", None) if run is not None else None
    if not isinstance(failed_node, str) or not failed_node:
        failed_node = None
    fact = RunFact(
        job_id=record.id,
        channel_id=channel_id[:64],
        finished_at=finished,
        trigger_kind=_clip(record.trigger_kind, 32, "unknown"),
        status=_clip(record.status, 16, "failed"),
        outcome=outcome,
        duration_ms=_millis(anchor, finished),
        error_code=record.error_code[:64] if record.error_code else None,
        failed_node_id=failed_node[:64] if failed_node else None,
        rows_inserted=totals["inserted"],
        rows_updated=totals["updated"],
        rows_deleted=totals["deleted"],
        rows_unchanged=totals["unchanged"],
        target=_run_target(record, run),
        version=run.version if run is not None else None,
        retry_pending=retry_still_due(record, run),
    )
    return fact, queries


def _observe_channel_run_terminal(record: JobRecord, session: Session | None) -> None:
    """Insert one fact for a channel_run Job that just became terminal."""
    facts = _facts_from_job(record)
    if facts is None:
        logger.warning("channel run %s has no channel id; fact skipped", record.id)
        return
    fact, queries = facts
    get_stats_store().add_fact(fact, session, queries=queries)


def _run_target(record: JobRecord, run: Any) -> str:
    raw = getattr(run, "target", None) if run is not None else None
    if raw not in ("published", "draft"):
        raw = (record.input or {}).get("target")
    return raw if raw in ("published", "draft") else "published"


def _input_channel(record: JobRecord) -> str | None:
    raw = (record.input or {}).get("channel_id")
    if isinstance(raw, str) and raw:
        return raw[:64]
    return None


def _live_channel_ids() -> set[str] | None:
    """Channel ids the fact foreign key will accept. Memory does not enforce it."""
    if get_settings().store_backend == "memory":
        return None
    with session_scope() as session:
        return set(session.scalars(select(ChannelRow.id)).all())


def _record_missing_facts(facts_start: datetime, hourly_start: datetime) -> None:
    """Insert facts for terminal Jobs the observer never saw.

    A Job older than the facts window is skipped once its hour is already
    sealed, so deleting the fact does not make the next pass insert it again.
    """
    jobs = get_job_store().list_terminal_since(kind="channel_run", since=hourly_start)
    if not jobs:
        return
    store = get_stats_store()
    known = store.fact_ids(job.id for job in jobs)
    sealed = store.hourly_keys_before(facts_start)
    channels = _live_channel_ids()
    for job in jobs:
        if job.id in known or job.finished_at is None:
            continue
        hinted = _input_channel(job)
        trigger = _clip(job.trigger_kind, 32, "unknown")
        hinted_target = (job.input or {}).get("target")
        if hinted_target not in ("published", "draft"):
            hinted_target = "published"
        if (
            job.finished_at < facts_start
            and hinted is not None
            and (truncate_hour(job.finished_at), hinted, hinted_target, trigger)
            in sealed
        ):
            continue
        if channels is not None and hinted is not None and hinted not in channels:
            continue
        facts = _facts_from_job(job)
        if facts is None:
            logger.warning("channel run %s has no channel id; fact skipped", job.id)
            continue
        fact, queries = facts
        if channels is not None and fact.channel_id not in channels:
            continue
        if (
            fact.finished_at < facts_start
            and (
                truncate_hour(fact.finished_at),
                fact.channel_id,
                fact.target,
                fact.trigger_kind,
            )
            in sealed
        ):
            continue
        store.add_fact(fact, queries=queries)


def count_inbound(channel_id: str, outcome: str, *, at: datetime) -> None:
    """Count one inbound admission. A stats failure does not fail the HTTP call."""
    try:
        get_stats_store().count_inbound(channel_id, outcome, at=at)
    except Exception:
        logger.exception("inbound count failed for channel %s", channel_id)


def maintain_channel_stats() -> None:
    """Record missing facts, seal old hours, rebuild recent hours, then purge.

    The facts cutoff is the start of the UTC hour that contains ``now`` minus
    the facts retention. Compaction rebuilds only complete hours inside that
    window. Older hours are sealed from the facts that are about to be deleted
    and are not rebuilt once those facts are gone.
    """
    now = utc_now()
    facts_start = truncate_hour(now - timedelta(days=channel_run_facts_retention_days()))
    hourly_start = truncate_hour(
        now - timedelta(days=channel_run_stats_retention_days())
    )
    store = get_stats_store()
    _record_missing_facts(facts_start, hourly_start)
    store.seal_hours_before(facts_start)
    store.compact_hours(facts_start)
    store.purge(facts_before=facts_start, hourly_before=hourly_start)


register_terminal_observer("channel_run", _observe_channel_run_terminal)
