"""Entity MCP tools. Failures return the tool-error envelope and do not raise."""

from __future__ import annotations

import json
import time
from typing import Any

from mcp.server import CacheHint, MCPServer
from mcp.types import Tool as MCPTool
from mcp.types import ToolAnnotations
from pydantic.json_schema import SkipJsonSchema

from backend.admin.principal import require_current_principal
from backend.core.errors import AppError
from backend.core.telemetry import (
    current_mcp_outcome,
    record_mcp_outcome,
    record_mcp_tool_result,
    reset_mcp_outcome,
)
from backend.core.pagination import ENTITY_LIST
from backend.domains.api import (
    DomainRef,
    expand_domain_ids,
    list_domains_depth_first,
    read_domain_refs_batch,
    require_domain_exists,
)
from backend.entity.access.membership import person_of, readable_entity_ids
from backend.entity.access.scope import ReadScope
from backend.entity.errors import EntityRequestInvalid
from backend.entity.mcp.describe import describe_for, dictionary_codes
from backend.entity.mcp.catalog import Execution, TOOLS_LIST_TTL_MS, tools_for_permissions
from backend.entity.mcp.guidance import SERVER_INSTRUCTIONS, TOOL_DESCRIPTIONS
from backend.entity.records import BusinessEntityRecord
from backend.entity.store import get_entity_store
from backend.tags.api import KIND_ENTITY, read_assignment


_EXECUTION_META_KEY = "io.refraq/execution"


def _with_execution(tool: MCPTool, execution: Execution) -> MCPTool:
    """Copy the catalog class onto `_meta`. Leave protocol `execution` unset."""
    meta = dict(tool.meta or {})
    meta[_EXECUTION_META_KEY] = execution
    return tool.model_copy(update={"meta": meta})


class RefraqEntityMcp(MCPServer):
    """Entity MCP host: tools/list is cropped to the current Principal's effective permissions."""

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
                surface="entity_mcp",
                tool=name,
                seconds=elapsed,
                outcome="MCP_TOOL_ERROR",
                message=str(exc),
            )
            raise
        elapsed = max(0.0, time.perf_counter() - started)
        code, msg = current_mcp_outcome()
        record_mcp_tool_result(
            surface="entity_mcp",
            tool=name,
            seconds=elapsed,
            outcome=code or "ok",
            message=msg,
        )
        return result


mcp = RefraqEntityMcp(
    "refraq-entity",
    instructions=SERVER_INSTRUCTIONS,
    cache_hints={
        "tools/list": CacheHint(ttl_ms=TOOLS_LIST_TTL_MS, scope="private"),
        "prompts/list": CacheHint(ttl_ms=TOOLS_LIST_TTL_MS, scope="private"),
    },
)


def _err(exc: Exception) -> str:
    """Tool-error envelope `{ "error": { "code", "message" } }`. Tools return it."""
    if isinstance(exc, AppError):
        payload: dict[str, str] = {"code": exc.code, "message": exc.message}
    else:
        payload = {"code": "MCP_ERROR", "message": str(exc)}
    record_mcp_outcome(payload["code"], payload["message"])
    return json.dumps({"error": payload})


def domain_payload(domain_ref: DomainRef | None) -> dict[str, Any] | None:
    if domain_ref is None:
        return None
    return {
        "id": domain_ref.id,
        "name": domain_ref.name,
        "path": [{"id": b.id, "name": b.name} for b in domain_ref.path],
    }


def resolve_domain_filter(
    domain_id: str | None,
    *,
    include_subdomains: bool | None,
    uncategorized: bool | None,
) -> tuple[frozenset[str] | None, bool]:
    is_uncategorized = bool(uncategorized)
    if domain_id is not None and not isinstance(domain_id, str):
        raise EntityRequestInvalid("domain_id must be a string")
    cleaned_domain_id = domain_id.strip() if isinstance(domain_id, str) else None
    if domain_id is not None and not cleaned_domain_id:
        raise EntityRequestInvalid("domain_id must not be empty")
    if is_uncategorized and cleaned_domain_id is not None:
        raise EntityRequestInvalid("uncategorized cannot be combined with domain_id")
    if is_uncategorized:
        return None, True
    if cleaned_domain_id is not None:
        require_domain_exists(cleaned_domain_id)
        inc_sub = True if include_subdomains is None else bool(include_subdomains)
        return expand_domain_ids(cleaned_domain_id, include_subdomains=inc_sub), False
    return None, False


def _entity_item(
    entity: BusinessEntityRecord, *, domain_ref: DomainRef | None = None
) -> dict[str, Any]:
    assignment = read_assignment(KIND_ENTITY, entity.id)
    return {
        "table_name": entity.table_name,
        "name": entity.name,
        "description": entity.description,
        "domain": domain_payload(domain_ref),
        "tags": [{"id": tag.id, "name": tag.name} for tag in assignment.tags],
    }


