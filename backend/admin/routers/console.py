"""Console navigation and module-identity router."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from backend.admin.audit import persist_audit_event
from backend.admin.console import CONSOLE_MODULE_CATALOG, build_navigation
from backend.admin.dashboard import (
    SCHEMA_VERSION,
    catalog_for_permissions,
    collect_attention_signals,
    get_dashboard_store,
    is_window_permitted,
    synthesize_default_layout,
    validate_dashboard_items,
    CATALOG_BY_KIND,
)
from backend.admin.deps import get_actor_token_id, get_current_user, require_permission, resolve_user_permissions
from backend.admin.errors import AuthForbidden
from backend.admin.role_store import RoleStore, get_role_store
from backend.admin.user_store import UserRecord
from backend.admin.schemas.console import (
    DashboardLayoutItemOut,
    DashboardLayoutResponse,
    DashboardLayoutUpdateRequest,
    DashboardSignalItemOut,
    DashboardSignalsResponse,
    DashboardWindowSpecOut,
    ModuleIdentitiesResponse,
    NavigationResponse,
)

router = APIRouter(prefix="/console", tags=["console"])


@router.get("/navigation", response_model=NavigationResponse)
def get_navigation(
    user: UserRecord = Depends(require_permission("console:access")),
    roles: RoleStore = Depends(get_role_store),
) -> NavigationResponse:
    permissions = resolve_user_permissions(user, roles)
    return NavigationResponse.model_validate(build_navigation(permissions), from_attributes=True)


@router.get("/module-identities", response_model=ModuleIdentitiesResponse)
def get_module_identities(
    _user: UserRecord = Depends(require_permission("console:access")),
) -> ModuleIdentitiesResponse:
    return ModuleIdentitiesResponse.from_catalog(CONSOLE_MODULE_CATALOG)


def _catalog_out(permissions: list[str]) -> list[DashboardWindowSpecOut]:
    return [
        DashboardWindowSpecOut(
            kind=spec.kind,
            category=spec.category,
            title_key=spec.title_key,
            description_key=spec.description_key,
            allow_multiple=spec.allow_multiple,
            default_w=spec.default_w,
            default_h=spec.default_h,
            min_w=spec.min_w,
            min_h=spec.min_h,
            max_w=spec.max_w,
            max_h=spec.max_h,
        )
        for spec in catalog_for_permissions(permissions)
    ]


def _present_layout_items(
    raw_items: list[dict], permissions: list[str]
) -> list[DashboardLayoutItemOut]:
    perm_set = set(permissions)
    out: list[DashboardLayoutItemOut] = []
    for raw in raw_items:
        spec = CATALOG_BY_KIND.get(str(raw.get("kind") or ""))
        if spec is None or not is_window_permitted(spec, perm_set):
            continue
        out.append(DashboardLayoutItemOut.model_validate(raw))
    return out


def _require_dashboard_user(
    user: UserRecord = Depends(get_current_user),
    roles: RoleStore = Depends(get_role_store),
) -> UserRecord:
    perms = set(resolve_user_permissions(user, roles))
    if "console:access" not in perms or "dashboard:read" not in perms:
        raise AuthForbidden()
    return user


@router.get("/dashboard", response_model=DashboardLayoutResponse)
def get_console_dashboard(
    user: UserRecord = Depends(_require_dashboard_user),
    roles: RoleStore = Depends(get_role_store),
) -> DashboardLayoutResponse:
    permissions = resolve_user_permissions(user, roles)
    stored = get_dashboard_store().get(user.id)
    if stored is not None:
        return DashboardLayoutResponse(
            is_customized=True,
            schema_version=stored.schema_version,
            updated_at=stored.updated_at,
            items=_present_layout_items(stored.items, permissions),
            catalog=_catalog_out(permissions),
        )
    return DashboardLayoutResponse(
        is_customized=False,
        schema_version=SCHEMA_VERSION,
        updated_at=None,
        items=_present_layout_items(synthesize_default_layout(permissions), permissions),
        catalog=_catalog_out(permissions),
    )


@router.put("/dashboard", response_model=DashboardLayoutResponse)
def put_console_dashboard(
    payload: DashboardLayoutUpdateRequest,
    user: UserRecord = Depends(_require_dashboard_user),
    roles: RoleStore = Depends(get_role_store),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> DashboardLayoutResponse:
    permissions = resolve_user_permissions(user, roles)
    cleaned = validate_dashboard_items(
        [item.model_dump() for item in payload.items],
        permissions,
    )
    saved = get_dashboard_store().upsert(
        user.id,
        schema_version=payload.schema_version,
        items=cleaned,
    )
    persist_audit_event(
        actor_user_id=user.id,
        actor_token_id=actor_token_id,
        resource_type="dashboard",
        resource_id=user.id,
        action="dashboard.update",
        result="success",
        detail={"item_count": len(cleaned)},
    )
    return DashboardLayoutResponse(
        is_customized=True,
        schema_version=saved.schema_version,
        updated_at=saved.updated_at,
        items=_present_layout_items(saved.items, permissions),
        catalog=_catalog_out(permissions),
    )


@router.delete("/dashboard", response_model=DashboardLayoutResponse)
def delete_console_dashboard(
    user: UserRecord = Depends(_require_dashboard_user),
    roles: RoleStore = Depends(get_role_store),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> DashboardLayoutResponse:
    permissions = resolve_user_permissions(user, roles)
    deleted = get_dashboard_store().delete(user.id)
    if deleted:
        persist_audit_event(
            actor_user_id=user.id,
            actor_token_id=actor_token_id,
            resource_type="dashboard",
            resource_id=user.id,
            action="dashboard.reset",
            result="success",
            detail={},
        )
    return DashboardLayoutResponse(
        is_customized=False,
        schema_version=SCHEMA_VERSION,
        updated_at=None,
        items=_present_layout_items(synthesize_default_layout(permissions), permissions),
        catalog=_catalog_out(permissions),
    )


@router.get("/dashboard/signals", response_model=DashboardSignalsResponse)
def get_console_dashboard_signals(
    user: UserRecord = Depends(_require_dashboard_user),
) -> DashboardSignalsResponse:
    items, total = collect_attention_signals(user)
    return DashboardSignalsResponse(
        total=total,
        items=[DashboardSignalItemOut.model_validate(item) for item in items],
    )
