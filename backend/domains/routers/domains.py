"""Business Domain HTTP routers."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Response, status

from backend.admin.deps import (
    get_actor_token_id,
    get_current_user,
    require_permission,
)
from backend.admin.errors import AuthForbidden
from backend.admin.permissions import permissions_include
from backend.admin.role_store import RoleStore, get_role_store
from backend.admin.user_permissions import user_effective_permissions
from backend.admin.user_store import UserRecord
from backend.domains.records import DomainRecord
from backend.domains.schemas.domains import (
    DomainBreadcrumbOut,
    DomainCouplingOut,
    DomainCouplingsResponse,
    DomainCreateRequest,
    DomainLandscapeActivityResponse,
    DomainLandscapeResponse,
    DomainOut,
    DomainPatchRequest,
    DomainRelationsResponse,
    DomainReorderRequest,
    DomainReorderResponse,
    DomainResponse,
    DomainTransferRequest,
    DomainTransferResponse,
    DomainTreeNodeOut,
    DomainTreeResponse,
    LandscapeActivityOut,
    LandscapeAssetOut,
    LandscapeDomainOut,
    LandscapeEdgeOut,
    RelationChannelCallOut,
    RelationChannelOut,
    RelationEdgeOut,
    RelationEntityOut,
    RelationEntityReferenceOut,
)
from backend.domains.service import (
    DomainRelationsPort,
    DomainTreeNode,
    create_domain,
    delete_domain,
    get_domain,
    get_domain_couplings,
    get_domain_relations_port,
    get_domain_relations,
    list_domain_tree,
    reorder_domains,
    transfer_domain,
    update_domain,
)
from backend.domains.store import DomainStore, get_domain_store

router = APIRouter(tags=["domains"])

_READ_PERMISSIONS = ("domain:read", "entity:read", "channel:read")


def require_domain_read_access(
    user: UserRecord = Depends(get_current_user),
    roles: RoleStore = Depends(get_role_store),
) -> UserRecord:
    perms = user_effective_permissions(user, roles)
    if any(permissions_include(perms, key) for key in _READ_PERMISSIONS):
        return user
    raise AuthForbidden()


def _domain_out(record: DomainRecord) -> DomainOut:
    return DomainOut(
        id=record.id,
        name=record.name,
        description=record.description,
        parent_id=record.parent_id,
        sort_order=record.sort_order,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _tree_node_out(root: DomainTreeNode) -> DomainTreeNodeOut:
    order: list[DomainTreeNode] = []
    stack: list[DomainTreeNode] = [root]
    while stack:
        node = stack.pop()
        order.append(node)
        stack.extend(reversed(node.children))
    built: dict[str, DomainTreeNodeOut] = {}
    for node in reversed(order):
        built[node.record.id] = DomainTreeNodeOut(
            id=node.record.id,
            name=node.record.name,
            description=node.record.description,
            parent_id=node.record.parent_id,
            sort_order=node.record.sort_order,
            depth=node.depth,
            path=[
                DomainBreadcrumbOut(id=item["id"], name=item["name"])
                for item in node.path
            ],
            direct_entity_count=node.direct_entity_count,
            direct_channel_count=node.direct_channel_count,
            entity_count=node.entity_count,
            channel_count=node.channel_count,
            children=[built[child.record.id] for child in node.children],
        )
    return built[root.record.id]


@router.get("/domains/tree", response_model=DomainTreeResponse)
def http_domain_tree(
    user: UserRecord = Depends(require_domain_read_access),
) -> DomainTreeResponse:
    roots, uncat_ent, uncat_chn = list_domain_tree(user)
    return DomainTreeResponse(
        domains=[_tree_node_out(node) for node in roots],
        uncategorized_entity_count=uncat_ent,
        uncategorized_channel_count=uncat_chn,
    )


@router.get("/domains/couplings", response_model=DomainCouplingsResponse)
def http_domain_couplings(
    user: UserRecord = Depends(require_domain_read_access),
    roles: RoleStore = Depends(get_role_store),
) -> DomainCouplingsResponse:
    perms = user_effective_permissions(user, roles)
    rows = get_domain_couplings(
        user=user,
        include_entities=permissions_include(perms, "entity:read"),
        include_channels=permissions_include(perms, "channel:read"),
    )
    return DomainCouplingsResponse(
        couplings=[DomainCouplingOut.model_validate(item) for item in rows]
    )


@router.get("/domains/landscape", response_model=DomainLandscapeResponse)
def http_domain_landscape(
    user: UserRecord = Depends(require_domain_read_access),
    roles: RoleStore = Depends(get_role_store),
    store: DomainStore = Depends(get_domain_store),
    relations: DomainRelationsPort = Depends(get_domain_relations_port),
) -> DomainLandscapeResponse:
    perms = user_effective_permissions(user, roles)
    assets, edges = relations.build_landscape(
        user,
        include_entities=permissions_include(perms, "entity:read"),
        include_channels=permissions_include(perms, "channel:read"),
    )
    return DomainLandscapeResponse(
        domains=[
            LandscapeDomainOut(id=row.id, name=row.name, parent_id=row.parent_id)
            for row in store.list_all()
        ],
        assets=[LandscapeAssetOut.model_validate(row) for row in assets],
        edges=[LandscapeEdgeOut.model_validate(row) for row in edges],
    )


@router.get("/domains/landscape/activity", response_model=DomainLandscapeActivityResponse)
def http_domain_landscape_activity(
    user: UserRecord = Depends(require_domain_read_access),
    roles: RoleStore = Depends(get_role_store),
    relations: DomainRelationsPort = Depends(get_domain_relations_port),
) -> DomainLandscapeActivityResponse:
    perms = user_effective_permissions(user, roles)
    rows = relations.build_landscape_activity(
        user,
        include_entities=permissions_include(perms, "entity:read"),
        include_channels=permissions_include(perms, "channel:read"),
    )
    return DomainLandscapeActivityResponse(
        assets=[LandscapeActivityOut.model_validate(row) for row in rows],
    )


@router.post(
    "/domains",
    response_model=DomainResponse,
    status_code=status.HTTP_201_CREATED,
)
def http_create_domain(
    body: DomainCreateRequest,
    user: UserRecord = Depends(require_permission("domain:write")),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> DomainResponse:
    created = create_domain(
        name=body.name,
        description=body.description,
        parent_id=body.parent_id,
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
    )
    return DomainResponse(domain=_domain_out(created))


@router.post("/domains/reorder", response_model=DomainReorderResponse)
def http_reorder_domains(
    body: DomainReorderRequest,
    user: UserRecord = Depends(require_permission("domain:write")),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> DomainReorderResponse:
    reordered = reorder_domains(
        parent_id=body.parent_id,
        ordered_ids=body.ordered_ids,
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
    )
    return DomainReorderResponse(domains=[_domain_out(item) for item in reordered])


@router.get("/domains/{domain_id}", response_model=DomainResponse)
def http_get_domain(
    domain_id: str,
    _user: UserRecord = Depends(require_domain_read_access),
) -> DomainResponse:
    return DomainResponse(domain=_domain_out(get_domain(domain_id)))


@router.patch("/domains/{domain_id}", response_model=DomainResponse)
def http_patch_domain(
    domain_id: str,
    body: DomainPatchRequest,
    user: UserRecord = Depends(require_permission("domain:write")),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> DomainResponse:
    updated = update_domain(
        domain_id,
        name=body.name,
        name_set="name" in body.model_fields_set,
        description=body.description,
        description_set="description" in body.model_fields_set,
        parent_id=body.parent_id,
        parent_id_set="parent_id" in body.model_fields_set,
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
    )
    return DomainResponse(domain=_domain_out(updated))


@router.delete(
    "/domains/{domain_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
def http_delete_domain(
    domain_id: str,
    user: UserRecord = Depends(require_permission("domain:write")),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> Response:
    delete_domain(
        domain_id,
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/domains/{domain_id}/transfer", response_model=DomainTransferResponse)
def http_transfer_domain(
    domain_id: str,
    body: DomainTransferRequest,
    user: UserRecord = Depends(require_permission("domain:write")),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> DomainTransferResponse:
    result = transfer_domain(
        domain_id,
        target_domain_id=body.target_domain_id,
        move_subdomains=body.move_subdomains,
        move_entities=body.move_entities,
        move_channels=body.move_channels,
        delete_source=body.delete_source,
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
    )
    return DomainTransferResponse.model_validate(result)


@router.get("/domains/{domain_id}/relations", response_model=DomainRelationsResponse)
def http_domain_relations(
    domain_id: str,
    include_subdomains: bool = Query(default=True),
    include_isolated: bool = Query(default=False),
    user: UserRecord = Depends(require_domain_read_access),
    roles: RoleStore = Depends(get_role_store),
) -> DomainRelationsResponse:
    perms = user_effective_permissions(user, roles)
    payload = get_domain_relations(
        domain_id,
        user=user,
        include_subdomains=include_subdomains,
        include_entities=permissions_include(perms, "entity:read"),
        include_channels=permissions_include(perms, "channel:read"),
        include_isolated=include_isolated,
    )
    return DomainRelationsResponse(
        domain=_domain_out(payload["domain"]),
        path=[DomainBreadcrumbOut.model_validate(item) for item in payload["path"]],
        entities=[
            RelationEntityOut.model_validate(item) for item in payload["entities"]
        ],
        channels=[
            RelationChannelOut.model_validate(item) for item in payload["channels"]
        ],
        edges=[RelationEdgeOut.model_validate(item) for item in payload["edges"]],
        entity_references=[
            RelationEntityReferenceOut.model_validate(item)
            for item in payload["entity_references"]
        ],
        channel_calls=[
            RelationChannelCallOut.model_validate(item)
            for item in payload["channel_calls"]
        ],
        isolated_entity_count=payload["isolated_entity_count"],
        isolated_channel_count=payload["isolated_channel_count"],
    )
