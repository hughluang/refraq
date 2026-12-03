"""Metadata MCP tools — locator-first; same domain services and permissions as HTTP."""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict
from datetime import datetime
from typing import Any

from mcp.server import CacheHint, MCPServer
from mcp.types import Tool as MCPTool
from mcp.types import ToolAnnotations

from backend.admin.errors import AuthForbidden
from backend.admin.principal import (
    Principal,
    ResourceSurface,
    mcp_authorization,
    require_current_principal,
)
from backend.metadata.mcp_catalog import Execution, TOOLS_LIST_TTL_MS, tools_for_permissions
from backend.metadata.mcp_guidance import (
    ANALYZE_OBJECT_BODY,
    ENRICH_SEMANTICS_BODY,
    EXPLORE_JOIN_PATH_BODY,
    LOOKUP_BUSINESS_BODY,
    SERVER_INSTRUCTIONS,
    TOOL_DESCRIPTIONS,
)
from backend.core.admission import await_admitted
from backend.core.errors import AppError
from backend.core.telemetry import (
    current_mcp_outcome,
    record_mcp_outcome,
    record_mcp_tool_result,
    reset_mcp_outcome,
)
from backend.core.pagination import (
    CATALOG_OBJECT_LIST,
    CATALOG_SEARCH,
    JOIN_LIST,
    SEMANTICS_CHANGE_LIST,
    SOURCE_SEARCH,
)
from backend.core.time import format_instant
from backend.worker.parameters import assemble_system_parameters
from backend.metadata.catalog import join_writes as catalog_joins
from backend.metadata.catalog import refs as catalog_refs
from backend.metadata.catalog import semantics as catalog_semantics
from backend.metadata.catalog import service as catalog_reads
from backend.metadata.catalog import views as catalog_views
from backend.metadata.errors import (
    CatalogColumnNotFound,
    CatalogJoinNotFound,
    CatalogObjectNotFound,
)
from backend.metadata.source_access import allows, source_ids_for
from backend.metadata.sources.store import ALL_SOURCES, get_source_store
from backend.metadata.catalog.present import (
    ObjectPresentProfile,
    present_column,
    present_object,
)
from backend.metadata.catalog.embedding import embedding_configured
from backend.metadata.catalog.join_origin import MCP_JOIN_ORIGIN
from backend.metadata.query import service as query_service
from backend.metadata.sources import service as source_service


_EXECUTION_META_KEY = "io.refraq/execution"


def _with_execution(tool: MCPTool, execution: Execution) -> MCPTool:
    """Copy the catalog class onto `_meta`. Leave protocol `execution` unset."""
    meta = dict(tool.meta or {})
    meta[_EXECUTION_META_KEY] = execution
    return tool.model_copy(update={"meta": meta})


class RefraqMetadataMcp(MCPServer):
    """Metadata MCP host: tools/list is cropped to the current Principal's effective permissions."""

    async def list_tools(self) -> list[MCPTool]:
        tools = {tool.name: tool for tool in await super().list_tools()}
        principal = require_current_principal()
        return [
            _with_execution(tools[spec.name], spec.execution)
            for spec in tools_for_permissions(principal.effective_permissions)
        ]

    async def call_tool(
        self, name: str, arguments: dict[str, Any], context: Any = None
    ) -> Any:
        reset_mcp_outcome()
        started = time.perf_counter()
        try:
            result = await super().call_tool(name, arguments, context)
        except Exception as exc:
            elapsed = max(0.0, time.perf_counter() - started)
            record_mcp_tool_result(
                surface="metadata_mcp",
                tool=name,
                seconds=elapsed,
                outcome="MCP_TOOL_ERROR",
                message=str(exc),
            )
            raise
        elapsed = max(0.0, time.perf_counter() - started)
        code, msg = current_mcp_outcome()
        record_mcp_tool_result(
            surface="metadata_mcp",
            tool=name,
            seconds=elapsed,
            outcome=code or "ok",
            message=msg,
        )
        return result


mcp = RefraqMetadataMcp(
    "refraq-metadata",
    instructions=SERVER_INSTRUCTIONS,
    cache_hints={
        "tools/list": CacheHint(ttl_ms=TOOLS_LIST_TTL_MS, scope="private"),
        "prompts/list": CacheHint(ttl_ms=TOOLS_LIST_TTL_MS, scope="private"),
    },
)


