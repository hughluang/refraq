"""Current-user Entity MCP catalog. Same crop as tools/list."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from backend.admin.deps import get_current_user
from backend.admin.user_permissions import user_effective_permissions
from backend.admin.role_store import RoleStore, get_role_store
from backend.admin.user_store import UserRecord
from backend.entity.mcp.catalog import MCP_PUBLIC_PATH, tools_for_permissions
from backend.entity.schemas.mcp import McpCatalogResponse

router = APIRouter(tags=["entity-mcp"])


@router.get("/mcp/entity/catalog", response_model=McpCatalogResponse)
def get_entity_mcp_catalog(
    user: UserRecord = Depends(get_current_user),
    roles: RoleStore = Depends(get_role_store),
) -> McpCatalogResponse:
    perms = user_effective_permissions(user, roles)
    return McpCatalogResponse(
        public_path=MCP_PUBLIC_PATH,
        tools=tools_for_permissions(perms),
    )
