"""HTTP adapters for Entity Monitoring and Entity Access Log reads."""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query

from backend.admin.deps import get_current_user, require_permission, resolve_user_permissions
from backend.admin.errors import AuthForbidden
from backend.admin.permissions import permissions_include
from backend.admin.role_store import RoleStore, get_role_store
from backend.admin.subjects import user_labels
from backend.admin.user_store import UserRecord
from backend.core.pagination import ENTITY_LIST, PageParams, page_params
from backend.core.time import format_instant, utc_now
from backend.entity.access.store import get_access_store
from backend.entity.errors import EntityAccessLogNotFound
from backend.entity.monitoring import (
    FleetFilters,
    assess_entity,
    assess_entity_mcp,
    assess_fleet,
    viewer_for,
)
from backend.entity.monitoring.service import resolve_log_time_bounds
from backend.entity.monitoring.types import AccessVerb, PillarName, PillarStatus, Window
from backend.entity.schemas.monitoring import (
    EntityAccessLogDetailOut,
    EntityAccessLogItemOut,
    EntityAccessLogPageOut,
    EntityMonitoringResponse,
    FleetMonitoringResponse,
    McpMonitoringResponse,
)
from backend.entity.store import get_entity_store

router = APIRouter(tags=["entity-monitoring"])

_MONITOR_PERMS = ("entity:read", "entity:access_manage", "entity:data_read")


def _require_monitoring_access(
    user: UserRecord = Depends(get_current_user),
    roles: RoleStore = Depends(get_role_store),
) -> UserRecord:
    perms = resolve_user_permissions(user, roles)
    if any(permissions_include(perms, key) for key in _MONITOR_PERMS):
        return user
    raise AuthForbidden()


@router.get("/entities/monitoring", response_model=FleetMonitoringResponse)
def http_entity_monitoring_fleet(
    window: Annotated[Window, Query()] = "1h",
    pillar: Annotated[PillarName | None, Query()] = None,
    status: Annotated[PillarStatus | None, Query()] = None,
    domain_id: Annotated[str | None, Query()] = None,
    tag: Annotated[str | None, Query()] = None,
    page: PageParams = Depends(page_params(ENTITY_LIST)),
    user: UserRecord = Depends(_require_monitoring_access),
) -> FleetMonitoringResponse:
    viewer = viewer_for(user)
    result = assess_fleet(
        viewer,
        window=window,
        filters=FleetFilters(
            pillar=pillar,
            status=status,
            domain_id=domain_id,
            tag_id=tag,
        ),
        limit=page.limit,
        offset=page.offset,
        user=user,
    )
    return FleetMonitoringResponse.model_validate(asdict(result))


@router.get("/entities/monitoring/mcp", response_model=McpMonitoringResponse)
def http_entity_monitoring_mcp(
    window: Annotated[Window, Query()] = "1h",
    user: UserRecord = Depends(_require_monitoring_access),
) -> McpMonitoringResponse:
    viewer = viewer_for(user)
    result = assess_entity_mcp(viewer, window=window)
    return McpMonitoringResponse.model_validate(asdict(result))


@router.get("/entities/monitoring/{entity_id}", response_model=EntityMonitoringResponse)
def http_entity_monitoring_detail(
    entity_id: str,
    window: Annotated[Window, Query()] = "1h",
    user: UserRecord = Depends(_require_monitoring_access),
) -> EntityMonitoringResponse:
    viewer = viewer_for(user)
    result = assess_entity(viewer, entity_id, window=window, user=user)
    return EntityMonitoringResponse.model_validate(asdict(result))


def _user_label_str(labels: dict[str, object], user_id: str | None) -> str | None:
    if not user_id:
        return None
    lbl = labels.get(user_id)
    if lbl is None:
        return user_id
    if isinstance(lbl, str):
        return lbl
    return str(
        getattr(lbl, "display_name", None)
        or getattr(lbl, "account", None)
        or user_id
    )


@router.get("/entities/access-logs", response_model=EntityAccessLogPageOut)
def http_list_entity_access_logs(
    entity_id: Annotated[str | None, Query()] = None,
    outcome: Annotated[str | None, Query()] = None,
    verb: Annotated[AccessVerb | None, Query()] = None,
    request_id: Annotated[str | None, Query()] = None,
    user_id: Annotated[str | None, Query()] = None,
    pat_id: Annotated[str | None, Query()] = None,
    window: Annotated[Window | None, Query()] = None,
    since: Annotated[datetime | None, Query()] = None,
    until: Annotated[datetime | None, Query()] = None,
    page: PageParams = Depends(page_params(ENTITY_LIST)),
    _user: UserRecord = Depends(require_permission("entity:access_manage")),
) -> EntityAccessLogPageOut:
    since_bound, until_bound = resolve_log_time_bounds(window, since, until, utc_now())
    rows, total = get_access_store().list_logs(
        entity_id=entity_id,
        outcome=outcome,
        verb=verb,
        request_id=request_id,
        user_id=user_id,
        pat_id=pat_id,
        since=since_bound,
        until=until_bound,
        limit=page.limit,
        offset=page.offset,
    )
    ent_map = {e.id: e for e in get_entity_store().list_all_entities()}
    labels = user_labels([r.user_id for r in rows if r.user_id]) if rows else {}
    return EntityAccessLogPageOut(
        items=[
            EntityAccessLogItemOut(
                id=r.id,
                created_at=format_instant(r.created_at),
                entity_id=r.entity_id,
                entity_name=ent_map[r.entity_id].name if r.entity_id in ent_map else None,
                table_name=ent_map[r.entity_id].table_name if r.entity_id in ent_map else None,
                verb=r.verb,
                outcome_code=r.outcome_code,
                duration_ms=r.duration_ms,
                row_count=r.row_count,
                user_id=r.user_id,
                user_label=_user_label_str(labels, r.user_id),
                pat_id=r.pat_id,
                request_id=r.request_id,
                view_name=r.view_name,
            )
            for r in rows
        ],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


@router.get("/entities/access-logs/{log_id}", response_model=EntityAccessLogDetailOut)
def http_get_entity_access_log_detail(
    log_id: str,
    _user: UserRecord = Depends(require_permission("entity:access_manage")),
) -> EntityAccessLogDetailOut:
    row = get_access_store().get_log(log_id)
    if row is None:
        raise EntityAccessLogNotFound()
    ent = get_entity_store().get_entity(row.entity_id)
    labels = user_labels([row.user_id]) if row.user_id else {}
    return EntityAccessLogDetailOut(
        id=row.id,
        created_at=format_instant(row.created_at),
        entity_id=row.entity_id,
        entity_name=ent.name if ent is not None else None,
        table_name=ent.table_name if ent is not None else None,
        verb=row.verb,
        outcome_code=row.outcome_code,
        duration_ms=row.duration_ms,
        row_count=row.row_count,
        user_id=row.user_id,
        user_label=_user_label_str(labels, row.user_id),
        pat_id=row.pat_id,
        request_id=row.request_id,
        view_name=row.view_name,
        effective_grant_ids=list(row.effective_grant_ids),
        narrowing=row.narrowing,
        policy_revision=row.policy_revision,
        preview_subject_user_id=row.preview_subject_user_id,
        sql_sha256=row.sql_sha256,
        statement_summary=row.statement_summary,
    )
