"""Current-user Metadata MCP catalog and Metadata external service health."""

from __future__ import annotations

from dataclasses import asdict
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Depends, Query

from backend.admin.deps import get_current_user
from backend.admin.user_permissions import user_effective_permissions
from backend.admin.errors import AuthForbidden
from backend.admin.host.prometheus import PrometheusRead
from backend.admin.permissions import permissions_include
from backend.admin.role_store import RoleStore, get_role_store
from backend.admin.service_health import AdminProcessLiveness
from backend.admin.user_store import UserRecord
from backend.core.config import get_settings
from backend.metadata.mcp_catalog import MCP_PUBLIC_PATH, tools_for_permissions
from backend.metadata.schemas.mcp import (
    McpCatalogResponse,
    MetadataServiceHealthResponse,
)
from backend.metadata.service_health import (
    assess_metadata_service,
    viewer_for_metadata,
)

router = APIRouter(tags=["mcp"])


@router.get(f"{MCP_PUBLIC_PATH}/catalog", response_model=McpCatalogResponse)
def get_mcp_catalog(
    user: UserRecord = Depends(get_current_user),
    roles: RoleStore = Depends(get_role_store),
) -> McpCatalogResponse:
    perms = user_effective_permissions(user, roles)
    return McpCatalogResponse(
        public_path=MCP_PUBLIC_PATH,
        tools=tools_for_permissions(perms),
    )


@router.get("/metadata/service-health", response_model=MetadataServiceHealthResponse)
def http_metadata_service_health(
    window: Annotated[Literal["1h", "24h", "7d"], Query()] = "1h",
    user: UserRecord = Depends(get_current_user),
    roles: RoleStore = Depends(get_role_store),
) -> MetadataServiceHealthResponse:
    perms = user_effective_permissions(user, roles)
    if not (
        permissions_include(perms, "metadata:read")
        or permissions_include(perms, "host:read")
    ):
        raise AuthForbidden()
    viewer = viewer_for_metadata(user, perms)
    liveness = AdminProcessLiveness().probe("mcp")
    base_url = get_settings().refraq_prometheus_url
    if base_url:
        with httpx.Client(
            timeout=1.5,
            limits=httpx.Limits(max_connections=1, max_keepalive_connections=1),
        ) as client:
            assessment = assess_metadata_service(
                viewer,
                window=window,
                prom=PrometheusRead(client, base_url),
                liveness=liveness,
            )
    else:
        assessment = assess_metadata_service(
            viewer,
            window=window,
            prom=None,
            liveness=liveness,
        )
    return MetadataServiceHealthResponse.model_validate(asdict(assessment))