def _mcp_strip_empty(data: dict[str, Any]) -> dict[str, Any]:
    """Drop null / blank / empty collections so MCP stays additive (no clear)."""
    out: dict[str, Any] = {}
    for key, value in data.items():
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        if isinstance(value, (list, dict)) and len(value) == 0:
            continue
        out[key] = value
    return out

def _require_source(user_id: str, source_ref: str, permission: str):
    """Resolve a locator, then the same Source gate HTTP uses."""
    located = catalog_refs.resolve_source_ref(source_ref)
    return source_service.require_source_permission(user_id, located.id, permission)


def _require_object(principal: Principal, object_ref: str, permission: str):
    record = catalog_refs.resolve_object_ref(object_ref)
    if not allows(principal, record.source_id, permission):
        raise CatalogObjectNotFound()
    return record


def _column_source_id(column_id: str) -> str:
    column = catalog_refs.require_column(column_id)
    return catalog_refs.resolve_object_ref(column.object_id).source_id


def _require_columns(principal: Principal, column_ids: list[str], permission: str) -> None:
    if not column_ids:
        return
    source_ids = [_column_source_id(column_id) for column_id in column_ids]
    if not allows(principal, source_ids[0], permission, *source_ids[1:]):
        raise CatalogColumnNotFound()


def _require_join_write(principal: Principal, join_id: str) -> None:
    record = catalog_refs.require_join(join_id)
    source_ids = [
        _column_source_id(record.from_column_id),
        _column_source_id(record.to_column_id),
    ]
    if not allows(principal, source_ids[0], "metadata:write", *source_ids[1:]):
        raise CatalogJoinNotFound()


def _err(exc: Exception) -> str:
    if isinstance(exc, AppError):
        payload: dict[str, str] = {"code": exc.code, "message": exc.message}
    else:
        payload = {"code": "MCP_ERROR", "message": str(exc)}
    record_mcp_outcome(payload["code"], payload["message"])
    return json.dumps({"error": payload})

def _json_default(obj: object) -> Any:
    if isinstance(obj, datetime):
        return format_instant(obj)
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")

def _dumps(payload: dict[str, Any]) -> str:
    return json.dumps(payload, default=_json_default)

def _clamp(value: int | None, *, default: int, maximum: int) -> int:
    if value is None:
        return default
    return max(1, min(maximum, int(value)))


def _object_payload(
    view: catalog_views.ObjectView, *, include_columns: bool
) -> dict[str, Any]:
    profile = (
        ObjectPresentProfile.MCP_DETAIL
        if include_columns
        else ObjectPresentProfile.MCP_SUMMARY
    )
    return present_object(view, profile=profile)

def _join_payload_from_record(record: Any) -> dict[str, Any]:
    return asdict(catalog_views.join_view(record))


@mcp.prompt()
def lookup_business() -> str:
    return LOOKUP_BUSINESS_BODY


@mcp.prompt()
def analyze_object(object_locator_key: str = "") -> str:
    header = (
        f"Analyze object: {object_locator_key}\n\n"
        if object_locator_key
        else "Analyze object: determine from the user.\n\n"
    )
    return header + ANALYZE_OBJECT_BODY


@mcp.prompt()
def explore_join_path() -> str:
    return EXPLORE_JOIN_PATH_BODY


@mcp.prompt()
def enrich_semantics(object_locator_key: str) -> str:
    header = f"Enrich object: {object_locator_key}\n\n"
    gaps = ""
    try:
        principal = require_current_principal()
        principal.require("metadata:read")
        user = principal.user
        _require_object(principal, object_locator_key, "metadata:read")
        view = catalog_reads.get_object(object_locator_key)
        missing: list[str] = []
        if not view.business_name:
            missing.append("business_name")
        if not view.business_description:
            missing.append("business_description")
        if not view.business_semantics_ready:
            missing.append("business_semantics_ready=false")
        if view.open_questions:
            missing.append(f"open_questions={view.open_questions}")
        col_gaps = [
            c.name
            for c in view.columns
            if not c.business_name or not c.business_description
        ]
        gaps = (
            "Current gaps: "
            + (", ".join(missing) if missing else "object name/description present")
            + ". Columns missing name or description: "
            + (", ".join(col_gaps[:20]) if col_gaps else "none")
            + ".\n\n"
        )
    except (CatalogObjectNotFound, AuthForbidden):
        gaps = ""
    except Exception as exc:  # noqa: BLE001
        gaps = f"Could not preload object ({exc}).\n\n"
    return header + gaps + ENRICH_SEMANTICS_BODY

