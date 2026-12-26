"""Single Entity MCP tool catalog: name, required Permission, description, execution class."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from backend.admin.permissions import permissions_include
from backend.entity.mcp.guidance import TOOL_DESCRIPTIONS

MCP_PUBLIC_PATH = "/mcp/entity"
TOOLS_LIST_TTL_MS = 30_000

Execution = Literal["read", "write"]


@dataclass(frozen=True, slots=True)
class McpToolSpec:
    name: str
    permission: str
    description: str
    execution: Execution


MCP_TOOLS: tuple[McpToolSpec, ...] = (
    McpToolSpec(
        "list_domains",
        "entity:data_read",
        TOOL_DESCRIPTIONS["list_domains"],
        "read",
    ),
    McpToolSpec(
        "list_entities",
        "entity:data_read",
        TOOL_DESCRIPTIONS["list_entities"],
        "read",
    ),
    McpToolSpec(
        "describe_entity",
        "entity:data_read",
        TOOL_DESCRIPTIONS["describe_entity"],
        "read",
    ),
    McpToolSpec(
        "list_dictionary_codes",
        "entity:data_read",
        TOOL_DESCRIPTIONS["list_dictionary_codes"],
        "read",
    ),
    McpToolSpec(
        "get_row",
        "entity:data_read",
        TOOL_DESCRIPTIONS["get_row"],
        "read",
    ),
    McpToolSpec(
        "query_rows",
        "entity:data_read",
        TOOL_DESCRIPTIONS["query_rows"],
        "read",
    ),
    McpToolSpec(
        "validate_sql",
        "entity:data_read",
        TOOL_DESCRIPTIONS["validate_sql"],
        "read",
    ),
    McpToolSpec(
        "run_sql",
        "entity:data_read",
        TOOL_DESCRIPTIONS["run_sql"],
        "read",
    ),
    McpToolSpec(
        "search_entities",
        "entity:data_read",
        TOOL_DESCRIPTIONS["search_entities"],
        "read",
    ),
    McpToolSpec("submit_large_query", "entity:data_read", TOOL_DESCRIPTIONS["submit_large_query"], "write"),
    McpToolSpec("get_large_query", "entity:data_read", TOOL_DESCRIPTIONS["get_large_query"], "read"),
    McpToolSpec("get_query_download_url", "entity:data_read", TOOL_DESCRIPTIONS["get_query_download_url"], "write"),
    McpToolSpec("cancel_large_query", "entity:data_read", TOOL_DESCRIPTIONS["cancel_large_query"], "write"),
)


def tools_for_permissions(permissions: list[str]) -> list[McpToolSpec]:
    """Stable catalog order; only tools the permission set can call."""
    return [
        spec for spec in MCP_TOOLS if permissions_include(permissions, spec.permission)
    ]
