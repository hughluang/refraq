"""Role and permission catalog router implementing docs/api-contracts-roles.md."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query, Response, status

from backend.admin import roles as role_domain
from backend.admin.deps import get_actor_token_id, require_permission
from backend.admin.errors import RoleNotFound
from backend.admin.federation.config import validate_role_not_default_for_providers
from backend.admin.federation.provider_store import ProviderStore, get_provider_store
from backend.admin.permissions import CATALOG_REVISION, PERMISSION_CATALOG
from backend.admin.role_store import RoleRecord, RoleStore, get_role_store
from backend.admin.roles import effective_permissions
from backend.admin.schemas.role import (
    CreateRoleRequest,
    PermissionCatalogResponse,
    PreviewRoleRequest,
    RoleListResponse,
    RoleResponse,
    RoleSummary,
    UpdateRoleRequest,
)
from backend.admin.user_role_assignment import preview_role_definition
from backend.admin.user_store import UserRecord, UserStore, get_user_store
from backend.core.pagination import PageParams, page_params

router = APIRouter(tags=["roles"])


def _to_summary(record: RoleRecord, users: UserStore) -> RoleSummary:
    return RoleSummary(
        id=record.id,
        key=record.key,
        name=record.name,
        permissions=effective_permissions(record),
        locked=record.locked,
        revision=record.revision,
        user_count=users.count_by_role_id(record.id),
    )


@router.get("/permissions", response_model=PermissionCatalogResponse)
def list_permissions(
    _user: UserRecord = Depends(require_permission("roles:read")),
) -> PermissionCatalogResponse:
    return PermissionCatalogResponse(
        items=list(PERMISSION_CATALOG), catalog_revision=CATALOG_REVISION
    )


@router.get("/roles", response_model=RoleListResponse)
def list_roles(
    _user: UserRecord = Depends(require_permission("roles:read")),
    roles: RoleStore = Depends(get_role_store),
    users: UserStore = Depends(get_user_store),
    page: PageParams = Depends(page_params(default_limit=50, max_limit=200)),
    q: str | None = Query(default=None),
    purpose: Literal["identity_provider_default"] | None = Query(default=None),
) -> RoleListResponse:
    records, total = roles.list_roles(
        q=q,
        limit=page.limit,
        offset=page.offset,
        for_provider_default=purpose == "identity_provider_default",
    )
    return RoleListResponse(
        items=[_to_summary(record, users) for record in records],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


@router.post(
    "/roles",
    response_model=RoleResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_role(
    payload: CreateRoleRequest,
    _user: UserRecord = Depends(require_permission("roles:write")),
    actor_token_id: str | None = Depends(get_actor_token_id),
    roles: RoleStore = Depends(get_role_store),
    users: UserStore = Depends(get_user_store),
) -> RoleResponse:
    role_domain.check_catalog(payload.catalog_revision)
    record = role_domain.create_role(
        roles,
        actor_user_id=_user.id,
        actor_token_id=actor_token_id,
        key=payload.key,
        name=payload.name,
        permissions=payload.permissions,
    )
    return RoleResponse(role=_to_summary(record, users))


@router.get("/roles/{role_id}", response_model=RoleResponse)
def get_role(
    role_id: str,
    _user: UserRecord = Depends(require_permission("roles:read")),
    roles: RoleStore = Depends(get_role_store),
    users: UserStore = Depends(get_user_store),
) -> RoleResponse:
    record = roles.get_by_id(role_id)
    if record is None:
        raise RoleNotFound()
    return RoleResponse(role=_to_summary(record, users))


@router.post("/roles/{role_id}/preview")
def preview_role(
    role_id: str,
    payload: PreviewRoleRequest,
    actor: UserRecord = Depends(require_permission("roles:write")),
    roles: RoleStore = Depends(get_role_store),
    users: UserStore = Depends(get_user_store),
) -> dict[str, object]:
    return preview_role_definition(
        role_id,
        payload.permissions,
        actor=actor,
        users=users,
        roles=roles,
    )


@router.patch("/roles/{role_id}", response_model=RoleResponse)
def update_role(
    role_id: str,
    payload: UpdateRoleRequest,
    _user: UserRecord = Depends(require_permission("roles:write")),
    actor_token_id: str | None = Depends(get_actor_token_id),
    roles: RoleStore = Depends(get_role_store),
    users: UserStore = Depends(get_user_store),
    providers: ProviderStore = Depends(get_provider_store),
) -> RoleResponse:
    def validate(role: RoleRecord) -> None:
        records, _total = providers.list_providers(limit=None, offset=0)
        validate_role_not_default_for_providers(role, records)

    role_domain.check_catalog(payload.catalog_revision)
    record = role_domain.update_role(
        roles,
        role_id,
        actor_user_id=_user.id,
        actor_token_id=actor_token_id,
        base_revision=payload.base_revision,
        name=payload.name,
        permissions=payload.permissions,
        validate=validate,
    )
    return RoleResponse(role=_to_summary(record, users))


@router.delete("/roles/{role_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_role(
    role_id: str,
    base_revision: int = Query(ge=1),
    _user: UserRecord = Depends(require_permission("roles:write")),
    actor_token_id: str | None = Depends(get_actor_token_id),
    roles: RoleStore = Depends(get_role_store),
    users: UserStore = Depends(get_user_store),
) -> Response:
    role_domain.delete_role(
        roles,
        role_id,
        base_revision=base_revision,
        users=users,
        actor_user_id=_user.id,
        actor_token_id=actor_token_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
