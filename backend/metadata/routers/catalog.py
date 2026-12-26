"""Catalog browse, semantics, and join HTTP adapters."""

from __future__ import annotations

from dataclasses import asdict
from typing import Literal

import anyio
from fastapi import APIRouter, Depends, Query, Request, Response, status

from fastapi.responses import JSONResponse

from backend.metadata.capture.setup_store import enabled as cdc_enabled
from backend.metadata.mirrors.service import list_settings, catalog_mirror, delete_mirror_for_object, enable_for_object, list_catalog_mirror_tables, set_enabled_for_object
from backend.metadata.mirrors.schemas import PatchMirrorRequest, PatchMirrorResponse, RecoveryResponse
from backend.metadata import source_access
from backend.admin.deps import get_actor_token_id, require_permission, get_current_principal
from backend.admin.principal import Principal
from backend.admin.permissions import permissions_include
from backend.admin.errors import AuthForbidden
from backend.admin.user_store import UserRecord, get_user_store
from backend.core.admission import await_admitted
from backend.core.pagination import (
    CATALOG_OBJECT_LIST,
    CATALOG_SEARCH,
    SOURCE_LIST,
    JOIN_LIST,
    SEMANTICS_CHANGE_LIST,
    PageParams,
    page_params,
)
from backend.metadata.catalog import join_writes as catalog_joins
from backend.metadata.catalog import semantics as catalog_semantics
from backend.metadata.catalog import service as catalog_reads
from backend.metadata.catalog import views as catalog_views
from backend.metadata.catalog.refs import require_column, require_join, resolve_object_ref
from backend.metadata.catalog.store import CatalogObjectRecord, require_object
from backend.metadata.errors import (
    CatalogColumnNotFound,
    CatalogJoinNotFound,
    CatalogObjectNotFound,
    SourceNotFound,
)
from backend.metadata.source_access import allows
from backend.metadata.sources.store import get_source_store
from backend.metadata.sources.service import require_source
from backend.metadata.catalog.present import (
    ObjectPresentProfile,
    present_column,
    present_object,
)
from backend.metadata.catalog.join_origin import HUMAN_JOIN_ORIGIN
from backend.metadata.catalog.embedding import embedding_configured
from backend.metadata.query import service as query_service
from backend.metadata.query.compile_sample import SampleFilterSpec, SampleOrderSpec
from backend.metadata.schemas.catalog import (
    CatalogSourceOut,
    CatalogSourceListResponse,
    CatalogColumnOut,
    CatalogColumnResponse,
    CatalogColumnSearchResponse,
    CatalogColumnsSemanticsBatchRequest,
    CatalogColumnsSemanticsBatchResponse,
    CatalogDdlResponse,
    CatalogMirrorSettingResponse,
    CatalogMirrorTableListResponse,
    CatalogObjectListResponse,
    CatalogObjectOut,
    CatalogObjectResponse,
    CatalogObjectSearchResponse,
    ColumnSemanticsPatchRequest,
    JoinBatchResponse,
    JoinBatchUpsertRequest,
    JoinListResponse,
    JoinOut,
    JoinPathHopOut,
    JoinPathOut,
    JoinPathResponse,
    JoinPatchRequest,
    JoinResponse,
    JoinUpsertRequest,
    ObjectSemanticsPatchRequest,
    SemanticSource,
    SemanticsChangeListResponse,
    SemanticsChangeOut,
)
from backend.metadata.schemas.query import SampleRequest, SampleResponse


router = APIRouter(tags=["catalog"])


def _require_listed_source(user_id: str, source_id: str, permission: str) -> None:
    record = require_source(source_id)
    if not allows(user_id, record.id, permission):
        raise SourceNotFound()


def _require_object_permission(
    user_id: str, object_ref: str, permission: str,
) -> CatalogObjectRecord:
    record = resolve_object_ref(object_ref)
    if not allows(user_id, record.source_id, permission):
        raise CatalogObjectNotFound()
    return record


def _column_source_id(column_id: str) -> str:
    column = require_column(column_id)
    return require_object(column.object_id).source_id


def _require_column_permission(
    user_id: str,
    column_ids: list[str],
    permission: str,
) -> None:
    if not column_ids:
        return
    source_ids = [_column_source_id(column_id) for column_id in column_ids]
    if not allows(user_id, source_ids[0], permission, *source_ids[1:]):
        raise CatalogColumnNotFound()


