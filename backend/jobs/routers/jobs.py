"""Mechanism Job HTTP adapters (by Job id / platform list)."""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, Query, Request

from backend.admin.audit import persist_audit_event
from backend.admin.deps import (
    get_actor_token_id,
    get_current_principal,
    require_permission,
)
from backend.admin.errors import AuthForbidden
from backend.admin.permissions import permissions_include
from backend.admin.principal import Principal
from backend.admin.user_store import UserRecord, UserStore, get_user_store
from backend.core.config import get_settings
from backend.core.pagination import PageParams, page_params
from backend.core.time import utc_now
from backend.jobs.api import (
    get_schedule_name_store,
    present_jobs,
    revoke_queued_delivery,
    should_revoke_queued_delivery,
    stamp_predicate,
)
from backend.jobs.errors import JobNotCancellable, JobNotFound
from backend.jobs.schemas.jobs import (
    JobFacetsResponse,
    JobListResponse,
    JobLogsResponse,
    JobReceipt,
    JobResponse,
    JobWriteResponse,
)
from backend.jobs.store import (
    TERMINAL,
    JobRecord,
    JobStatus,
    append_job_log,
    get_job_store,
    mark_cancelled,
)

router = APIRouter(tags=["jobs"])


@router.get("/jobs", response_model=JobListResponse)
def list_jobs(
    user: UserRecord = Depends(require_permission("jobs:read")),
    users: UserStore = Depends(get_user_store),
    kind: str | None = Query(default=None),
    status: JobStatus | None = Query(default=None),
    page: PageParams = Depends(page_params(default_limit=50, max_limit=200)),
) -> JobListResponse:
    items, total = get_job_store().list(
        kind=kind,
        status=status,
        limit=page.limit,
        offset=page.offset,
        access_stamps=stamp_predicate(user.id, "jobs:read"),
    )
    return JobListResponse(
        items=present_jobs(items, users=users, schedules=get_schedule_name_store()),
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


@router.get("/jobs/facets", response_model=JobFacetsResponse)
def get_job_facets(
    user: UserRecord = Depends(require_permission("jobs:read")),
    kind: str | None = Query(default=None),
) -> JobFacetsResponse:
    since = utc_now() - timedelta(hours=24)
    queued, running, succeeded_24h, failed_24h, by_kind = get_job_store().facets(
        since=since,
        kind=(kind or "").strip() or None,
        access_stamps=stamp_predicate(user.id, "jobs:read"),
    )
    return JobFacetsResponse(
        queued=queued,
        running=running,
        succeeded_24h=succeeded_24h,
        failed_24h=failed_24h,
        by_kind=by_kind,
    )


@router.get("/jobs/{job_id}", response_model=JobResponse)
def get_job(
    job_id: str,
    user: UserRecord = Depends(require_permission("jobs:read")),
    users: UserStore = Depends(get_user_store),
) -> JobResponse:
    record = _require_visible_job(job_id, user.id)
    return JobResponse(
        job=present_jobs([record], users=users, schedules=get_schedule_name_store())[0]
    )


@router.get("/jobs/{job_id}/logs", response_model=JobLogsResponse)
def get_job_logs(
    job_id: str,
    user: UserRecord = Depends(require_permission("jobs:read")),
) -> JobLogsResponse:
    record = _require_visible_job(job_id, user.id)
    return JobLogsResponse(
        job_id=record.id,
        body=record.log_body,
        updated_at=record.log_updated_at,
    )


@router.post("/jobs/{job_id}/cancel", response_model=JobWriteResponse)
def cancel_job(
    job_id: str,
    request: Request,
    principal: Principal = Depends(get_current_principal),
    users: UserStore = Depends(get_user_store),
) -> JobWriteResponse:
    user = principal.user
    record = _require_visible_job(
        job_id, user.id, "jobs:run" if principal.has("jobs:run") else None
    )
    if not _may_cancel(principal, record):
        raise AuthForbidden()
    if record.status in TERMINAL:
        raise JobNotCancellable()
    was_queued = record.status == "queued"
    updated = mark_cancelled(job_id)
    if updated is None or updated.status != "cancelled":
        # Race: another writer already terminalized the row.
        raise JobNotCancellable()
    logged = append_job_log(job_id, level="warn", message="cancelled")
    assert logged is not None
    if was_queued and should_revoke_queued_delivery(record):
        revoke_queued_delivery(job_id, settings=get_settings())
    persist_audit_event(
        actor_user_id=user.id,
        actor_token_id=get_actor_token_id(request),
        resource_type="job",
        resource_id=job_id,
        action="job.cancel",
        result="success",
        detail={},
    )
    if not principal.has("jobs:read"):
        return JobWriteResponse(job=JobReceipt(id=logged.id))
    return JobWriteResponse(
        job=present_jobs([logged], users=users, schedules=get_schedule_name_store())[0]
    )


def _require_visible_job(
    job_id: str, user_id: str, permission: str | None = "jobs:read"
) -> JobRecord:
    """Same allow-list as GET /jobs. A hidden stamp answers as a missing Job."""
    record = get_job_store().get(
        job_id,
        access_stamps=stamp_predicate(user_id, permission)
        if permission
        else frozenset(),
    )
    if record is None:
        raise JobNotFound()
    return record


def _may_cancel(principal: Principal, record: JobRecord) -> bool:
    perms = principal.effective_permissions
    if permissions_include(perms, "jobs:run"):
        return True
    channel_id = record.input.get("channel_id")
    return (
        record.kind == "channel_run"
        and permissions_include(perms, "channel:write")
        and isinstance(channel_id, str)
        and channel_id != ""
    )
