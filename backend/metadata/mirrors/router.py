"""Source-authorized mirror Operations; no data-plane HTTP surface."""

from typing import Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse

from backend.admin.deps import get_actor_token_id, require_permission, get_current_principal
from backend.admin.principal import Principal
from backend.admin.user_store import UserRecord
from backend.metadata import source_access
from backend.metadata.mirrors.errors import reject
from backend.metadata.mirrors import recovery, service
from backend.metadata.mirrors import diagnostics
from backend.metadata.mirrors.diagnostic_schemas import DiagnosticsResponse, MeasurementResponse
from backend.metadata.mirrors.diagnostic_schemas import Health, Link
from backend.metadata.mirrors.fleet_schemas import (
    AttentionCause, FleetOverview, GroupedState, InventoryPage, InventorySort, RuntimeFleetPage, SourceFleetPage,
)
from backend.metadata.mirrors.recovery_schemas import RecoveryRequest
from backend.metadata.mirrors.schemas import (
    JournalPage,
    MirrorDetailResponse,
    MirrorStatus,
    PatchMirrorRequest,
    PatchMirrorResponse,
    RecoveryResponse,
)
from backend.metadata.mirrors.throughput import ThroughputResponse, read_throughput

router = APIRouter(tags=["mirrors"])


def _visible(user):
    scope = source_access.source_ids_for(user.id, "metadata:read")
    return None if scope.all_sources else scope.source_ids


def _scope(request, user):
    ids = _visible(user)

    def read():
        mirrors, bindings = request.app.state.mirror_diagnostic_scope()
        if ids is None:
            return mirrors, bindings
        return ([row for row in mirrors if row["source_id"] in ids],
                {key: value for key, value in bindings.items() if key in ids})
    return read


def _reader(mirror_id: str, user: UserRecord = Depends(require_permission("metadata:read"))):
    store = service.storage()
    with store.transaction() as session:
        sid = service.find_mirror(session, mirror_id)["source_id"]
    if not source_access.allows(user.id, sid, "metadata:read"):
        reject("MIRROR_NOT_FOUND", 404)
    return sid


def _writer(user: UserRecord = Depends(require_permission("sources:write")), sid: str = Depends(_reader)):
    if not source_access.allows(user.id, sid, "sources:write"):
        reject("MIRROR_NOT_FOUND", 404)
    return user


@router.get("/mirror-diagnostics", response_model=DiagnosticsResponse)
def read_diagnostics(
    request: Request,
    user: UserRecord = Depends(require_permission("metadata:read")),
    source_id: str | None = None, runtime_id: str | None = None, q: str | None = Query(default=None, max_length=256),
    source_offset: int = Query(default=0, ge=0), runtime_offset: int = Query(default=0, ge=0),
    assignment_offset: int = Query(default=0, ge=0),
):
    return diagnostics.read_diagnostics(store=request.app.state.mirror_diagnostics,
                                        read_scope=_scope(request, user),
                                        source_id=source_id, runtime_id=runtime_id, q=q,
                                        source_offset=source_offset, runtime_offset=runtime_offset,
                                        assignment_offset=assignment_offset)


@router.get("/mirror-fleet", response_model=FleetOverview)
def fleet_overview(
    request: Request,
    user: UserRecord = Depends(require_permission("metadata:read")),
    source_id: str | None = None, runtime_id: str | None = None, rank: Literal["size", "attention"] = "size",
):
    return request.app.state.mirror_fleet_reads["overview"](visible_ids=_visible(user), source_id=source_id, runtime_id=runtime_id, rank=rank)


@router.get("/mirror-fleet/sources", response_model=SourceFleetPage)
def fleet_sources(
    request: Request,
    user: UserRecord = Depends(require_permission("metadata:read")),
    source_id: str | None = None, runtime_id: str | None = None, q: str | None = Query(default=None, max_length=256),
    health: Health | None = None, segment: Link | None = None,
    limit: int = Query(default=12, ge=1, le=100), offset: int = Query(default=0, ge=0),
):
    return request.app.state.mirror_fleet_reads["sources"](visible_ids=_visible(user), source_id=source_id, runtime_id=runtime_id,
                                                          q=q, health=health, segment=segment, limit=limit, offset=offset)


@router.get("/mirror-fleet/runtimes", response_model=RuntimeFleetPage)
def fleet_runtimes(
    request: Request,
    user: UserRecord = Depends(require_permission("metadata:read")),
    source_id: str | None = None, runtime_id: str | None = None, q: str | None = Query(default=None, max_length=256),
    health: Health | None = None, segment: Link | None = None,
    limit: int = Query(default=12, ge=1, le=100), offset: int = Query(default=0, ge=0),
):
    return request.app.state.mirror_fleet_reads["runtimes"](visible_ids=_visible(user), source_id=source_id, runtime_id=runtime_id,
                                                           q=q, health=health, segment=segment, limit=limit, offset=offset)


@router.get("/mirror-throughput", response_model=ThroughputResponse)
def fleet_throughput(
    request: Request,
    user: UserRecord = Depends(require_permission("metadata:read")),
    source_id: str | None = None, runtime_id: str | None = None, hours: Literal["1", "6", "24"] = "6",
):
    return read_throughput(store=request.app.state.mirror_diagnostics,
        read_scope=_scope(request, user), source_id=source_id, runtime_id=runtime_id, hours=int(hours))


