"""User management router implementing docs/api-contracts-users.md."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, status

from backend.core.pagination import PageParams, page_params

from backend.admin.deps import get_actor_token_id, get_current_principal, require_permission
from backend.admin.lifecycle import disable_user, enable_user
from backend.admin.oauth.runtime_store import (
    OAuthRuntimeStore,
    get_oauth_runtime_store,
)
from backend.admin.errors import (
    AccountInvalidLocale,
    AuthForbidden,
    UserInvalidStatus,
    UserNotFound,
    UserSelfDisableForbidden,
)
from backend.admin.locales import DEFAULT_LOCALE, is_supported_locale
from backend.admin.permissions import permissions_include
from backend.admin.principal import Principal
from backend.admin.security import hash_password
from backend.admin.user_payload import build_user_summary
from backend.admin.role_store import RoleStore, get_role_store
from backend.admin.session_store import SessionStore, get_session_store
from backend.admin.user_permissions import permission_sources
from backend.admin.user_role_assignment import (
    AssignmentPreviewReaders,
    AssignmentTarget,
    patch_user_roles,
    plan_patch,
    preview_assignments,
    replace_user_roles,
    require_roles_exist,
)
from backend.admin.user_store import (
    IdentitySource,
    UserRecord,
    UserStore,
    get_user_store,
    normalize_role_ids,
)
from backend.admin.federation.binding_store import get_binding_store
from backend.admin.federation.pending_store import get_pending_store
from backend.admin.schemas.user import (
    EffectivePermissionItem,
    EffectivePermissionsResponse,
    PatchRoleAssignmentsRequest,
    PreviewRoleAssignmentsRequest,
    ReplaceRolesRequest,
    UserLabelOut,
    UserLabelsRequest,
    UserLabelsResponse,
    CreateUserRequest,
    CreateUserResponse,
    GetUserResponse,
    UpdateRoleResponse,
    UpdateStatusRequest,
    UpdateStatusResponse,
    UserFacetsResponse,
    UserListResponse,
)

router = APIRouter(prefix="/users", tags=["users"])


def get_assignment_preview_readers() -> AssignmentPreviewReaders:
    raise RuntimeError("assignment preview readers are not bound")

VALID_STATUSES = {"active", "disabled"}


@router.get("", response_model=UserListResponse)
def list_users(
    _user: UserRecord = Depends(require_permission("users:read")),
    users: UserStore = Depends(get_user_store),
    roles: RoleStore = Depends(get_role_store),
    page: PageParams = Depends(page_params(default_limit=50, max_limit=200)),
    include_system: bool = Query(default=False),
    q: str | None = Query(default=None),
    identity_source: IdentitySource | None = Query(default=None),
) -> UserListResponse:
    records, total = users.list_users(
        limit=page.limit,
        offset=page.offset,
        include_system=include_system,
        q=(q or "").strip() or None,
        identity_source=identity_source,
    )
    return UserListResponse(
        items=[build_user_summary(record, roles) for record in records],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


@router.post(
    "",
    response_model=CreateUserResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_user(
    payload: CreateUserRequest,
    _user: UserRecord = Depends(require_permission("users:write")),
    users: UserStore = Depends(get_user_store),
    roles: RoleStore = Depends(get_role_store),
) -> CreateUserResponse:
    role_ids = require_roles_exist(payload.role_ids or (), roles)

    locale = payload.locale or DEFAULT_LOCALE
    if not is_supported_locale(locale):
        raise AccountInvalidLocale()

    email = payload.email.strip() if payload.email else None
    if email == "":
        email = None

    record = users.create_user(
        account=payload.account,
        display_name=payload.display_name,
        password_hash=hash_password(payload.password),
        role_ids=role_ids,
        assigned_by=_user.id,
        status="active",
        email=email,
        locale=locale,
    )
    return CreateUserResponse(user=build_user_summary(record, roles))


@router.get("/facets", response_model=UserFacetsResponse)
def get_user_facets(
    _user: UserRecord = Depends(require_permission("users:read")),
    users: UserStore = Depends(get_user_store),
) -> UserFacetsResponse:
    total, active, disabled = users.facets()
    bound_users = get_binding_store().count_bound_users()
    _, pending_active = get_pending_store().list_pending(limit=1, offset=0)
    return UserFacetsResponse(
        total=total,
        active=active,
        disabled=disabled,
        federated_bound_users=bound_users,
        pending_identities_active=pending_active,
    )


@router.post("/labels", response_model=UserLabelsResponse)
def read_user_labels(
    body: UserLabelsRequest,
    _user: UserRecord = Depends(require_permission("users:read")),
    users: UserStore = Depends(get_user_store),
) -> UserLabelsResponse:
    ids = dict.fromkeys(body.ids)
    records = users.get_by_ids(ids)
    return UserLabelsResponse(
        items=[
            UserLabelOut.model_validate(records[key], from_attributes=True)
            for key in ids if key in records
        ]
    )


@router.patch("/role-assignments")
def patch_role_assignments(
    payload: PatchRoleAssignmentsRequest,
    request: Request,
    caller: UserRecord = Depends(require_permission("users:write")),
    users: UserStore = Depends(get_user_store),
    roles: RoleStore = Depends(get_role_store),
) -> dict[str, object]:
    updated = patch_user_roles(
        [(item.id, item.base_revision) for item in payload.users],
        add_role_ids=payload.add_role_ids,
        remove_role_ids=payload.remove_role_ids,
        actor_user_id=caller.id,
        actor_token_id=get_actor_token_id(request),
        users=users,
        roles=roles,
    )
    return {"items": [build_user_summary(record, roles) for record in updated]}


@router.post("/role-assignments/preview")
def preview_role_assignments(
    payload: PreviewRoleAssignmentsRequest,
    caller: UserRecord = Depends(require_permission("users:write")),
    users: UserStore = Depends(get_user_store),
    roles: RoleStore = Depends(get_role_store),
    readers: AssignmentPreviewReaders = Depends(get_assignment_preview_readers),
) -> dict[str, object]:
    if payload.user_id and payload.role_ids is not None and payload.base_revision is not None:
        planned = [
            AssignmentTarget(
                user_id=payload.user_id,
                base_revision=payload.base_revision,
                role_ids=normalize_role_ids(payload.role_ids),
            )
        ]
    elif payload.users:
        planned = plan_patch(
            [(item.id, item.base_revision) for item in payload.users],
            add_role_ids=payload.add_role_ids,
            remove_role_ids=payload.remove_role_ids,
            users=users,
        )
    else:
        from backend.admin.errors import UserRolesInvalid

        raise UserRolesInvalid()
    return preview_assignments(
        planned, actor=caller, users=users, roles=roles, readers=readers
    )


@router.get("/{user_id}", response_model=GetUserResponse)
def get_user(
    user_id: str,
    _user: UserRecord = Depends(require_permission("users:read")),
    users: UserStore = Depends(get_user_store),
    roles: RoleStore = Depends(get_role_store),
) -> GetUserResponse:
    record = users.get_by_id(user_id)
    if record is None:
        raise UserNotFound()
    return GetUserResponse(user=build_user_summary(record, roles))


@router.patch("/{user_id}/status", response_model=UpdateStatusResponse)
def update_user_status(
    user_id: str,
    payload: UpdateStatusRequest,
    request: Request,
    caller: UserRecord = Depends(require_permission("users:write")),
    users: UserStore = Depends(get_user_store),
    roles: RoleStore = Depends(get_role_store),
    sessions: SessionStore = Depends(get_session_store),
    oauth_runtime: OAuthRuntimeStore = Depends(get_oauth_runtime_store),
) -> UpdateStatusResponse:
    if payload.status not in VALID_STATUSES:
        raise UserInvalidStatus()

    if payload.status == "disabled":
        updated = disable_user(
            user_id=user_id,
            users=users,
            roles=roles,
            sessions=sessions,
            oauth_runtime=oauth_runtime,
            caller_user_id=caller.id,
            actor_token_id=get_actor_token_id(request),
            enforce_last_super_admin=False,
        )
    else:
        updated = enable_user(
            user_id=user_id,
            users=users,
            caller_user_id=caller.id,
            actor_token_id=get_actor_token_id(request),
        )

    return UpdateStatusResponse(user=build_user_summary(updated, roles))


@router.put("/{user_id}/roles", response_model=UpdateRoleResponse)
def replace_user_role_set(
    user_id: str,
    payload: ReplaceRolesRequest,
    request: Request,
    caller: UserRecord = Depends(require_permission("users:write")),
    users: UserStore = Depends(get_user_store),
    roles: RoleStore = Depends(get_role_store),
) -> UpdateRoleResponse:
    updated = replace_user_roles(
        user_id,
        payload.role_ids,
        base_revision=payload.base_revision,
        actor_user_id=caller.id,
        actor_token_id=get_actor_token_id(request),
        users=users,
        roles=roles,
    )
    return UpdateRoleResponse(user=build_user_summary(updated, roles))


@router.get("/{user_id}/effective-permissions", response_model=EffectivePermissionsResponse)
def read_effective_permissions(
    user_id: str,
    principal: Principal = Depends(get_current_principal),
    users: UserStore = Depends(get_user_store),
    roles: RoleStore = Depends(get_role_store),
) -> EffectivePermissionsResponse:
    if not permissions_include(principal.effective_permissions, "users:read"):
        raise AuthForbidden()
    if not permissions_include(principal.effective_permissions, "roles:read"):
        raise AuthForbidden()
    record = users.get_by_id(user_id)
    if record is None:
        raise UserNotFound()
    return EffectivePermissionsResponse(
        items=[
            EffectivePermissionItem(
                permission=str(item["permission"]),
                role_ids=list(item["role_ids"]),  # type: ignore[arg-type]
            )
            for item in permission_sources(record, roles)
        ]
    )
