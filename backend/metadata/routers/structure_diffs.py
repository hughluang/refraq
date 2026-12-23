"""Structure Diff HTTP adapters (Source-owned, not a Job sub-resource)."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from backend.admin.deps import get_current_principal, require_permission
from backend.admin.principal import Principal
from backend.admin.user_store import UserRecord
from backend.core.pagination import PageParams, page_params
from backend.metadata.errors import SourceNotFound, StructureDiffNotFound
from backend.metadata.schemas.structure_diffs import (
    StructureDiffListItemOut,
    StructureDiffListResponse,
    StructureDiffOut,
    StructureDiffResponse,
)
from backend.metadata.source_access import allows, source_ids_for
from backend.metadata.sources.service import require_source
from backend.metadata.structure_diffs import service as diff_service
from backend.metadata.structure_diffs.store import StructureDiffRecord

router = APIRouter(tags=["structure-diffs"])


def _item_out(
    record: StructureDiffRecord, can_read_jobs: bool
) -> StructureDiffListItemOut:
    return StructureDiffListItemOut(
        id=record.id,
        source_id=record.source_id,
        job_id=record.job_id,
        can_read_jobs=can_read_jobs,
        class_=record.diff_class,
        counts=record.counts,
        created_at=record.created_at,
    )


def _detail_out(record: StructureDiffRecord, can_read_jobs: bool) -> StructureDiffOut:
    return StructureDiffOut(
        id=record.id,
        source_id=record.source_id,
        job_id=record.job_id,
        can_read_jobs=can_read_jobs,
        class_=record.diff_class,
        counts=record.counts,
        created_at=record.created_at,
        changes=record.changes,
    )


@router.get(
    "/sources/{source_id}/structure-diffs",
    response_model=StructureDiffListResponse,
)
def list_source_structure_diffs(
    source_id: str,
    page: PageParams = Depends(page_params(default_limit=50, max_limit=200)),
    principal: Principal = Depends(get_current_principal),
    user: UserRecord = Depends(require_permission("metadata:read")),
) -> StructureDiffListResponse:
    record = require_source(source_id)
    if not allows(user.id, record.id, "metadata:read"):
        raise SourceNotFound()
    items, total = diff_service.list_structure_diffs(
        source_id, limit=page.limit, offset=page.offset
    )
    readable = source_ids_for(principal, "jobs:read")
    can_read_jobs = readable.all_sources or source_id in readable.source_ids
    return StructureDiffListResponse(
        items=[_item_out(r, can_read_jobs) for r in items],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


@router.get(
    "/structure-diffs/{diff_id}",
    response_model=StructureDiffResponse,
)
def get_structure_diff(
    diff_id: str,
    principal: Principal = Depends(get_current_principal),
    user: UserRecord = Depends(require_permission("metadata:read")),
) -> StructureDiffResponse:
    record = diff_service.get_structure_diff(diff_id)
    if not allows(user.id, record.source_id, "metadata:read"):
        raise StructureDiffNotFound()
    readable = source_ids_for(principal, "jobs:read")
    can_read_jobs = readable.all_sources or record.source_id in readable.source_ids
    return StructureDiffResponse(
        structure_diff=_detail_out(record, can_read_jobs)
    )