def _require_join_permission(user_id: str, join_id: str) -> None:
    record = require_join(join_id)
    source_ids = [
        _column_source_id(record.from_column_id),
        _column_source_id(record.to_column_id),
    ]
    if not allows(user_id, source_ids[0], "metadata:write", *source_ids[1:]):
        raise CatalogJoinNotFound()


def _column_out(view: catalog_views.ColumnView) -> CatalogColumnOut:
    return CatalogColumnOut.model_validate(
        present_column(view, include_normalized_type=True)
    )


def _object_out(view: catalog_views.ObjectView) -> CatalogObjectOut:
    return CatalogObjectOut.model_validate(present_object(view, profile=ObjectPresentProfile.HTTP_SUMMARY))


def _object_list(views,user,principal):
    objects=[_object_out(o) for o in views]
    if not cdc_enabled():
        return objects
    writable=source_access.source_ids_for(user.id,"sources:write")
    ids=None if writable.all_sources else writable.source_ids
    if not permissions_include(principal.effective_permissions,"sources:write"):
        ids=set()
    settings=list_settings(objects,writable_ids=ids)
    from backend.metadata.schemas.catalog import CatalogMirrorOut
    for obj in objects:
        if settings.get(obj.id):
            obj.mirror=CatalogMirrorOut.model_validate(settings[obj.id])
    return objects


def _object_detail_out(view: catalog_views.ObjectView, user: UserRecord, principal: Principal) -> CatalogObjectOut:
    payload = present_object(view, profile=ObjectPresentProfile.HTTP_DETAIL)
    src = get_source_store().get_source(view.source_id)
    if src is not None:
        payload["source"] = {
            "id": src.id,
            "key": src.key,
            "name": src.name,
            "engine": src.engine,
        }
    try:
        can_read_catalog = allows(user.id, view.source_id, "metadata:read")
    except AuthForbidden:
        can_read_catalog = False
    if can_read_catalog and cdc_enabled():
        permissions = principal.effective_permissions
        payload["mirror"] = catalog_mirror(
            view.id, source_id=view.source_id,
            can_read=permissions_include(permissions, "metadata:read"),
            can_write=permissions_include(permissions, "sources:write") and "sources:write" in source_access.effective_permissions(user.id, view.source_id),
        )
    return CatalogObjectOut.model_validate(payload)


def _join_out(view: catalog_views.JoinView) -> JoinOut:
    return JoinOut.model_validate(asdict(view))


def _join_out_from_record(record) -> JoinOut:
    return _join_out(catalog_views.join_view(record))


@router.get("/catalog/sources", response_model=CatalogSourceListResponse)
def list_catalog_sources(
    source_id: str | None = None,
    q: str | None = None,
    page: PageParams = Depends(page_params(SOURCE_LIST)),
    user: UserRecord = Depends(require_permission("metadata:read")),
) -> CatalogSourceListResponse:
    visible = catalog_reads.search_visible_source_ids(user.id)
    if source_id is not None:
        requested = frozenset([source_id])
        visible = requested if visible is None else visible & requested
    records, total = get_source_store().list_sources(
        visible_ids=visible, query_text=q, limit=page.limit, offset=page.offset
    )
    return CatalogSourceListResponse(
        items=[CatalogSourceOut.model_validate(record, from_attributes=True) for record in records],
        total=total, limit=page.limit, offset=page.offset,
    )


@router.get("/catalog/mirror-tables", response_model=CatalogMirrorTableListResponse)
def mirror_tables(
    source_id: str | None = None,
    object_id: str | None = None,
    q: str | None = None,
    page: PageParams = Depends(page_params(default_limit=10, max_limit=100)),
    user: UserRecord = Depends(require_permission("metadata:read")),
    principal: Principal = Depends(get_current_principal),
):
    visible = catalog_reads.search_visible_source_ids(user.id)
    if source_id is not None:
        requested = frozenset([source_id])
        visible = requested if visible is None else visible & requested
    permissions = principal.effective_permissions
    writable = source_access.source_ids_for(user.id, "sources:write")
    return list_catalog_mirror_tables(
        writable_ids=None if writable.all_sources else writable.source_ids,
        visible_ids=visible, object_id=object_id, q=q, limit=page.limit, offset=page.offset,
        can_write=permissions_include(permissions, "sources:write"),
    )


