"""Serialize per-Entity rebuild requests. Admission owns post-commit delivery."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from backend.entity.access.alignment import aligned
from backend.entity.access.compiler import CompiledPolicy
from backend.entity.access.plan import Head
from backend.entity.access.store import get_access_store
from backend.entity.jobs import IN_FLIGHT, dispatch_entity_job
from backend.entity.kinds import KIND_ACCESS_VIEWS
from backend.jobs.admission import AdmissionTicket, admit_job, register_admission_kind
from backend.jobs.store import (
    JobRecord,
    MemoryJobStore,
    append_job_log,
    create_queued_job,
    format_job_log_line,
    get_job_store,
)

logger = logging.getLogger(__name__)


def _deliver(job_id: str) -> None:
    job = get_job_store().get(job_id)
    if job is None or job.status != "queued":
        return
    try:
        dispatch_entity_job(job)
    except Exception:
        append_job_log(
            job_id,
            level="error",
            message="view delivery failed, awaiting admission sweep",
        )
        raise


register_admission_kind(
    KIND_ACCESS_VIEWS,
    classify=lambda _: AdmissionTicket(budget_key=KIND_ACCESS_VIEWS),
    deliver=_deliver,
    replenish_on_terminal=False,
)


def admit_view_job(job: JobRecord) -> None:
    """A committed request survives broker failure and the admission sweep retries it."""
    try:
        admit_job(job.id)
    except Exception:
        logger.exception("view job admission failed for %s", job.id)


@contextmanager
def view_transaction(entity_id: str) -> Iterator[Session | None]:
    """Serialize policy and delivery state with the same commit boundary."""
    with get_access_store().transaction(entity_id) as session:
        jobs = get_job_store()
        if isinstance(jobs, MemoryJobStore):
            with jobs.transaction():
                yield None
        else:
            yield session


def request_view_job(
    entity_id: str,
    *,
    session: Session | None,
    policy_revision: int,
    trigger_kind: str,
    trigger_ref: str | None,
    created_by: str | None,
    label: str,
) -> JobRecord:
    """Caller holds the Entity row lock. Coalesce requests until completion checks coverage."""
    store = get_access_store()
    progress = store.view_progress([entity_id])[entity_id]
    if progress.requested == progress.applied:
        store.set_generations(entity_id, progress.applied + 1, progress.applied)
    inflight = get_job_store().latest_for_input(
        KIND_ACCESS_VIEWS,
        "entity_id",
        entity_id,
        unfinished=True,
        session=session,
    )
    if inflight is not None:
        return inflight
    return create_queued_job(
        kind=KIND_ACCESS_VIEWS,
        input={"entity_id": entity_id, "policy_revision": policy_revision},
        created_by=created_by,
        summary=f"entity_access_views · {label}",
        trigger_kind=trigger_kind,
        trigger_ref=trigger_ref,
        log_body=format_job_log_line(
            level="info", message="queued profile view regeneration"
        ),
        session=session,
    )


def enqueue_view_job(
    entity_id: str,
    *,
    policy_revision: int,
    trigger_kind: str,
    trigger_ref: str | None,
    created_by: str | None,
    label: str,
) -> JobRecord:
    with get_access_store().transaction(entity_id) as session:
        job = request_view_job(
            entity_id,
            session=session,
            policy_revision=policy_revision,
            trigger_kind=trigger_kind,
            trigger_ref=trigger_ref,
            created_by=created_by,
            label=label,
        )
    admit_view_job(job)
    return job


def failed_recently(entity_id: str, *, now: datetime, within: timedelta) -> bool:
    job = latest_view_job(entity_id)
    if job is None or job.status != "failed":
        return False
    ended = job.finished_at or job.created_at
    return now - ended < within


def latest_view_job(entity_id: str) -> JobRecord | None:
    return get_job_store().latest_for_input(KIND_ACCESS_VIEWS, "entity_id", entity_id)


def view_generation_state(
    head: Head, compiled: CompiledPolicy, revision: int
) -> dict[str, Any]:
    store = get_access_store()
    progress = store.view_progress([head.entity_id])[head.entity_id]
    job = latest_view_job(head.entity_id)
    if head.physical is None:
        state = "ready"
    elif job is not None and job.status in IN_FLIGHT:
        state = "pending"
    elif revision == progress.revision and aligned(
        head, progress, compiled, store.bindings(head.entity_id)
    ):
        state = "ready"
    elif job is not None and job.status == "failed":
        state = "failed"
    else:
        state = "pending"
    return {
        "state": state,
        "applied_revision": progress.views_revision,
        "latest_job_id": None if job is None else job.id,
    }
