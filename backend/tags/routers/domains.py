"""Business Domain HTTP routers."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Response, status

from backend.admin.deps import (
    get_actor_token_id,
    get_current_user,
    require_permission,
    resolve_user_permissions,
)
from backend.admin.errors import AuthForbidden
from backend.admin.permissions import permissions_include
from backend.admin.role_store import RoleStore, get_role_store
from backend.admin.user_store import UserRecord
from backend.tags.domains import (
    DomainTreeNode,
    create_domain,
    delete_domain,
    get_domain,
    get_domain_panorama,
    list_domain_tree,
    update_domain,
)
from backend.tags.records import DomainRecord
from backend.tags.schemas.domains import (
    DomainBreadcrumbOut,
    DomainCreateRequest,
    DomainOut,
    DomainPanoramaResponse,
    DomainPatchRequest,
    DomainResponse,
    DomainTreeNodeOut,
    DomainTreeResponse,
    PanoramaChannelCallOut,
    PanoramaChannelOut,
    PanoramaEdgeOut,
    PanoramaEntityOut,
    PanoramaEntityReferenceOut,
)

router = APIRouter(tags=["domains"])

_TREE_PERMISSIONS = ("domain:read", "entity:read", "channel:read")


def require_domain_tree_access(
    user: UserRecord = Depends(get_current_user),
    roles: RoleStore = Depends(get_role_store),
) -> UserRecord:
    perms = resolve_user_permissions(user, roles)
    if any(permissions_include(perms, key) for key in _TREE_PERMISSIONS):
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


def _tree_node_out(node: DomainTreeNode) -> DomainTreeNodeOut:
    return DomainTreeNodeOut(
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
        children=[_tree_node_out(child) for child in node.children],
    )


@router.get("/domains/tree", response_model=DomainTreeResponse)
def http_domain_tree(
    user: UserRecord = Depends(require_domain_tree_access),
) -> DomainTreeResponse:
    roots, uncat_ent, uncat_chn = list_domain_tree(user)
    return DomainTreeResponse(
        domains=[_tree_node_out(node) for node in roots],
        uncategorized_entity_count=uncat_ent,
        uncategorized_channel_count=uncat_chn,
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
        sort_order=body.sort_order,
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
    )
    return DomainResponse(domain=_domain_out(created))


@router.get("/domains/{domain_id}", response_model=DomainResponse)
def http_get_domain(
    domain_id: str,
    _user: UserRecord = Depends(require_permission("domain:read")),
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
        sort_order=body.sort_order,
        sort_order_set="sort_order" in body.model_fields_set,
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


@router.get("/domains/{domain_id}/panorama", response_model=DomainPanoramaResponse)
def http_domain_panorama(
    domain_id: str,
    include_subdomains: bool = Query(default=True),
    user: UserRecord = Depends(require_permission("domain:read")),
    roles: RoleStore = Depends(get_role_store),
) -> DomainPanoramaResponse:
    perms = resolve_user_permissions(user, roles)
    payload = get_domain_panorama(
        domain_id,
        user=user,
        include_subdomains=include_subdomains,
        include_entities=permissions_include(perms, "entity:read"),
        include_channels=permissions_include(perms, "channel:read"),
    )
    return DomainPanoramaResponse(
        domain=_domain_out(payload["domain"]),
        path=[DomainBreadcrumbOut.model_validate(item) for item in payload["path"]],
        subdomains=[_domain_out(item) for item in payload["subdomains"]],
        entities=[
            PanoramaEntityOut.model_validate(item) for item in payload["entities"]
        ],
        channels=[
            PanoramaChannelOut.model_validate(item) for item in payload["channels"]
        ],
        edges=[PanoramaEdgeOut.model_validate(item) for item in payload["edges"]],
        entity_references=[
            PanoramaEntityReferenceOut.model_validate(item)
            for item in payload["entity_references"]
        ],
        channel_calls=[
            PanoramaChannelCallOut.model_validate(item)
            for item in payload["channel_calls"]
        ],
    )