@router.get("/sources/{source_id}/objects", response_model=CatalogObjectListResponse)
def list_objects(
    source_id: str,
    q: str | None = None,
    object_type: str | None = None,
    include_absent: bool = True,
    business_semantics_ready: bool | None = Query(default=None),
    page: PageParams = Depends(page_params(CATALOG_OBJECT_LIST)),
    user: UserRecord = Depends(require_permission("metadata:read")),
    principal: Principal = Depends(get_current_principal),
) -> CatalogObjectListResponse:
    _require_listed_source(user.id, source_id, "metadata:read")
    items, total = catalog_reads.list_objects_for_source(
        source_id,
        q=q,
        object_type=object_type,
        include_absent=include_absent,
        business_semantics_ready=business_semantics_ready,
        limit=page.limit,
        offset=page.offset,
    )
    return CatalogObjectListResponse(
        items=_object_list(items,user,principal),
        total=total,
        limit=page.limit,
        offset=page.offset,
    )

@router.get("/catalog/objects/search", response_model=CatalogObjectSearchResponse)
async def search_objects(
    q: str | None = None,
    source_id: str | None = None,
    object_type: str | None = None,
    page: PageParams = Depends(page_params(CATALOG_SEARCH)),
    user: UserRecord = Depends(require_permission("metadata:read")),
    principal: Principal = Depends(get_current_principal),
) -> CatalogObjectSearchResponse:
    def _run() -> object:
        return catalog_reads.search_objects(
            q or "",
            visible_source_ids=catalog_reads.search_visible_source_ids(user.id),
            source_id=source_id,
            object_type=object_type,
            limit=page.limit,
            offset=page.offset,
        )

    found = (
        await await_admitted(user.id, _run)
        if embedding_configured()
        else await anyio.to_thread.run_sync(_run)
    )
    return CatalogObjectSearchResponse(
        items=_object_list(found.items,user,principal),
        limit=page.limit,
        offset=page.offset,
        rank_mode=found.rank_mode,
        truncated=found.truncated,
    )

@router.get("/catalog/columns/search", response_model=CatalogColumnSearchResponse)
async def search_columns(
    q: str | None = None,
    source_id: str | None = None,
    object_type: str | None = None,
    page: PageParams = Depends(page_params(CATALOG_SEARCH)),
    user: UserRecord = Depends(require_permission("metadata:read")),
) -> CatalogColumnSearchResponse:
    def _run() -> object:
        return catalog_reads.search_columns(
            q or "",
            visible_source_ids=catalog_reads.search_visible_source_ids(user.id),
            source_id=source_id,
            object_type=object_type,
            limit=page.limit,
            offset=page.offset,
        )

    found = (
        await await_admitted(user.id, _run)
        if embedding_configured()
        else await anyio.to_thread.run_sync(_run)
    )
    return CatalogColumnSearchResponse(
        items=[_column_out(c) for c in found.items],
        limit=page.limit,
        offset=page.offset,
        rank_mode=found.rank_mode,
        truncated=found.truncated,
    )

@router.get("/catalog/objects/resolve", response_model=CatalogObjectResponse)
def resolve_object_detail(
    ref: str = Query(..., min_length=1),
    user: UserRecord = Depends(require_permission("metadata:read")),
    principal: Principal = Depends(get_current_principal),
) -> CatalogObjectResponse:
    record = _require_object_permission(user.id, ref, "metadata:read")
    return CatalogObjectResponse(object=_object_detail_out(catalog_reads.get_object(record.id), user, principal))


@router.get("/objects/{object_id}", response_model=CatalogObjectResponse)
def get_object(
    object_id: str,
    user: UserRecord = Depends(require_permission("metadata:read")),
    principal: Principal = Depends(get_current_principal),
) -> CatalogObjectResponse:
    record = _require_object_permission(user.id, object_id, "metadata:read")
    return CatalogObjectResponse(object=_object_detail_out(catalog_reads.get_object(record.id), user, principal))


