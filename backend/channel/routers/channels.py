"""Data Channel HTTP adapters."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Response, status

from backend.admin.deps import (
    get_actor_token_id,
    require_permission,
    resolve_user_permissions,
)
from backend.admin.role_store import RoleStore, get_role_store
from backend.admin.user_store import UserRecord
from backend.channel.dataset_registry import (
    DatasetRecord,
    _limit_bytes,
    get_dataset_store,
)
from backend.channel.nodes import list_node_types
from backend.channel.nodes.spec import NodeType
from backend.channel.parameters import channel_dataset_max_active_count
from backend.channel.schemas.channels import (
    ChannelBulkDomainRequest,
    ChannelBulkDomainResponse,
    ChannelBulkTagsRequest,
    ChannelBulkTagsResponse,
    ChannelCreateRequest,
    ChannelDomainAssignRequest,
    ChannelDomainPathItemOut,
    ChannelDomainRefOut,
    ChannelEntityTargetOut,
    ChannelEntityTargetsOut,
    ChannelFacetsResponse,
    ChannelListResponse,
    ChannelOut,
    ChannelPatchRequest,
    ChannelTagOut,
    ChannelTagsReplaceRequest,
    ChannelTagsReplaceResponse,
    ChannelResponse,
    ConfirmationOut,
    DraftPutRequest,
    DraftResponse,
    LatestVersionOut,
    ContainerOut,
    ChannelDatasetListItem,
    ChannelDatasetListResponse,
    DatasetCapacityResponse,
    NodeTypeListResponse,
    NodeTypeOut,
    OutputViewOut,
    RefinedPortOut,
    PortOut,
    ProblemOut,
    PublishRequest,
    PublishResponse,
    ValidateRequest,
    ValidateResponse,
    VersionListResponse,
    VersionOut,
    VersionResponse,
    VersionSummaryOut,
)
from backend.channel.context import context_schema
from backend.channel.graph import refine_ports
from backend.channel.references import ChannelReferenceResolver
from backend.channel.service import (
    add_channel_tags,
    bulk_set_channel_domain,
    channel_facets,
    create_channel,
    delete_channel,
    display_names,
    get_channel,
    get_draft,
    get_version,
    list_channels,
    list_versions,
    patch_channel,
    preview_publish,
    remove_channel_tags,
    replace_channel_tags,
    set_channel_active,
    set_channel_domain,
    publish_channel,
    referenced_source_displays,
    save_draft,
    validate_draft,
)
from backend.channel.errors import ChannelNotFound
from backend.channel.monitoring import assess_channel, assess_fleet
import backend.channel.stats  # noqa: F401  registers the channel_run terminal observer
from backend.channel.run_store import get_run_store
from backend.channel.store import ChannelRecord, ChannelVersionRecord, get_channel_store
from backend.core.pagination import PageBounds, PageParams, page_params
from backend.domains.api import read_domain_refs_batch
from backend.entity.subject_displays import entity_subject_displays
from backend.tags.api import (
    KIND_CHANNEL,
    read_assignment,
    read_assignments_batch,
)

router = APIRouter(tags=["channels"])

CHANNEL_PAGE = PageBounds(default_limit=50, max_limit=200)


def _domain_out(domain_ref: object | None) -> ChannelDomainRefOut | None:
    if domain_ref is None:
        return None
    return ChannelDomainRefOut(
        id=domain_ref.id,  # type: ignore[attr-defined]
        name=domain_ref.name,  # type: ignore[attr-defined]
        path=[
            ChannelDomainPathItemOut(id=item.id, name=item.name)
            for item in domain_ref.path  # type: ignore[attr-defined]
        ],
    )


def _channels_out(
    rows: list[tuple[ChannelRecord, tuple[int, datetime, str | None] | None]],
    *,
    user: UserRecord | None = None,
) -> list[ChannelOut]:
    if not rows:
        return []
    channel_ids = [record.id for record, _ in rows]
    assignments = read_assignments_batch(kind=KIND_CHANNEL, subject_ids=channel_ids)
    domain_refs = read_domain_refs_batch(
        [record.domain_id for record, _ in rows if record.domain_id]
    )
    store = get_channel_store()
    pub_refs = store.list_entity_refs(scope="published", channel_ids=channel_ids)
    draft_refs = store.list_entity_refs(scope="draft", channel_ids=channel_ids)

    refs_by_channel: dict[str, tuple[list[str], list[str]]] = {}
    all_entity_ids: list[str] = []
    seen_eids: set[str] = set()
    for record, latest in rows:
        source_refs = pub_refs if latest is not None else draft_refs
        writes: list[str] = []
        reads: list[str] = []
        for ref in source_refs:
            if ref.channel_id != record.id:
                continue
            if ref.role == "write" and ref.entity_id not in writes:
                writes.append(ref.entity_id)
            elif ref.role == "read" and ref.entity_id not in reads:
                reads.append(ref.entity_id)
            if ref.entity_id not in seen_eids:
                seen_eids.add(ref.entity_id)
                all_entity_ids.append(ref.entity_id)
        refs_by_channel[record.id] = (writes, reads)

    displays_by_id: dict[str, Any] = {}
    can_read_entities = False
    if user is not None and all_entity_ids:
        perms = resolve_user_permissions(user, get_role_store())
        can_read_entities = "entity:read" in perms
        if can_read_entities:
            for item in entity_subject_displays(user, all_entity_ids):
                displays_by_id[item.id] = item

    def _target_out(eid: str) -> ChannelEntityTargetOut:
        disp = displays_by_id.get(eid)
        if disp is None:
            return ChannelEntityTargetOut(entity_id=eid, inaccessible=True)
        return ChannelEntityTargetOut(
            entity_id=eid,
            name=disp.name,
            table_name=disp.table_name,
            inaccessible=False,
        )

    out: list[ChannelOut] = []
    for record, latest in rows:
        assignment = assignments.get(record.id) or read_assignment(
            KIND_CHANNEL, record.id
        )
        latest_out = None
        if latest is not None:
            number, published_at, trigger_type = latest
            latest_out = LatestVersionOut(
                number=number,
                published_at=published_at,
                trigger_type=trigger_type,
            )
        writes, reads = refs_by_channel.get(record.id, ([], []))
        eff_trigger = (
            (latest_out.trigger_type if latest_out is not None else None)
            or record.published_trigger_type
            or record.draft_trigger_type
        )
        out.append(
            ChannelOut(
                id=record.id,
                name=record.name,
                description=record.description,
                active=record.active,
                draft_revision=record.draft_revision,
                draft_updated_at=record.draft_updated_at,
                latest_version=latest_out,
                failure_streak=record.failure_streak,
                persistently_failing=record.runs_unhealthy,
                tags=[
                    ChannelTagOut(id=tag.id, name=tag.name) for tag in assignment.tags
                ],
                tag_revision=assignment.tag_revision,
                domain=_domain_out(domain_refs.get(record.domain_id or "")),
                effective_trigger_type=eff_trigger,
                draft_ahead=record.draft_ahead,
                entity_targets=ChannelEntityTargetsOut(
                    writes=[_target_out(eid) for eid in writes],
                    reads=[_target_out(eid) for eid in reads],
                ),
                created_at=record.created_at,
                updated_at=record.updated_at,
            )
        )
    return out


def _channel_out(
    record: ChannelRecord,
    latest: tuple[int, datetime, str | None] | None,
    *,
    user: UserRecord | None = None,
) -> ChannelOut:
    return _channels_out([(record, latest)], user=user)[0]


def _draft_out(record: ChannelRecord, user_id: str) -> DraftResponse:
    return DraftResponse(
        draft_revision=record.draft_revision,
        draft_updated_at=record.draft_updated_at,
        graph=record.draft_graph,
        source_displays=referenced_source_displays(user_id, record.draft_graph),
    )


def _version_summary(
    record: ChannelVersionRecord, names: dict[str, str]
) -> VersionSummaryOut:
    return VersionSummaryOut(
        channel_id=record.channel_id,
        number=record.number,
        published_at=record.published_at,
        published_by_user_id=record.published_by_user_id,
        published_by_name=names.get(record.published_by_user_id),
    )


def _version_out(
    record: ChannelVersionRecord, names: dict[str, str], user_id: str
) -> VersionOut:
    summary = _version_summary(record, names)
    return VersionOut(
        channel_id=summary.channel_id,
        number=summary.number,
        published_at=summary.published_at,
        published_by_user_id=summary.published_by_user_id,
        published_by_name=summary.published_by_name,
        graph=record.graph,
        source_displays=referenced_source_displays(user_id, record.graph),
    )


def _node_type_out(spec: NodeType) -> NodeTypeOut:
    return NodeTypeOut(
        type=spec.type_id,
        family=spec.family,
        label=spec.label,
        summary=spec.summary,
        description=spec.description,
        trigger=spec.trigger,
        container=(
            None
            if spec.container is None
            else ContainerOut(round_templates=list(spec.container.round_templates))
        ),
        inputs=[
            PortOut(
                port=port.port,
                description=port.description,
                coarse_type=port.coarse_type,
            )
            for port in spec.inputs
        ],
        outputs=[
            PortOut(
                port=port.port,
                description=port.description,
                coarse_type=port.coarse_type,
            )
            for port in spec.outputs
        ],
        output_view=OutputViewOut(
            kind=spec.output_view.kind,
            metrics=list(spec.output_view.metrics),
            rows=spec.output_view.rows,
            dataset=spec.output_view.dataset,
            item=spec.output_view.item,
        ),
        config_schema=spec.config_schema,
        permission=spec.permission,
        type_version=spec.type_version,
    )


@router.get("/channel-node-types", response_model=NodeTypeListResponse)
def http_list_node_types(
    user: UserRecord = Depends(require_permission("channel:read")),
) -> NodeTypeListResponse:
    del user
    return NodeTypeListResponse(
        items=[_node_type_out(item) for item in list_node_types()]
    )


@router.get("/channel-dataset-capacity", response_model=DatasetCapacityResponse)
def http_get_dataset_capacity(
    user: UserRecord = Depends(require_permission("channel:read")),
) -> DatasetCapacityResponse:
    del user
    store = get_dataset_store()
    return DatasetCapacityResponse(
        used_bytes=store.used_bytes(),
        ceiling_bytes=_limit_bytes(),
        active_count=store.active_count(),
        ceiling_count=channel_dataset_max_active_count(),
    )


def _dataset_node_name(graph: object, node_id: str) -> str:
    if not isinstance(graph, dict):
        return node_id
    nodes = graph.get("nodes")
    if not isinstance(nodes, list):
        return node_id
    for node in nodes:
        if not isinstance(node, dict) or node.get("id") != node_id:
            continue
        name = node.get("name")
        if isinstance(name, str) and name != "":
            return name
        return node_id
    return node_id


def _dataset_status(status: str) -> Literal["loading", "ready"]:
    if status == "loading":
        return "loading"
    if status == "ready":
        return "ready"
    raise RuntimeError(f"dataset list included status {status}")


def _dataset_list_item(record: DatasetRecord) -> ChannelDatasetListItem:
    run = get_run_store().get_run(record.job_id)
    if run is None:
        channel_id: str | None = None
        channel_name = ""
        node_name = record.node_id
    else:
        channel = get_channel_store().get(run.channel_id)
        channel_id = run.channel_id
        channel_name = channel.name if channel is not None else run.channel_id
        node_name = _dataset_node_name(run.graph, record.node_id)
    return ChannelDatasetListItem(
        id=record.id,
        job_id=record.job_id,
        channel_id=channel_id,
        channel_name=channel_name,
        node_id=record.node_id,
        node_name=node_name,
        status=_dataset_status(record.status),
        size_bytes=record.size_bytes,
        row_count=record.row_count,
        created_at=record.created_at,
        expires_at=record.expires_at,
    )


@router.get("/channel-datasets", response_model=ChannelDatasetListResponse)
def http_list_channel_datasets(
    page: PageParams = Depends(page_params(CHANNEL_PAGE)),
    user: UserRecord = Depends(require_permission("channel:read")),
) -> ChannelDatasetListResponse:
    del user
    records, total = get_dataset_store().page_active(
        limit=page.limit, offset=page.offset
    )
    return ChannelDatasetListResponse(
        items=[_dataset_list_item(record) for record in records],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


@router.post(
    "/channels", response_model=ChannelResponse, status_code=status.HTTP_201_CREATED
)
def http_create_channel(
    body: ChannelCreateRequest,
    user: UserRecord = Depends(require_permission("channel:write")),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> ChannelResponse:
    tags = body.tags
    record = create_channel(
        name=body.name,
        description=body.description,
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
        tag_ids=list(tags.tag_ids) if tags is not None else [],
        names=list(tags.names) if tags is not None else [],
        domain_id=body.domain_id,
    )
    return ChannelResponse(channel=_channel_out(record, None, user=user))


@router.get("/channels", response_model=ChannelListResponse)
def http_list_channels(
    q: str | None = Query(default=None),
    active: bool | None = Query(default=None),
    tag_id: list[str] | None = Query(default=None),
    tag_match: Literal["any", "all"] = Query(default="any"),
    published_trigger_type: str | None = Query(default=None),
    trigger_type: str | None = Query(default=None),
    domain_id: str | None = Query(default=None),
    include_subdomains: bool = Query(default=True),
    uncategorized: bool = Query(default=False),
    untagged: bool = Query(default=False),
    health: Literal["failing", "never_published", "draft_ahead"] | None = Query(
        default=None
    ),
    entity_id: str | None = Query(default=None),
    sort: Literal["updated_desc", "created_desc", "name_asc"] = Query(
        default="updated_desc"
    ),
    page: PageParams = Depends(page_params(CHANNEL_PAGE)),
    user: UserRecord = Depends(require_permission("channel:read")),
) -> ChannelListResponse:
    items, total = list_channels(
        q=q,
        active=active,
        tag_ids=tag_id,
        tag_match=tag_match,
        published_trigger_type=published_trigger_type,
        trigger_type=trigger_type,
        domain_id=domain_id,
        include_subdomains=include_subdomains,
        uncategorized=uncategorized,
        untagged=untagged,
        health=health,
        entity_id=entity_id,
        sort=sort,
        limit=page.limit,
        offset=page.offset,
    )
    return ChannelListResponse(
        items=_channels_out(items, user=user),
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


@router.get("/channels/facets", response_model=ChannelFacetsResponse)
def http_channel_facets(
    user: UserRecord = Depends(require_permission("channel:read")),
) -> ChannelFacetsResponse:
    del user
    return ChannelFacetsResponse.model_validate(channel_facets())


@router.get("/channels/monitoring")
def http_channels_monitoring(
    window: Literal["24h", "7d", "30d"] = Query(default="24h"),
    domain_id: str | None = Query(default=None, min_length=1, max_length=64),
    tag: str | None = Query(default=None, min_length=1, max_length=64),
    q: str | None = Query(default=None, max_length=200),
    status: Literal["healthy", "attention", "unhealthy", "unknown"] | None = Query(
        default=None
    ),
    pillar: Literal["runs", "cadence", "checkpoint", "admission"] | None = Query(
        default=None
    ),
    had_failures: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: UserRecord = Depends(require_permission("channel:read")),
) -> dict[str, Any]:
    del user
    return assess_fleet(
        window=window,
        domain_id=domain_id,
        tag=tag,
        q=q,
        status=status,
        pillar=pillar,
        had_failures=had_failures,
        limit=limit,
        offset=offset,
    )


@router.get("/channels/monitoring/{channel_id}")
def http_channel_monitoring(
    channel_id: str,
    window: Literal["24h", "7d", "30d"] = Query(default="24h"),
    user: UserRecord = Depends(require_permission("channel:read")),
) -> dict[str, Any]:
    found = assess_channel(channel_id, window=window, user=user)
    if found is None:
        raise ChannelNotFound()
    return found


@router.post("/channels/domain", response_model=ChannelBulkDomainResponse)
def http_bulk_set_channel_domain(
    body: ChannelBulkDomainRequest,
    user: UserRecord = Depends(require_permission("channel:write")),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> ChannelBulkDomainResponse:
    rows = bulk_set_channel_domain(
        channel_ids=body.channel_ids,
        domain_id=body.domain_id,
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
    )
    return ChannelBulkDomainResponse(items=_channels_out(rows, user=user))


@router.get("/channels/{channel_id}", response_model=ChannelResponse)
def http_get_channel(
    channel_id: str,
    user: UserRecord = Depends(require_permission("channel:read")),
) -> ChannelResponse:
    record, latest = get_channel(channel_id)
    return ChannelResponse(channel=_channel_out(record, latest, user=user))


@router.put("/channels/{channel_id}/domain", response_model=ChannelResponse)
def http_set_channel_domain(
    channel_id: str,
    body: ChannelDomainAssignRequest,
    user: UserRecord = Depends(require_permission("channel:write")),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> ChannelResponse:
    record, latest = set_channel_domain(
        channel_id=channel_id,
        domain_id=body.domain_id,
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
    )
    return ChannelResponse(channel=_channel_out(record, latest, user=user))


@router.put(
    "/channels/{channel_id}/tags",
    response_model=ChannelTagsReplaceResponse,
)
def http_replace_channel_tags(
    channel_id: str,
    body: ChannelTagsReplaceRequest,
    user: UserRecord = Depends(require_permission("channel:write")),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> ChannelTagsReplaceResponse:
    payload = replace_channel_tags(
        channel_id=channel_id,
        base_revision=body.base_revision,
        tag_ids=list(body.tag_ids),
        names=list(body.names),
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
    )
    return ChannelTagsReplaceResponse.model_validate(payload)


@router.post("/channels/tags/add", response_model=ChannelBulkTagsResponse)
def http_add_channel_tags(
    body: ChannelBulkTagsRequest,
    user: UserRecord = Depends(require_permission("channel:write")),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> ChannelBulkTagsResponse:
    payload = add_channel_tags(
        channel_ids=list(body.channel_ids),
        tag_ids=list(body.tag_ids),
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
    )
    return ChannelBulkTagsResponse.model_validate(payload)


@router.post("/channels/tags/remove", response_model=ChannelBulkTagsResponse)
def http_remove_channel_tags(
    body: ChannelBulkTagsRequest,
    user: UserRecord = Depends(require_permission("channel:write")),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> ChannelBulkTagsResponse:
    payload = remove_channel_tags(
        channel_ids=list(body.channel_ids),
        tag_ids=list(body.tag_ids),
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
    )
    return ChannelBulkTagsResponse.model_validate(payload)


@router.patch("/channels/{channel_id}", response_model=ChannelResponse)
def http_patch_channel(
    channel_id: str,
    body: ChannelPatchRequest,
    user: UserRecord = Depends(require_permission("channel:write")),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> ChannelResponse:
    provided = body.model_dump(exclude_unset=True)
    record, latest = patch_channel(
        channel_id=channel_id,
        name=body.name if "name" in provided else None,
        description=body.description if "description" in provided else None,
        description_set="description" in provided,
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
    )
    return ChannelResponse(channel=_channel_out(record, latest))


@router.post("/channels/{channel_id}/activate", response_model=ChannelResponse)
def http_activate_channel(
    channel_id: str,
    user: UserRecord = Depends(require_permission("channel:write")),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> ChannelResponse:
    record, latest = set_channel_active(
        channel_id=channel_id,
        active=True,
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
    )
    return ChannelResponse(channel=_channel_out(record, latest))


@router.post("/channels/{channel_id}/deactivate", response_model=ChannelResponse)
def http_deactivate_channel(
    channel_id: str,
    user: UserRecord = Depends(require_permission("channel:write")),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> ChannelResponse:
    record, latest = set_channel_active(
        channel_id=channel_id,
        active=False,
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
    )
    return ChannelResponse(channel=_channel_out(record, latest))


@router.delete("/channels/{channel_id}", status_code=status.HTTP_204_NO_CONTENT)
def http_delete_channel(
    channel_id: str,
    user: UserRecord = Depends(require_permission("channel:write")),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> Response:
    delete_channel(
        channel_id=channel_id,
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/channels/{channel_id}/draft", response_model=DraftResponse)
def http_get_draft(
    channel_id: str,
    user: UserRecord = Depends(require_permission("channel:read")),
) -> DraftResponse:
    return _draft_out(get_draft(channel_id), user.id)


@router.put("/channels/{channel_id}/draft", response_model=DraftResponse)
def http_put_draft(
    channel_id: str,
    body: DraftPutRequest,
    user: UserRecord = Depends(require_permission("channel:write")),
    actor_token_id: str | None = Depends(get_actor_token_id),
    roles: RoleStore = Depends(get_role_store),
) -> DraftResponse:
    saved = save_draft(
        channel_id=channel_id,
        base_revision=body.base_revision,
        graph=body.graph.model_dump(mode="json"),
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
        permissions=resolve_user_permissions(user, roles),
    )
    return _draft_out(saved, user.id)


@router.post("/channels/{channel_id}/draft/validate", response_model=ValidateResponse)
def http_validate_draft(
    channel_id: str,
    body: ValidateRequest,
    user: UserRecord = Depends(require_permission("channel:write")),
) -> ValidateResponse:
    del user
    graph = body.graph.model_dump(mode="json")
    problems = validate_draft(channel_id, graph)
    ports = refine_ports(graph, ChannelReferenceResolver(channel_id))
    errors = [problem for problem in problems if problem.severity == "error"]
    return ValidateResponse(
        valid=not errors,
        problems=[
            ProblemOut(
                code=problem.code,
                node_id=problem.node_id,
                edge_id=problem.edge_id,
                path=list(problem.path),
                detail=problem.detail,
                severity=problem.severity if problem.severity == "warning" else "error",
            )
            for problem in problems
        ],
        ports=[
            RefinedPortOut(
                node_id=port.node_id,
                port=port.port,
                direction=port.direction
                if port.direction in {"input", "output"}
                else "output",
                coarse_type=port.coarse_type,
                value_schema=port.schema,
            )
            for port in ports
        ],
        context=context_schema(),
    )


@router.post("/channels/{channel_id}/publish/preview", response_model=ConfirmationOut)
def http_preview_publish(
    channel_id: str,
    user: UserRecord = Depends(require_permission("channel:write")),
) -> ConfirmationOut:
    return ConfirmationOut.model_validate(preview_publish(channel_id))


@router.post(
    "/channels/{channel_id}/publish",
    response_model=PublishResponse,
    status_code=status.HTTP_201_CREATED,
)
def http_publish(
    channel_id: str,
    body: PublishRequest,
    user: UserRecord = Depends(require_permission("channel:write")),
    actor_token_id: str | None = Depends(get_actor_token_id),
    roles: RoleStore = Depends(get_role_store),
) -> PublishResponse:
    version, confirmation = publish_channel(
        channel_id=channel_id,
        draft_revision=body.draft_revision,
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
        permissions=resolve_user_permissions(user, roles),
    )
    names = display_names({version.published_by_user_id})
    return PublishResponse(
        version=_version_out(version, names, user.id),
        confirmation=ConfirmationOut.model_validate(confirmation),
    )


@router.get("/channels/{channel_id}/versions", response_model=VersionListResponse)
def http_list_versions(
    channel_id: str,
    page: PageParams = Depends(page_params(CHANNEL_PAGE)),
    user: UserRecord = Depends(require_permission("channel:read")),
) -> VersionListResponse:
    del user
    records, total = list_versions(channel_id, limit=page.limit, offset=page.offset)
    names = display_names({record.published_by_user_id for record in records})
    return VersionListResponse(
        items=[_version_summary(record, names) for record in records],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


@router.get("/channels/{channel_id}/versions/{number}", response_model=VersionResponse)
def http_get_version(
    channel_id: str,
    number: int,
    user: UserRecord = Depends(require_permission("channel:read")),
) -> VersionResponse:
    record = get_version(channel_id, number)
    names = display_names({record.published_by_user_id})
    return VersionResponse(version=_version_out(record, names, user.id))