@mcp.tool(description=TOOL_DESCRIPTIONS["search_sources"])
def search_sources(
    query_text: str | None = None,
    limit: int | None = None,
    offset: int | None = None,
) -> str:
    """Search/list Sources (sources:read)."""
    try:
        principal = require_current_principal()
        principal.require("sources:read")
        user = principal.user
        lim = SOURCE_SEARCH.clamp(limit)
        off = max(0, int(offset or 0))
        granted = source_ids_for(principal, "sources:read")
        visible_ids = ALL_SOURCES if granted.all_sources else granted.source_ids
        records, total = get_source_store().list_sources(
            query_text=query_text,
            limit=lim,
            offset=off,
            visible_ids=visible_ids,
        )
        items = [source_service.public_view(record) for record in records]
        return _dumps(
            {
                "items": items,
                "total": total,
                "limit": lim,
                "offset": off,
            }
        )
    except Exception as exc:  # noqa: BLE001
        return _err(exc)

@mcp.tool(description=TOOL_DESCRIPTIONS["get_source"])
def get_source(source_locator_key: str) -> str:
    """Get Source detail by locator (sources:read)."""
    try:
        principal = require_current_principal()
        principal.require("sources:read")
        user = principal.user
        s = _require_source(user.id, source_locator_key, "sources:read")
        return _dumps(source_service.public_view(s))
    except Exception as exc:  # noqa: BLE001
        return _err(exc)

@mcp.tool(description=TOOL_DESCRIPTIONS["list_objects"])
def list_objects(
    source_locator_key: str,
    q: str | None = None,
    object_type: str | None = None,
    business_semantics_ready: bool | None = None,
    limit: int | None = None,
    offset: int | None = None,
) -> str:
    """List Catalog Objects under a Source locator (metadata:read)."""
    try:
        principal = require_current_principal()
        principal.require("metadata:read")
        user = principal.user
        source = _require_source(user.id, source_locator_key, "metadata:read")
        lim = CATALOG_OBJECT_LIST.clamp(limit)
        off = max(0, int(offset or 0))
        items, total = catalog_reads.list_objects_for_source(
            source.id,
            q=q,
            object_type=object_type,
            business_semantics_ready=business_semantics_ready,
            limit=lim,
            offset=off,
        )
        return _dumps(
            {
                "items": [_object_payload(o, include_columns=False) for o in items],
                "total": total,
                "limit": lim,
                "offset": off,
            }
        )
    except Exception as exc:  # noqa: BLE001
        return _err(exc)

@mcp.tool(description=TOOL_DESCRIPTIONS["get_object"])
def get_object(object_locator_key: str) -> str:
    """Get Catalog Object with columns, DDL, and object semantics by locator (metadata:read)."""
    try:
        principal = require_current_principal()
        principal.require("metadata:read")
        user = principal.user
        _require_object(principal, object_locator_key, "metadata:read")
        view = catalog_reads.get_object(object_locator_key)
        return _dumps(_object_payload(view, include_columns=True))
    except Exception as exc:  # noqa: BLE001
        return _err(exc)

@mcp.tool(description=TOOL_DESCRIPTIONS["get_object_semantics"])
def get_object_semantics(object_locator_key: str) -> str:
    try:
        principal = require_current_principal()
        principal.require("metadata:read")
        user = principal.user
        _require_object(principal, object_locator_key, "metadata:read")
        view = catalog_reads.get_object(object_locator_key)
        return _dumps(
            present_object(view, profile=ObjectPresentProfile.MCP_SUMMARY)
        )
    except Exception as exc:  # noqa: BLE001
        return _err(exc)

@mcp.tool(description=TOOL_DESCRIPTIONS["get_object_columns"])
def get_object_columns(object_locator_key: str) -> str:
    try:
        principal = require_current_principal()
        principal.require("metadata:read")
        user = principal.user
        _require_object(principal, object_locator_key, "metadata:read")
        view = catalog_reads.get_object(object_locator_key)
        return _dumps(
            present_object(view, profile=ObjectPresentProfile.MCP_COLUMNS)
        )
    except Exception as exc:  # noqa: BLE001
        return _err(exc)