@router.post(
    "/objects/{object_id}/mirror",
    response_model=PatchMirrorResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def enable_object_mirror(
    object_id: str,
    request: Request,
    user: UserRecord = Depends(require_permission("sources:write")),
    _reader: UserRecord = Depends(require_permission("metadata:read")),
):
    record = _require_object_permission(user.id, object_id, "metadata:read")
    _require_object_permission(user.id, object_id, "sources:write")
    return enable_for_object(
        record.id, actor_user_id=user.id, actor_token_id=get_actor_token_id(request),
    )


@router.put("/objects/{object_id}/mirror", response_model=CatalogMirrorSettingResponse)
def set_object_mirror(
    object_id: str,
    payload: PatchMirrorRequest,
    request: Request,
    user: UserRecord = Depends(require_permission("sources:write")),
    _reader: UserRecord = Depends(require_permission("metadata:read")),
):
    record = _require_object_permission(user.id, object_id, "metadata:read")
    _require_object_permission(user.id, object_id, "sources:write")
    return set_enabled_for_object(
        record.id, source_id=record.source_id, enabled=payload.enabled,
        actor_user_id=user.id, actor_token_id=get_actor_token_id(request),
    )


@router.delete("/objects/{object_id}/mirror", status_code=204, responses={202: {"model": RecoveryResponse}})
def delete_object_mirror(
    object_id: str,
    request: Request,
    delete_token: str = Query(min_length=32, max_length=32),
    user: UserRecord = Depends(require_permission("sources:write")),
    _reader: UserRecord = Depends(require_permission("metadata:read")),
):
    record = _require_object_permission(user.id, object_id, "metadata:read")
    _require_object_permission(user.id, object_id, "sources:write")
    pending = delete_mirror_for_object(
        record.id, source_id=record.source_id, delete_token=delete_token,
        actor_user_id=user.id, actor_token_id=get_actor_token_id(request),
    )
    if pending:
        return JSONResponse(pending, status_code=202)
    return Response(status_code=204)


@router.get("/objects/{object_id}/ddl", response_model=CatalogDdlResponse)
def get_object_ddl(
    object_id: str,
    user: UserRecord = Depends(require_permission("metadata:read")),
) -> CatalogDdlResponse:
    _require_object_permission(user.id, object_id, "metadata:read")
    ddl = catalog_reads.get_object_ddl(object_id)
    return CatalogDdlResponse(id=ddl.id, ddl=ddl.ddl)

@router.get(
    "/objects/{object_id}/semantics-changes",
    response_model=SemanticsChangeListResponse,
)
def list_object_semantics_changes(
    object_id: str,
    scope: Literal["object", "column"] | None = Query(default=None),
    column_id: str | None = Query(default=None),
    field_name: str | None = Query(default=None),
    semantic_source: SemanticSource | None = Query(default=None),
    page: PageParams = Depends(page_params(SEMANTICS_CHANGE_LIST)),
    user: UserRecord = Depends(require_permission("metadata:read")),
) -> SemanticsChangeListResponse:
    record = _require_object_permission(user.id, object_id, "metadata:read")
    items, total = catalog_reads.list_semantics_changes(
        record.id,
        scope=scope,
        column_id=column_id,
        field_name=field_name,
        semantic_source=semantic_source,
        limit=page.limit,
        offset=page.offset,
    )
    column_names = {col.id: col.name for col in record.columns}
    actor_names: dict[str, str | None] = {}
    user_store = get_user_store()
    for c in items:
        if c.actor_user_id and c.actor_user_id not in actor_names:
            actor = user_store.get_by_id(c.actor_user_id)
            actor_names[c.actor_user_id] = (
                (actor.display_name or actor.account) if actor is not None else None
            )
    return SemanticsChangeListResponse(
        items=[
            SemanticsChangeOut(
                id=c.id,
                object_id=c.object_id,
                column_id=c.column_id,
                column_name=column_names.get(c.column_id) if c.column_id else None,
                field_name=c.field_name,
                old_value=c.old_value,
                new_value=c.new_value,
                semantic_source=c.semantic_source,
                actor_user_id=c.actor_user_id,
                actor_display_name=(
                    actor_names.get(c.actor_user_id) if c.actor_user_id else None
                ),
                created_at=c.created_at,
            )
            for c in items
        ],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )

@router.post("/objects/{object_id}/sample", response_model=SampleResponse)
async def run_object_sample(
    object_id: str,
    body: SampleRequest,
    request: Request,
    user: UserRecord = Depends(require_permission("catalog:sample")),
) -> SampleResponse:
    _require_object_permission(user.id, object_id, "catalog:sample")

    def _run() -> query_service.SampleOutcome:
        return query_service.run_catalog_sample(
            object_id=object_id,
            columns=body.columns,
            match=body.match,
            filters=[
                SampleFilterSpec(column=f.column, op=f.op, value=f.value)
                for f in body.filters
            ],
            order_by=[
                SampleOrderSpec(column=o.column, direction=o.direction)
                for o in body.order_by
            ],
            offset=body.offset,
            limit=body.limit,
            include_sql=body.include_sql,
            actor_user_id=user.id,
            actor_token_id=get_actor_token_id(request),
        )

    outcome = await await_admitted(user.id, _run)
    return SampleResponse(
        columns=outcome.columns,
        declarations=outcome.declarations,
        rows=outcome.rows,
        truncated=outcome.truncated,
        duration_ms=outcome.duration_ms,
        offset=outcome.offset,
        limit=outcome.limit,
        has_more=outcome.has_more,
        sql=outcome.sql,
    )

@router.patch("/objects/{object_id}/semantics", response_model=CatalogObjectResponse)
def patch_object_semantics(
    object_id: str,
    payload: ObjectSemanticsPatchRequest,
    request: Request,
    user: UserRecord = Depends(require_permission("metadata:write")),
    principal: Principal = Depends(get_current_principal),
) -> CatalogObjectResponse:
    _require_object_permission(user.id, object_id, "metadata:write")
    data = payload.model_dump(exclude_unset=True)
    record = catalog_semantics.patch_object_semantics(
        object_id=object_id,
        data=data,
        actor_user_id=user.id,
        actor_token_id=get_actor_token_id(request),
        semantic_source="user_input",
    )
    return CatalogObjectResponse(
        object=_object_detail_out(
            catalog_views.object_view(record, include_columns=True), user, principal,
        )
    )

@router.patch("/columns/{column_id}/semantics", response_model=CatalogColumnResponse)
def patch_column_semantics(
    column_id: str,
    payload: ColumnSemanticsPatchRequest,
    request: Request,
    user: UserRecord = Depends(require_permission("metadata:write")),
) -> CatalogColumnResponse:
    _require_column_permission(user.id, [column_id], "metadata:write")
    data = payload.model_dump(exclude_unset=True)
    record, _applied = catalog_semantics.patch_column_semantics(
        column_id=column_id,
        data=data,
        actor_user_id=user.id,
        actor_token_id=get_actor_token_id(request),
        semantic_source="user_input",
    )
    return CatalogColumnResponse(column=_column_out(catalog_views.column_view(record)))

@router.patch(
    "/objects/{object_id}/columns/semantics",
    response_model=CatalogColumnsSemanticsBatchResponse,
)
def patch_columns_semantics_batch(
    object_id: str,
    payload: CatalogColumnsSemanticsBatchRequest,
    request: Request,
    user: UserRecord = Depends(require_permission("metadata:write")),
    principal: Principal = Depends(get_current_principal),
) -> CatalogColumnsSemanticsBatchResponse:
    _require_object_permission(user.id, object_id, "metadata:write")
    result = catalog_semantics.set_column_semantics_batch(
        object_id=object_id,
        columns=[item.model_dump(exclude_unset=True) for item in payload.columns],
        actor_user_id=user.id,
        actor_token_id=get_actor_token_id(request),
        semantic_source="user_input",
    )
    return CatalogColumnsSemanticsBatchResponse(
        object=_object_detail_out(catalog_reads.get_object(object_id), user, principal),
        updated_count=result["updated_count"],
        requested_count=result["requested_count"],
        skipped_columns=result["skipped_columns"],
    )

@router.get("/objects/{object_id}/joins", response_model=JoinListResponse)
def list_object_joins(
    object_id: str,
    user: UserRecord = Depends(require_permission("metadata:read")),
    page: PageParams = Depends(page_params(JOIN_LIST)),
) -> JoinListResponse:
    _require_object_permission(user.id, object_id, "metadata:read")
    items, total = catalog_joins.list_joins(
        object_id, limit=page.limit, offset=page.offset
    )
    return JoinListResponse(
        items=[_join_out(j) for j in items],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )

@router.post("/joins", response_model=JoinResponse, status_code=status.HTTP_201_CREATED)
def create_join(
    payload: JoinUpsertRequest,
    request: Request,
    user: UserRecord = Depends(require_permission("metadata:write")),
) -> JoinResponse:
    _require_column_permission(
        user.id,
        [payload.from_column_id, payload.to_column_id],
        "metadata:write",
    )
    record = catalog_joins.create_join(
        from_column_id=payload.from_column_id,
        to_column_id=payload.to_column_id,
        evidence=payload.evidence,
        actor_user_id=user.id,
        actor_token_id=get_actor_token_id(request),
        join_kind=payload.join_kind or "INNER",
        join_expression=payload.join_expression,
        attester=HUMAN_JOIN_ORIGIN,
    )
    return JoinResponse(join=_join_out_from_record(record))

@router.post("/joins:batch", response_model=JoinBatchResponse)
def create_joins_batch(
    payload: JoinBatchUpsertRequest,
    request: Request,
    user: UserRecord = Depends(require_permission("metadata:write")),
) -> JoinBatchResponse:
    column_ids = [
        column_id
        for item in payload.joins
        for column_id in (item.from_column_id, item.to_column_id)
    ]
    _require_column_permission(user.id, column_ids, "metadata:write")
    items, created, known, rejected = catalog_joins.upsert_joins_batch(
        joins=[j.model_dump() for j in payload.joins],
        actor_user_id=user.id,
        actor_token_id=get_actor_token_id(request),
        attester=HUMAN_JOIN_ORIGIN,
    )
    return JoinBatchResponse(
        created_count=created,
        already_known_count=known,
        rejected_count=rejected,
        items=[_join_out_from_record(j) for j in items],
    )

@router.get("/joins/path", response_model=JoinPathResponse)
async def get_join_path(
    start: str = Query(...),
    target: str | None = None,
    q: str | None = None,
    max_hops: int = Query(default=1, ge=1, le=5),
    top_targets: int = Query(default=3, ge=1, le=20),
    user: UserRecord = Depends(require_permission("metadata:read")),
) -> JoinPathResponse:
    catalog_reads.require_join_path_visible(user.id, start, target)

    def _run() -> object:
        return catalog_reads.lookup_join_paths(
            start,
            target,
            query_text=q,
            max_hops=max_hops,
            top_targets=top_targets,
        )

    admit = bool((q or "").strip()) and not target and embedding_configured()
    result = await await_admitted(user.id, _run) if admit else _run()
    return JoinPathResponse(
        paths_found=result.paths_found,
        paths=[
            JoinPathOut(
                target_object_id=path.target_object_id,
                target_column_id=path.target_column_id,
                hops=[
                    JoinPathHopOut(
                        from_column_id=hop.from_column_id,
                        to_column_id=hop.to_column_id,
                        from_column_locator_key=hop.from_column_locator_key,
                        to_column_locator_key=hop.to_column_locator_key,
                        join_id=hop.join_id,
                        join_kind=hop.join_kind,
                        join_expression=hop.join_expression,
                        evidence=hop.evidence,
                    )
                    for hop in path.hops
                ],
                path_summary=path.path_summary,
            )
            for path in result.paths
        ],
        direct_joins=[_join_out(j) for j in result.direct_joins],
        reason=result.reason,
        rank_mode=result.rank_mode,
    )

@router.patch("/joins/{join_id}", response_model=JoinResponse)
def patch_join(
    join_id: str,
    payload: JoinPatchRequest,
    request: Request,
    user: UserRecord = Depends(require_permission("metadata:write")),
) -> JoinResponse:
    _require_join_permission(user.id, join_id)
    record = catalog_joins.amend_join(
        join_id=join_id,
        evidence=payload.evidence,
        actor_user_id=user.id,
        actor_token_id=get_actor_token_id(request),
        join_kind=payload.join_kind or "INNER",
        join_expression=payload.join_expression,
    )
    return JoinResponse(join=_join_out_from_record(record))

@router.post("/joins/{join_id}/reject", response_model=JoinResponse)
def reject_join(
    join_id: str,
    request: Request,
    user: UserRecord = Depends(require_permission("metadata:write")),
) -> JoinResponse:
    _require_join_permission(user.id, join_id)
    record = catalog_joins.reject_join(
        join_id=join_id,
        actor_user_id=user.id,
        actor_token_id=get_actor_token_id(request),
    )
    return JoinResponse(join=_join_out_from_record(record))

@router.post("/joins/{join_id}/restore", response_model=JoinResponse)
def restore_join(
    join_id: str,
    request: Request,
    user: UserRecord = Depends(require_permission("metadata:write")),
) -> JoinResponse:
    _require_join_permission(user.id, join_id)
    record = catalog_joins.restore_join(
        join_id=join_id,
        actor_user_id=user.id,
        actor_token_id=get_actor_token_id(request),
    )
    return JoinResponse(join=_join_out_from_record(record))

@router.delete("/joins/{join_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_join(
    join_id: str,
    request: Request,
    user: UserRecord = Depends(require_permission("metadata:write")),
) -> Response:
    _require_join_permission(user.id, join_id)
    catalog_joins.delete_join(
        join_id=join_id,
        actor_user_id=user.id,
        actor_token_id=get_actor_token_id(request),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
