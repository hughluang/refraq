"""Celery tasks for channel_run Jobs and Data Channel system schedules."""

from __future__ import annotations

import logging
from datetime import timedelta

from celery import shared_task

from backend.channel.dataset_registry import (
    drop_datasets_for_due_runs,
    drop_expired_datasets,
    drop_orphan_dataset_tables,
    get_dataset_store,
    seal_dataset_expiry,
    seal_unsealed_terminal_datasets,
)
from backend.channel.inbound_dedup import get_inbound_dedup_store
from backend.channel.inbound_rejections import get_inbound_rejection_store
from backend.channel.parameters import (
    DEDUP_SCHEDULE_KEY,
    DEDUP_TASK_NAME,
    REJECTION_SCHEDULE_KEY,
    REJECTION_TASK_NAME,
    RUN_RECORD_SCHEDULE_KEY,
    RUN_RECORD_TASK_NAME,
    channel_run_record_retention_days,
    inbound_rejection_retention_days,
)
from backend.channel.run_store import get_run_store, note_killed_run as _store_note_killed_run
from backend.channel.stats import maintain_channel_stats
from backend.core.time import utc_now
from backend.jobs.store import TERMINAL, get_job_store, mark_cancelled, mark_failed
from backend.jobs.supervise import supervise
from backend.worker.duties import execute_system_duty, register_duty_effect

logger = logging.getLogger(__name__)


@shared_task(name="backend.channel.tasks.run_job")
def run_job(job_id: str) -> dict[str, str]:
    try:
        result = supervise(job_id, "backend.channel.runner:run_channel_job")
        if result.get("status") in {"cancelled", "failed"}:
            settle_orphaned_subchannel_runs(job_id)
        seal_dataset_expiry(job_id)
        _release_settled_inbound_dedup(job_id, result.get("status"))
        return result
    except Exception as exc:  # noqa: BLE001
        current = get_job_store().get(job_id)
        logger.exception("channel_run failed")
        if current is not None and current.status not in TERMINAL:
            summary = str(exc)[:400]
            mark_failed(job_id, error_code="JOB_EXECUTION_FAILED", error_summary=summary)
            settle_orphaned_subchannel_runs(job_id)
            seal_dataset_expiry(job_id)
            _release_settled_inbound_dedup(job_id, "failed")
            return {"status": "failed"}
        if current is not None and current.status in TERMINAL:
            settle_orphaned_subchannel_runs(job_id)
            seal_dataset_expiry(job_id)
            _release_settled_inbound_dedup(job_id, current.status)
        raise


def settle_orphaned_subchannel_runs(root_job_id: str) -> None:
    """Settle non-terminal child channel_run Jobs when their root Job is terminal."""
    jobs = get_job_store()
    root_job = jobs.get(root_job_id)
    if root_job is None or root_job.status not in TERMINAL:
        return
    if root_job.status == "cancelled" or root_job.error_code == "JOB_WORKER_LOST":
        _store_note_killed_run(root_job_id)
    error_code = root_job.error_code or "JOB_WORKER_LOST"
    error_summary = (
        root_job.error_summary or "Worker lost before sub-channel run finished"
    )
    for child in get_run_store().list_runs_for_root(root_job_id):
        if child.job_id == root_job_id:
            continue
        record = jobs.get(child.job_id)
        if record is None or record.status in TERMINAL:
            continue
        _store_note_killed_run(child.job_id)
        if root_job.status == "cancelled":
            mark_cancelled(child.job_id)
        else:
            mark_failed(
                child.job_id,
                error_code=error_code,
                error_summary=error_summary,
            )


def _release_settled_inbound_dedup(job_id: str, status: object) -> None:
    """Drop an unanswered event id once its run is terminal.

    A keeping policy may already have deleted the Job row. The dedup record
    still names that job, and an answered record is left in place.
    """
    if status in {"queued", "running"}:
        return
    get_inbound_dedup_store().release_unanswered(job_id)


def purge_expired_run_records() -> int:
    """Delete terminal channel run records older than the retention parameter.

    First seal any still-null dataset whose job is terminal, drop dataset
    tables that are due, and drop tables owned by runs about to be deleted.
    Node executions go with the run. Jobs stay. ``ds_*`` tables with no
    loading or ready registry row are dropped after the run records.
    ``dropped`` registry rows older than the same retention are deleted last.
    """
    maintain_channel_stats()
    runs = get_run_store()
    seal_unsealed_terminal_datasets()
    now = utc_now()
    drop_expired_datasets(now)
    cutoff = now - timedelta(days=channel_run_record_retention_days())
    drop_datasets_for_due_runs(cutoff)
    deleted = runs.delete_expired_terminal_runs(cutoff)
    drop_orphan_dataset_tables()
    get_dataset_store().delete_dropped_before(cutoff)
    return deleted


def _purge_run_records() -> dict[str, int]:
    return {"deleted": purge_expired_run_records()}


@shared_task(name=RUN_RECORD_TASK_NAME)
def purge_run_records() -> dict[str, object]:
    return execute_system_duty(RUN_RECORD_SCHEDULE_KEY)


def purge_expired_inbound_rejections() -> int:
    """Delete inbound rejections older than the retention parameter."""
    cutoff = utc_now() - timedelta(days=inbound_rejection_retention_days())
    return get_inbound_rejection_store().delete_received_before(cutoff)


def _purge_inbound_rejections() -> dict[str, int]:
    return {"deleted": purge_expired_inbound_rejections()}


@shared_task(name=REJECTION_TASK_NAME)
def purge_inbound_rejections() -> dict[str, object]:
    return execute_system_duty(REJECTION_SCHEDULE_KEY)


def _purge_inbound_dedup() -> dict[str, int]:
    """Delete dedup records whose window has elapsed.

    The window is stored on the record. Run-keeping settings do not apply.
    """
    return {"deleted": get_inbound_dedup_store().delete_expired(utc_now())}


@shared_task(name=DEDUP_TASK_NAME)
def purge_inbound_dedup() -> dict[str, object]:
    return execute_system_duty(DEDUP_SCHEDULE_KEY)


register_duty_effect(RUN_RECORD_SCHEDULE_KEY, _purge_run_records)
register_duty_effect(REJECTION_SCHEDULE_KEY, _purge_inbound_rejections)
register_duty_effect(DEDUP_SCHEDULE_KEY, _purge_inbound_dedup)