@mcp.tool(
    description=TOOL_DESCRIPTIONS["list_domains"],
    annotations=ToolAnnotations(read_only_hint=True),
)
def list_domains() -> str:
    """List Business Domains in depth-first sibling order with readable Entity counts."""
    try:
        principal = require_current_principal()
        principal.require("entity:data_read")
        candidates = get_entity_store().list_entity_candidates(
            q=None,
            statuses=frozenset({"serving"}),
            subject_ids=None,
            match_description=False,
        )
        direct: dict[str, int] = {}
        if candidates:
            visible = readable_entity_ids(
                [entity.id for entity in candidates],
                ReadScope(person=person_of(principal.user), narrow=None),
            )
            for entity in candidates:
                if entity.id in visible and entity.domain_id is not None:
                    direct[entity.domain_id] = direct.get(entity.domain_id, 0) + 1
        entries = list_domains_depth_first()
        subtree = {entry.id: direct.get(entry.id, 0) for entry in entries}
        for entry in reversed(entries):
            if entry.parent_id and entry.parent_id in subtree:
                subtree[entry.parent_id] += subtree[entry.id]
        return json.dumps(
            {
                "items": [
                    {
                        "id": entry.id,
                        "name": entry.name,
                        "description": entry.description,
                        "parent_id": entry.parent_id,
                        "path": [
                            {"id": b.id, "name": b.name} for b in entry.path
                        ],
                        "direct_entity_count": direct.get(entry.id, 0),
                        "entity_count": subtree[entry.id],
                    }
                    for entry in entries
                ]
            }
        )
    except Exception as exc:  # noqa: BLE001 — tool failures stay in the envelope
        return _err(exc)


@mcp.tool(
    description=TOOL_DESCRIPTIONS["list_entities"],
    annotations=ToolAnnotations(read_only_hint=True),
)
def list_entities(
    query_text: str | None = None,
    domain_id: str | None = None,
    include_subdomains: bool | None = True,
    uncategorized: bool | None = False,
    limit: int | None = None,
    offset: int | None = None,
) -> str:
    """Page serving Entities the caller can read."""
    try:
        principal = require_current_principal()
        principal.require("entity:data_read")
        user = principal.user
        domain_ids, is_uncategorized = resolve_domain_filter(
            domain_id,
            include_subdomains=include_subdomains,
            uncategorized=uncategorized,
        )
        lim = ENTITY_LIST.clamp(limit)
        off = max(0, int(offset or 0))
        candidates = get_entity_store().list_entity_candidates(
            q=query_text,
            statuses=frozenset({"serving"}),
            subject_ids=None,
            domain_ids=domain_ids,
            uncategorized=is_uncategorized,
            match_description=True,
        )
        if candidates:
            visible = readable_entity_ids(
                [entity.id for entity in candidates],
                ReadScope(person=person_of(user), narrow=None),
            )
            candidates = [entity for entity in candidates if entity.id in visible]
        candidates.sort(key=lambda entity: entity.table_name)
        page = candidates[off : off + lim]
        domain_refs = read_domain_refs_batch(
            [entity.domain_id for entity in page if entity.domain_id]
        )
        return json.dumps(
            {
                "items": [
                    _entity_item(
                        entity, domain_ref=domain_refs.get(entity.domain_id or "")
                    )
                    for entity in page
                ],
                "total": len(candidates),
                "limit": lim,
                "offset": off,
            }
        )
    except Exception as exc:  # noqa: BLE001 — tool failures stay in the envelope
        return _err(exc)


def _reject_narrow(narrow: Any) -> None:
    if narrow is not None:
        raise EntityRequestInvalid("narrow is not accepted")


@mcp.tool(
    description=TOOL_DESCRIPTIONS["describe_entity"],
    annotations=ToolAnnotations(read_only_hint=True),
)
def describe_entity(
    table_name: str,
    narrow: SkipJsonSchema[Any] = None,
) -> str:
    """Describe one Entity as the caller can read it."""
    try:
        principal = require_current_principal()
        principal.require("entity:data_read")
        _reject_narrow(narrow)
        return json.dumps(describe_for(principal.user, table_name))
    except Exception as exc:  # noqa: BLE001 — tool failures stay in the envelope
        return _err(exc)


@mcp.tool(
    description=TOOL_DESCRIPTIONS["list_dictionary_codes"],
    annotations=ToolAnnotations(read_only_hint=True),
)
def list_dictionary_codes(
    table_name: str,
    attribute: str,
    query_text: str | None = None,
    limit: int | None = None,
    offset: int | None = None,
    narrow: SkipJsonSchema[Any] = None,
) -> str:
    """Page codes of one dictionary attribute in the caller's read shape."""
    try:
        principal = require_current_principal()
        principal.require("entity:data_read")
        _reject_narrow(narrow)
        return json.dumps(
            dictionary_codes(
                principal.user,
                table_name,
                attribute,
                query_text=query_text,
                limit=limit,
                offset=offset,
            )
        )
    except Exception as exc:  # noqa: BLE001 — tool failures stay in the envelope
        return _err(exc)


import backend.entity.mcp.rows as _entity_row_tools  # noqa: E402,F401
import backend.entity.mcp.sql_tools as _entity_sql_tools  # noqa: E402,F401
import backend.entity.mcp.search as _entity_search_tools  # noqa: E402,F401
