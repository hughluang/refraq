"""HTTP shapes for the current User's MCP catalog.

Each tool is a catalog `McpToolSpec`, including `execution` (`read` or `write`).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from backend.metadata.mcp_catalog import McpToolSpec


class McpCatalogResponse(BaseModel):
    public_path: str
    tools: list[McpToolSpec]


class MetadataMcpToolSurfaceOut(BaseModel):
    total: int
    read_tools: int
    write_tools: int
    query_tools: int
    active_pat_count: int


class MetadataMcpSearchOut(BaseModel):
    mode: Literal["vector", "lexical"]
    index_ready: bool
    objects_written: int
    objects_failed: int
    rebuild_owed: bool
    failure_summary: str | None


class MetadataMcpActivityOut(BaseModel):
    catalog_scoped: bool
    semantics_changes_24h: int
    semantics_changes_7d: int
    join_changes_7d: int
    mcp_join_changes_7d: int
    open_questions_objects: int


class MetadataMcpHealthResponse(BaseModel):
    endpoint_status: Literal["ready", "unreachable", "in_process"]
    tool_surface: MetadataMcpToolSurfaceOut
    search: MetadataMcpSearchOut
    activity: MetadataMcpActivityOut