@mcp.tool(description=TOOL_DESCRIPTIONS["get_object_ddl"])
def get_object_ddl(object_locator_key: str) -> str:
    try:
        principal = require_current_principal()
        principal.require("metadata:read")
        user = principal.user
        _require_object(principal, object_locator_key, "metadata:read")
        view = catalog_reads.get_object(object_locator_key)
        return _dumps(present_object(view, profile=ObjectPresentProfile.MCP_DDL))
    except Exception as exc:  # noqa: BLE001
        return _err(exc)

@mcp.tool(description=TOOL_DESCRIPTIONS["set_object_semantics"])
def set_object_semantics(
    object_locator_key: str,
    business_name: str | None = None,
    business_description: str | None = None,
    object_category: str | None = None,
    grain_description: str | None = None,
    business_primary_key: list[str] | None = None,
    evidence_summary: list[str] | None = None,
    open_questions: list[str] | None = None,
) -> str:
    """Incremental object semantics write (metadata:write, semantic_source=mcp)."""
    try:
        principal = require_current_principal()
        principal.require("metadata:write")
        user, token_id = principal.user, principal.actor_token_id
        o = _require_object(principal, object_locator_key, "metadata:write")
        data = _mcp_strip_empty(
            {
                "business_name": business_name,
                "business_description": business_description,
                "object_category": object_category,
                "grain_description": grain_description,
                "business_primary_key": business_primary_key,
                "evidence_summary": evidence_summary,
                "open_questions": open_questions,
            }
        )
        record = catalog_semantics.patch_object_semantics(
            object_id=o.id,
            data=data,
            actor_user_id=user.id,
            actor_token_id=token_id,
            semantic_source="mcp",
        )
        return _dumps(
            {
                "object": _object_payload(
                    catalog_views.object_view(record, include_columns=False),
                    include_columns=False,
                )
            }
        )
    except Exception as exc:  # noqa: BLE001
        return _err(exc)

@mcp.tool(description=TOOL_DESCRIPTIONS["set_column_semantics"])
def set_column_semantics(
    object_locator_key: str,
    columns: list[dict[str, Any]],
) -> str:
    """Batch column semantics under one object locator (metadata:write)."""
    try:
        principal = require_current_principal()
        principal.require("metadata:write")
        user, token_id = principal.user, principal.actor_token_id
        o = _require_object(principal, object_locator_key, "metadata:write")
        stripped_columns: list[dict[str, Any]] = []
        for item in columns:
            name = item.get("column_name")
            rest = {k: v for k, v in item.items() if k != "column_name"}
            cleaned = _mcp_strip_empty(rest)
            cleaned["column_name"] = name
            stripped_columns.append(cleaned)
        result = catalog_semantics.set_column_semantics_batch(
            object_id=o.id,
            columns=stripped_columns,
            actor_user_id=user.id,
            actor_token_id=token_id,
            semantic_source="mcp",
        )
        return _dumps(result)
    except Exception as exc:  # noqa: BLE001
        return _err(exc)

@mcp.tool(description=TOOL_DESCRIPTIONS["list_semantics_changes"])
def list_semantics_changes(
    object_locator_key: str,
    limit: int | None = None,
    offset: int | None = None,
) -> str:
    try:
        principal = require_current_principal()
        principal.require("metadata:read")
        user = principal.user
        _require_object(principal, object_locator_key, "metadata:read")
        lim = SEMANTICS_CHANGE_LIST.clamp(limit)
        off = max(0, int(offset or 0))
        items, total = catalog_reads.list_semantics_changes(
            object_locator_key, limit=lim, offset=off
        )
        return _dumps(
            {
                "items": [
                    {
                        "id": c.id,
                        "object_id": c.object_id,
                        "column_id": c.column_id,
                        "field_name": c.field_name,
                        "old_value": c.old_value,
                        "new_value": c.new_value,
                        "semantic_source": c.semantic_source,
                        "actor_user_id": c.actor_user_id,
                        "created_at": c.created_at,
                    }
                    for c in items
                ],
                "total": total,
                "limit": lim,
                "offset": off,
            }
        )
    except Exception as exc:  # noqa: BLE001
        return _err(exc)

