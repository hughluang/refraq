"""Record one fact per terminal channel_run Job, and count inbound admissions.

The fact is written from the Job terminal observer, before keeping settings
delete the run. The hour table is rebuilt from facts by the retention task.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from backend.channel.parameters import (
    channel_run_facts_retention_days,
    channel_run_stats_retention_days,
)
from backend.channel.run_store import get_run_store
from backend.channel.stats_store import RunFact, get_stats_store
from backend.core.time import utc_now
from backend.jobs.store import JobRecord, register_terminal_observer

__all__ = ["count_inbound", "maintain_channel_stats"]

logger = logging.getLogger(__name__)

_ZERO = {
    "inserted": 0,
    "updated": 0,
    "deleted": 0,
    "unchanged": 0,
}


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


def _observe_channel_run_terminal(record: JobRecord, session: Session | None) -> None:
    """Insert one fact for a channel_run Job that just became terminal."""
    runs = get_run_store()
    run = runs.get_run(record.id)
    channel_id = _channel_id(record, run)
    if channel_id is None:
        logger.warning("channel run %s has no channel id; fact skipped", record.id)
        return
    totals = runs.write_totals(record.id) if run is not None else dict(_ZERO)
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
    get_stats_store().add_fact(
        RunFact(
            job_id=record.id,
            channel_id=channel_id[:64],
            finished_at=finished,
            trigger_kind=_clip(record.trigger_kind, 32, "unknown"),
            status=_clip(record.status, 16, "failed"),
            outcome=outcome,
            duration_ms=_millis(anchor, finished),
            error_code=record.error_code[:64] if record.error_code else None,
            failed_node_id=failed_node[:64] if failed_node else None,
            rows_inserted=int(totals.get("inserted", 0)),
            rows_updated=int(totals.get("updated", 0)),
            rows_deleted=int(totals.get("deleted", 0)),
            rows_unchanged=int(totals.get("unchanged", 0)),
        ),
        session,
    )


def count_inbound(channel_id: str, outcome: str) -> None:
    """Count one inbound admission. A stats failure does not fail the HTTP call."""
    try:
        get_stats_store().count_inbound(channel_id, outcome[:64])
    except Exception:
        logger.exception("inbound count failed for channel %s", channel_id)


def maintain_channel_stats() -> None:
    """Rebuild complete hours still covered by facts, then drop expired rows.

    Compaction runs before the fact purge. Passing a start older than the
    retained facts would erase hour rows that no longer have facts behind them.
    """
    now = utc_now()
    facts_start = now - timedelta(days=channel_run_facts_retention_days())
    hourly_start = now - timedelta(days=channel_run_stats_retention_days())
    store = get_stats_store()
    store.compact_hours(facts_start)
    store.purge(facts_before=facts_start, hourly_before=hourly_start)


register_terminal_observer("channel_run", _observe_channel_run_terminal)