@router.get("/mirrors", response_model=InventoryPage)
def list_mirrors(
    request: Request,
    user: UserRecord = Depends(require_permission("metadata:read")),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    source_id: str | None = None,
    status: MirrorStatus | None = None,
    q: str | None = None,
    runtime_id: str | None = None,
    grouped_state: GroupedState | None = None,
    published_only: bool = False,
    cause: AttentionCause | None = None,
    sort: InventorySort = "priority",
):
    return request.app.state.mirror_fleet_reads["inventory"](
        visible_ids=_visible(user), limit=limit, offset=offset, source_id=source_id, status=status, q=q,
        runtime_id=runtime_id, grouped_state=grouped_state, published_only=published_only, cause=cause, sort=sort,
    )


@router.get("/mirrors/{mirror_id}", response_model=MirrorDetailResponse)
def get_mirror(
    mirror_id: str, sid: str = Depends(_reader), user: UserRecord = Depends(require_permission("metadata:read")),
    principal: Principal = Depends(get_current_principal),
):
    detail = service.get_mirror_detail(mirror_id)
    writable = ("sources:write" in principal.effective_permissions
                and "sources:write" in source_access.effective_permissions(user.id, sid))
    detail["mirror"]["can_write"] = writable
    detail["can_enable"] &= writable
    return detail


@router.get("/mirrors/{mirror_id}/journal", response_model=JournalPage)
def mirror_journal(
    mirror_id: str, before: str | None = None, limit: int = Query(default=20, ge=1, le=100),
    sid: str = Depends(_reader),
):
    return service.get_mirror_journal(mirror_id, before=before, limit=limit)


@router.get("/mirrors/{mirror_id}/measurements", response_model=MeasurementResponse)
def mirror_measurements(mirror_id: str, request: Request, sid: str = Depends(_reader),
                        user: UserRecord = Depends(require_permission("metadata:read"))):
    return diagnostics.mirror_measurements(mirror_id, store=request.app.state.mirror_diagnostics,
                                           read_scope=_scope(request, user),
                                           read_detail=service.get_mirror_detail)


@router.patch("/mirrors/{mirror_id}", response_model=PatchMirrorResponse)
def patch_mirror(
    mirror_id: str,
    payload: PatchMirrorRequest,
    request: Request,
    user: UserRecord = Depends(_writer),
):
    return service.set_enabled(
        mirror_id,
        enabled=payload.enabled,
        actor_user_id=user.id,
        actor_token_id=get_actor_token_id(request),
    )


@router.delete("/mirrors/{mirror_id}", status_code=204, responses={202: {"model": RecoveryResponse}})
def delete_mirror(
    mirror_id: str,
    request: Request,
    expected_control_revision: int | None = Query(default=None, ge=1),
    user: UserRecord = Depends(_writer),
):
    pending = service.delete_mirror(
        mirror_id, actor_user_id=user.id, actor_token_id=get_actor_token_id(request), expected_control_revision=expected_control_revision
    )
    if pending:
        return JSONResponse(pending, status_code=202)
    return Response(status_code=204)


@router.post(
    "/mirrors/{mirror_id}/recovery-requests",
    response_model=RecoveryResponse,
    status_code=202,
)
def recovery_request(
    mirror_id: str,
    payload: RecoveryRequest,
    request: Request,
    user: UserRecord = Depends(_writer),
):
    if payload.action == "retry" and payload.expected_control_revision is not None:
        return service.request_recheck(mirror_id, expected_epoch=payload.expected_history_epoch,
                                       expected_revision=payload.expected_control_revision, actor_user_id=user.id,
                                       actor_token_id=get_actor_token_id(request), reason=payload.reason)
    return recovery.request_recovery(
        mirror_id,
        **payload.model_dump(exclude={"expected_control_revision"}),
        actor_user_id=user.id,
        actor_token_id=get_actor_token_id(request),
    )


@router.get("/mirrors/{mirror_id}/preview")
def preview_mirror(mirror_id:str, response:Response, sid:str=Depends(_reader),
                   user=Depends(require_permission("sources:data_read"))):
    """Acquire and release the pin in one transaction, including on failure."""
    from contextlib import closing
    from uuid import uuid4
    from sqlalchemy import text
    from backend.core.config import get_settings
    from backend.metadata.capture.setup_store import enabled
    from backend.metadata.mirrors.authorization import authorize_source_data
    from backend.metadata.mirrors.composition import compose_mirrors
    response.headers["Cache-Control"]="private, no-store"
    authorize_source_data(execution_user_id=user.id,source_id=sid)
    mirror=service.get_mirror(mirror_id)
    if not enabled() or not mirror["published_generation_id"]:
        reject("MIRROR_READ_UNAVAILABLE",409)
    adapters=compose_mirrors(get_settings())
    if not adapters:
        reject("MIRROR_READ_UNAVAILABLE",503)
    params=dict(mid=mirror_id,run="preview_"+uuid4().hex)
    with closing(adapters),adapters.gateway.begin() as conn:
        pin=conn.execute(text("SELECT source_mirror_state.acquire_pin(:run,:mid)"),params).scalar_one()
        if pin["source_id"]!=sid or pin["generation_id"]!=mirror["published_generation_id"]:
            reject("MIRROR_READ_UNAVAILABLE",409)
        result=conn.execute(text("SELECT source_mirror_state.read_page(:run,:mid,NULL,50)"),params).scalar_one()
        conn.execute(text("SELECT source_mirror_state.release_run_pins(:run)"),params)
    rows=result["rows"]
    return dict(columns=list(rows[0]) if rows else [],rows=rows,
                observed_at=mirror["control"]["observed_at"],
                stale=mirror["status"]!="ready" or result["freshness"]=="stale")