@mcp.tool(description=TOOL_DESCRIPTIONS["search_objects"])
async def search_objects(
    query_text: str | None = None,
    source_locator_key: str | None = None,
    object_type: str | None = None,
    limit: int | None = None,
    offset: int | None = None,
) -> str:
    """Cross-Source object search (metadata:read)."""
    try:
        principal = require_current_principal()
        principal.require("metadata:read")
        user = principal.user
        source_id = None
        if source_locator_key:
            source_id = _require_source(
                user.id, source_locator_key, "metadata:read"
            ).id
        lim = CATALOG_SEARCH.clamp(limit)
        off = max(0, int(offset or 0))

        def _run() -> object:
            return catalog_reads.search_objects(
                query_text or "",
                visible_source_ids=catalog_reads.search_visible_source_ids(user.id),
                source_id=source_id,
                object_type=object_type,
                limit=lim,
                offset=off,
            )

        found = (
            await principal.admit(_run) if embedding_configured() else _run()
        )
        return _dumps(
            {
                "items": [
                    _object_payload(o, include_columns=False) for o in found.items
                ],
                "limit": lim,
                "offset": off,
                "rank_mode": found.rank_mode,
                "truncated": found.truncated,
            }
        )
    except Exception as exc:  # noqa: BLE001
        return _err(exc)

@mcp.tool(description=TOOL_DESCRIPTIONS["search_columns"])
async def search_columns(
    query_text: str,
    source_locator_key: str | None = None,
    object_type: str | None = None,
    limit: int | None = None,
    offset: int | None = None,
) -> str:
    """Cross-Source column search (metadata:read)."""
    try:
        principal = require_current_principal()
        principal.require("metadata:read")
        user = principal.user
        source_id = None
        if source_locator_key:
            source_id = _require_source(
                user.id, source_locator_key, "metadata:read"
            ).id
        lim = CATALOG_SEARCH.clamp(limit)
        off = max(0, int(offset or 0))

        def _run() -> object:
            return catalog_reads.search_columns(
                query_text or "",
                visible_source_ids=catalog_reads.search_visible_source_ids(user.id),
                source_id=source_id,
                object_type=object_type,
                limit=lim,
                offset=off,
            )

        found = (
            await principal.admit(_run) if embedding_configured() else _run()
        )
        return _dumps(
            {
                "items": [
                    present_column(c, include_normalized_type=False)
                    for c in found.items
                ],
                "limit": lim,
                "offset": off,
                "rank_mode": found.rank_mode,
                "truncated": found.truncated,
            }
        )
    except Exception as exc:  # noqa: BLE001
        return _err(exc)

@mcp.tool(description=TOOL_DESCRIPTIONS["list_joins"])
def list_joins(
    object_locator_key: str,
    limit: int | None = None,
    offset: int | None = None,
) -> str:
    """List joins for an object locator (metadata:read)."""
    try:
        principal = require_current_principal()
        principal.require("metadata:read")
        user = principal.user
        o = _require_object(principal, object_locator_key, "metadata:read")
        lim = JOIN_LIST.clamp(limit)
        off = max(0, int(offset or 0))
        items, total = catalog_joins.list_joins(o.id, limit=lim, offset=off)
        return _dumps(
            {
                "items": [asdict(j) for j in items],
                "total": total,
                "limit": lim,
                "offset": off,
            }
        )
    except Exception as exc:  # noqa: BLE001
        return _err(exc)

@mcp.tool(description=TOOL_DESCRIPTIONS["upsert_join"])
def upsert_join(
    from_column_locator_key: str,
    to_column_locator_key: str,
    evidence: str,
    join_kind: str | None = "INNER",
    join_expression: str | None = None,
) -> str:
    """Create a join edge (metadata:write, Join Change attester mcp). Duplicate pairs are refused."""
    try:
        principal = require_current_principal()
        principal.require("metadata:write")
        user, token_id = principal.user, principal.actor_token_id
        from_col = catalog_refs.resolve_column_ref(from_column_locator_key)
        to_col = catalog_refs.resolve_column_ref(to_column_locator_key)
        _require_columns(principal, [from_col.id, to_col.id], "metadata:write")
        record = catalog_joins.create_join(
            from_column_id=from_col.id,
            to_column_id=to_col.id,
            evidence=evidence,
            actor_user_id=user.id,
            actor_token_id=token_id,
            join_kind=join_kind or "INNER",
            join_expression=join_expression,
            attester=MCP_JOIN_ORIGIN,
        )
        return _dumps({"join": _join_payload_from_record(record)})
    except Exception as exc:  # noqa: BLE001
        return _err(exc)

