"""Single MCP tool catalog: name, required Permission, description, execution class."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from backend.admin.permissions import permissions_include
from backend.admin.principal import ResourceSurface
from backend.metadata.mcp_guidance import TOOL_DESCRIPTIONS

MCP_PUBLIC_PATH = ResourceSurface.METADATA_MCP.path
TOOLS_LIST_TTL_MS = 30_000

Execution = Literal["read", "write"]
Capability = Literal["search", "catalog_read", "join_path", "query", "semantics_write"]
OutcomeClass = Literal["service", "caller"]

CAPABILITY_ORDER: tuple[Capability, ...] = (
    "search",
    "catalog_read",
    "join_path",
    "query",
    "semantics_write",
)


@dataclass(frozen=True, slots=True)
class McpToolSpec:
    name: str
    permission: str
    description: str
    execution: Execution
    capability: Capability


def _tool(
    name: str, permission: str, execution: Execution, capability: Capability
) -> McpToolSpec:
    return McpToolSpec(name, permission, TOOL_DESCRIPTIONS[name], execution, capability)


MCP_TOOLS: tuple[McpToolSpec, ...] = (
    _tool("search_sources", "sources:read", "read", "catalog_read"),
    _tool("get_source", "sources:read", "read", "catalog_read"),
    _tool("list_objects", "metadata:read", "read", "catalog_read"),
    _tool("get_object", "metadata:read", "read", "catalog_read"),
    _tool("get_object_semantics", "metadata:read", "read", "catalog_read"),
    _tool("get_object_columns", "metadata:read", "read", "catalog_read"),
    _tool("get_object_ddl", "metadata:read", "read", "catalog_read"),
    _tool("set_object_semantics", "metadata:write", "write", "semantics_write"),
    _tool("set_column_semantics", "metadata:write", "write", "semantics_write"),
    _tool("list_semantics_changes", "metadata:read", "read", "catalog_read"),
    _tool("search_objects", "metadata:read", "read", "search"),
    _tool("search_columns", "metadata:read", "read", "search"),
    _tool("list_joins", "metadata:read", "read", "catalog_read"),
    _tool("upsert_join", "metadata:write", "write", "semantics_write"),
    _tool("patch_join", "metadata:write", "write", "semantics_write"),
    _tool("reject_join", "metadata:write", "write", "semantics_write"),
    _tool("restore_join", "metadata:write", "write", "semantics_write"),
    _tool("upsert_joins", "metadata:write", "write", "semantics_write"),
    _tool("delete_join", "metadata:write", "write", "semantics_write"),
    _tool("find_join_path", "metadata:read", "read", "join_path"),
    _tool("run_sql", "query:run", "read", "query"),
)

MCP_TOOL_CAPABILITIES: Mapping[str, Capability] = {
    spec.name: spec.capability for spec in MCP_TOOLS
}

HTTP_CAPABILITIES: Mapping[str, Capability] = {
    "/catalog/objects/search": "search",
    "/catalog/columns/search": "search",
    "/catalog/objects/resolve": "catalog_read",
    "/objects/{object_id}": "catalog_read",
    "/objects/{object_id}/ddl": "catalog_read",
    "/sources/{source_id}/objects": "catalog_read",
    "/objects/{object_id}/joins": "catalog_read",
    "/joins/path": "join_path",
    "/sources/{source_id}/query": "query",
    "/objects/{object_id}/sample": "query",
    "/objects/{object_id}/semantics": "semantics_write",
    "/columns/{column_id}/semantics": "semantics_write",
    "/objects/{object_id}/columns/semantics": "semantics_write",
    "/joins": "semantics_write",
    "/joins:batch": "semantics_write",
    "/joins/{join_id}": "semantics_write",
    "/joins/{join_id}/reject": "semantics_write",
    "/joins/{join_id}/restore": "semantics_write",
}

_CALLER_EXACT_CODES = frozenset(
    {
        "FIELD_VALUE_MISSING",
        "JOIN_ALREADY_DEFINED",
        "JOIN_ALREADY_REJECTED",
        "JOIN_DELETE_AUTOMATIC",
        "JOIN_NOT_REJECTED",
        "JOIN_PATH_UNAVAILABLE",
        "JOIN_REJECTED",
        "QUERY_MULTI_STATEMENT",
        "QUERY_NOT_READONLY",
        "QUERY_ROW_LIMIT",
        "SOURCE_NOT_DISABLED",
        "SOURCE_VALIDATION_ERROR",
    }
)
_CALLER_SUFFIXES = (
    "_INVALID",
    "_NOT_FOUND",
    "_REQUIRED",
    "_UNKNOWN",
    "_UNSUPPORTED",
)


def classify_outcome(code: str) -> OutcomeClass:
    """Classify a Metadata outcome problem code as caller error or service error."""
    normalized = (code or "").strip().upper()
    if normalized.startswith("AUTH_"):
        return "caller"
    if normalized in _CALLER_EXACT_CODES:
        return "caller"
    if normalized.endswith(_CALLER_SUFFIXES):
        return "caller"
    return "service"


def capability_for_target(surface: str, target: str) -> Capability:
    if surface == "metadata_mcp":
        return MCP_TOOL_CAPABILITIES.get(target, "catalog_read")
    return HTTP_CAPABILITIES.get(target, "catalog_read")


def tools_for_permissions(permissions: list[str]) -> list[McpToolSpec]:
    """Stable catalog order; only tools the permission set can call."""
    return [spec for spec in MCP_TOOLS if permissions_include(permissions, spec.permission)]
