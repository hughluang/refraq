"""Dispatch entity table Jobs onto the shared task runtime."""

from __future__ import annotations

from backend.entity.kinds import ENTITY_TABLE_KINDS
from backend.entity.tasks import run_job
from backend.jobs.store import (
    JobRecord,
    get_job_store,
    set_celery_task_id,
)

IN_FLIGHT = frozenset({"queued", "running"})

__all__ = [
    "dispatch_entity_job",
    "find_inflight_entity_table_job",
]


def find_inflight_entity_table_job(entity_version_id: str) -> JobRecord | None:
    store = get_job_store()
    for kind in ENTITY_TABLE_KINDS:
        records, _ = store.list(kind=kind)
        for record in records:
            if record.status not in IN_FLIGHT:
                continue
            if record.input.get("entity_version_id") == entity_version_id:
                return record
    return None


def dispatch_entity_job(job: JobRecord) -> str:
    async_result = run_job.apply_async(args=[job.id], task_id=job.id)
    set_celery_task_id(job.id, async_result.id)
    return async_result.id