@mcp.tool(description=TOOL_DESCRIPTIONS["patch_join"])
def patch_join(
    join_id: str,
    evidence: str,
    join_kind: str | None = "INNER",
    join_expression: str | None = None,
) -> str:
    """Amend a join edge (metadata:write). Does not change first attester."""
    try:
        principal = require_current_principal()
        principal.require("metadata:write")
        user, token_id = principal.user, principal.actor_token_id
        _require_join_write(principal, join_id)
        record = catalog_joins.amend_join(
            join_id=join_id,
            evidence=evidence,
            actor_user_id=user.id,
            actor_token_id=token_id,
            join_kind=join_kind or "INNER",
            join_expression=join_expression,
        )
        return _dumps({"join": _join_payload_from_record(record)})
    except Exception as exc:  # noqa: BLE001
        return _err(exc)

@mcp.tool(description=TOOL_DESCRIPTIONS["reject_join"])
def reject_join(join_id: str) -> str:
    """Reject a join pair (metadata:write). Blocks every writer until restore."""
    try:
        principal = require_current_principal()
        principal.require("metadata:write")
        user, token_id = principal.user, principal.actor_token_id
        _require_join_write(principal, join_id)
        record = catalog_joins.reject_join(
            join_id=join_id,
            actor_user_id=user.id,
            actor_token_id=token_id,
        )
        return _dumps({"join": _join_payload_from_record(record)})
    except Exception as exc:  # noqa: BLE001
        return _err(exc)

@mcp.tool(description=TOOL_DESCRIPTIONS["restore_join"])
def restore_join(join_id: str) -> str:
    """Lift Join Rejection (metadata:write)."""
    try:
        principal = require_current_principal()
        principal.require("metadata:write")
        user, token_id = principal.user, principal.actor_token_id
        _require_join_write(principal, join_id)
        record = catalog_joins.restore_join(
            join_id=join_id,
            actor_user_id=user.id,
            actor_token_id=token_id,
        )
        return _dumps({"join": _join_payload_from_record(record)})
    except Exception as exc:  # noqa: BLE001
        return _err(exc)

@mcp.tool(description=TOOL_DESCRIPTIONS["upsert_joins"])
def upsert_joins(
    joins: list[dict[str, Any]],
) -> str:
    """Batch upsert joins (metadata:write, Join Change attester mcp).

    Asserted known pairs are skipped. Rejected pairs are reported (rejected_count /
    items with is_rejected) and not restored. To re-assert, call restore_join; to
    change evidence after restore, call patch_join.
    """
    try:
        principal = require_current_principal()
        principal.require("metadata:write")
        user, token_id = principal.user, principal.actor_token_id
        normalized: list[dict[str, Any]] = []
        skipped_joins: list[dict[str, Any]] = []
        for item in joins:
            from_ref = item.get("from_column_locator_key") or item.get("from_column_id")
            to_ref = item.get("to_column_locator_key") or item.get("to_column_id")
            if not from_ref or not to_ref:
                skipped_joins.append(
                    {
                        "reason": "missing_endpoint",
                        "from_column_locator_key": item.get("from_column_locator_key"),
                        "to_column_locator_key": item.get("to_column_locator_key"),
                        "from_column_id": item.get("from_column_id"),
                        "to_column_id": item.get("to_column_id"),
                    }
                )
                continue
            from_col = catalog_refs.resolve_column_ref(str(from_ref))
            to_col = catalog_refs.resolve_column_ref(str(to_ref))
            normalized.append(
                {
                    "from_column_id": from_col.id,
                    "to_column_id": to_col.id,
                    "evidence": item.get("evidence") or "",
                    "join_kind": item.get("join_kind") or "INNER",
                    "join_expression": item.get("join_expression"),
                }
            )
        if joins and not normalized:
            return _dumps(
                {
                    "error": {
                        "code": "JOIN_BATCH_EMPTY",
                        "message": "No valid join endpoints in batch",
                    },
                    "created_count": 0,
                    "already_known_count": 0,
                    "rejected_count": 0,
                    "skipped_count": len(skipped_joins),
                    "skipped_joins": skipped_joins,
                    "items": [],
                }
            )
        _require_columns(
            principal,
            [
                column_id
                for item in normalized
                for column_id in (item["from_column_id"], item["to_column_id"])
            ],
            "metadata:write",
        )
        items, created, known, rejected = catalog_joins.upsert_joins_batch(
            joins=normalized,
            actor_user_id=user.id,
            actor_token_id=token_id,
            attester=MCP_JOIN_ORIGIN,
        )
        return _dumps(
            {
                "created_count": created,
                "already_known_count": known,
                "rejected_count": rejected,
                "skipped_count": len(skipped_joins),
                "skipped_joins": skipped_joins,
                "items": [_join_payload_from_record(j) for j in items],
            }
        )
    except Exception as exc:  # noqa: BLE001
        return _err(exc)

