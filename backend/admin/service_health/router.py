"""Console HTTP routes for Service Health and Service Events."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Depends, Query

from backend.admin.deps import require_permission
from backend.admin.host.prometheus import PrometheusRead
from backend.admin.service_health.schemas import (
    EntityAccessCorrelationOut,
    ServiceEventDetailOut,
    ServiceEventOut,
    ServiceEventsPageOut,
    ServiceHealthOut,
)
from backend.admin.service_health.service import (
    read_correlated_access_logs,
    read_service_health,
)
from backend.admin.service_health.store import get_service_event_store
from backend.admin.user_store import UserRecord
from backend.core.config import get_settings
from backend.core.pagination import PageBounds
from backend.core.time import format_instant

_EVENT_PAGE = PageBounds(default_limit=50, max_limit=200)

router = APIRouter(prefix="/console", tags=["console"])


@router.get("/service-health", response_model=ServiceHealthOut)
def get_service_health(
    window: Annotated[Literal["1h", "24h"], Query()] = "1h",
    _user: UserRecord = Depends(require_permission("host:read")),
) -> ServiceHealthOut:
    base_url = get_settings().refraq_prometheus_url
    with httpx.Client(
        timeout=3.0,
        limits=httpx.Limits(max_connections=1, max_keepalive_connections=1),
    ) as client:
        return read_service_health(window, prom=PrometheusRead(client, base_url))


@router.get("/service-events", response_model=ServiceEventsPageOut)
def list_service_events(
    process: Annotated[str | None, Query()] = None,
    surface: Annotated[str | None, Query()] = None,
    target: Annotated[str | None, Query()] = None,
    code: Annotated[str | None, Query()] = None,
    request_id: Annotated[str | None, Query()] = None,
    since: Annotated[datetime | None, Query()] = None,
    until: Annotated[datetime | None, Query()] = None,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user: UserRecord = Depends(require_permission("host:read")),
) -> ServiceEventsPageOut:
    lim = _EVENT_PAGE.clamp(limit)
    rows, total = get_service_event_store().list_events(
        process=process,
        surface=surface,
        route_or_tool=target,
        code=code,
        request_id=request_id,
        since=since,
        until=until,
        limit=lim,
        offset=offset,
    )
    return ServiceEventsPageOut(
        items=[
            ServiceEventOut(
                id=record.id,
                created_at=format_instant(record.created_at),
                request_id=record.request_id,
                process=record.process,
                surface=record.surface,
                route_or_tool=record.route_or_tool,
                method=record.method,
                status_code=record.status_code,
                user_id=record.user_id,
                actor_token_id=record.actor_token_id,
                code=record.code,
                message=record.message,
                duration_ms=record.duration_ms,
            )
            for record in rows
        ],
        total=total,
        limit=lim,
        offset=offset,
    )


@router.get("/service-events/{request_id}", response_model=ServiceEventDetailOut)
def get_service_event_detail(
    request_id: str,
    _user: UserRecord = Depends(require_permission("host:read")),
) -> ServiceEventDetailOut:
    events = get_service_event_store().get_by_request_id(request_id)
    access_logs = read_correlated_access_logs(request_id)
    return ServiceEventDetailOut(
        request_id=request_id,
        events=[
            ServiceEventOut(
                id=record.id,
                created_at=format_instant(record.created_at),
                request_id=record.request_id,
                process=record.process,
                surface=record.surface,
                route_or_tool=record.route_or_tool,
                method=record.method,
                status_code=record.status_code,
                user_id=record.user_id,
                actor_token_id=record.actor_token_id,
                code=record.code,
                message=record.message,
                duration_ms=record.duration_ms,
            )
            for record in events
        ],
        entity_access_logs=[EntityAccessCorrelationOut(**row) for row in access_logs],
    )
