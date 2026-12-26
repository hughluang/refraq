"""Console navigation and module-identity router."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from backend.admin.audit import persist_audit_event
from backend.admin.console import CONSOLE_MODULE_CATALOG, build_navigation
from backend.metadata.capture.setup_store import enabled as cdc_enabled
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
from backend.admin.deps import get_actor_token_id, get_current_principal, require_permission
from backend.admin.principal import Principal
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
    principal: Principal = Depends(get_current_principal),
) -> NavigationResponse:
    principal.require("console:access")
    permissions = list(principal.effective_permissions)
    response=NavigationResponse.model_validate(build_navigation(permissions), from_attributes=True)
    if not cdc_enabled():
        for section in response.sections:
            for workspace in section.workspaces:
                workspace.modules=[m for m in workspace.modules if m.id!="mirrors"]
                if workspace.modules:
                    workspace.route=workspace.modules[0].route
            section.workspaces=[w for w in section.workspaces if w.modules]
        response.sections=[s for s in response.sections if s.workspaces]
    return response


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
    principal: Principal = Depends(get_current_principal),
) -> Principal:
    principal.require("console:access", "dashboard:read")
    return principal


@router.get("/dashboard", response_model=DashboardLayoutResponse)
def get_console_dashboard(
    principal: Principal = Depends(_require_dashboard_user),
) -> DashboardLayoutResponse:
    user = principal.user
    permissions = list(principal.effective_permissions)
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
    principal: Principal = Depends(_require_dashboard_user),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> DashboardLayoutResponse:
    user = principal.user
    permissions = list(principal.effective_permissions)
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
    principal: Principal = Depends(_require_dashboard_user),
    actor_token_id: str | None = Depends(get_actor_token_id),
) -> DashboardLayoutResponse:
    user = principal.user
    permissions = list(principal.effective_permissions)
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
    principal: Principal = Depends(_require_dashboard_user),
) -> DashboardSignalsResponse:
    items, total = collect_attention_signals(principal.user)
    return DashboardSignalsResponse(
        total=total,
        items=[DashboardSignalItemOut.model_validate(item) for item in items],
    )