@mcp.tool(description=TOOL_DESCRIPTIONS["delete_join"])
def delete_join(join_id: str) -> str:
    """Remove a human-created, non-rejected edge by id (metadata:write). Delete does not stop automatic re-detection; use reject_join to keep a pair out."""
    try:
        principal = require_current_principal()
        principal.require("metadata:write")
        user, token_id = principal.user, principal.actor_token_id
        _require_join_write(principal, join_id)
        catalog_joins.delete_join(
            join_id=join_id,
            actor_user_id=user.id,
            actor_token_id=token_id,
        )
        return _dumps({"ok": True, "id": join_id})
    except Exception as exc:  # noqa: BLE001
        return _err(exc)

@mcp.tool(description=TOOL_DESCRIPTIONS["find_join_path"])
async def find_join_path(
    start_locator_key: str,
    target_locator_key: str | None = None,
    query_text: str | None = None,
    max_hops: int | None = None,
    top_targets: int | None = None,
) -> str:
    """Join path lookup from start locator (metadata:read)."""
    try:
        principal = require_current_principal()
        principal.require("metadata:read")
        user = principal.user
        catalog_reads.require_join_path_visible(
            user.id, start_locator_key, target_locator_key
        )

        def _run() -> object:
            return catalog_reads.lookup_join_paths(
                start_locator_key,
                target_locator_key,
                query_text=query_text,
                max_hops=_clamp(max_hops, default=1, maximum=5),
                top_targets=_clamp(top_targets, default=3, maximum=20),
            )

        admit = bool((query_text or "").strip()) and not target_locator_key and embedding_configured()
        result = await principal.admit(_run) if admit else _run()
        return _dumps(
            {
                "paths_found": result.paths_found,
                "paths": [
                    {
                        "target_object_id": path.target_object_id,
                        "target_column_id": path.target_column_id,
                        "hops": [asdict(hop) for hop in path.hops],
                        "path_summary": path.path_summary,
                    }
                    for path in result.paths
                ],
                "direct_joins": [asdict(j) for j in result.direct_joins],
                "reason": result.reason,
                "rank_mode": result.rank_mode,
            }
        )
    except Exception as exc:  # noqa: BLE001
        return _err(exc)

@mcp.tool(
    description=TOOL_DESCRIPTIONS["run_sql"],
    annotations=ToolAnnotations(read_only_hint=True),
)
async def run_sql(
    source_locator_key: str,
    sql: str,
    max_rows: int | None = None,
) -> str:
    """Run a single read-only SELECT against a Source (query:run)."""
    try:
        principal = require_current_principal()
        principal.require("query:run")
        user, token_id = principal.user, principal.actor_token_id
        source = _require_source(user.id, source_locator_key, "query:run")

        def _run() -> query_service.QueryOutcome:
            return query_service.run_controlled_query(
                source_id=source.id,
                sql=sql,
                max_rows=max_rows,
                actor_user_id=user.id,
                actor_token_id=token_id,
            )

        outcome = await principal.admit(_run)
        return _dumps(
            {
                "columns": outcome.columns,
                "declarations": outcome.declarations,
                "rows": outcome.rows,
                "truncated": outcome.truncated,
                "duration_ms": outcome.duration_ms,
            }
        )
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


def main() -> None:
    """stdio entry for local/tests. Product port is HTTP (`mcp_http`)."""
    assemble_system_parameters()
    secret = os.environ.get("REFRAQ_MCP_PAT", "").strip()
    if not secret:
        mcp.run()
        return
    with mcp_authorization(f"Bearer {secret}", surface=ResourceSurface.METADATA_MCP):
        mcp.run()

if __name__ == "__main__":
    main()
