"""Entity MCP host. One seam lists tools, checks arguments, and dispatches them.

Tool functions return plain dicts. This module turns those dicts into the
tool-error envelope or the wrapped string result. It does not use FastMCP
argument coercion: JSON strings stay strings, booleans are not integers, and
unknown keys are rejected after permission is checked.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

import anyio
from mcp.server import CacheHint, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent
from mcp.types import Tool as MCPTool
from mcp.types import ToolAnnotations
from pydantic import BaseModel

from backend.admin.principal import Principal, require_current_principal
from backend.core.errors import AppError
from backend.core.pagination import ENTITY_LIST
from backend.core.telemetry import (
    current_mcp_outcome,
    record_mcp_outcome,
    record_mcp_tool_result,
    reset_mcp_outcome,
)
from backend.domains.api import read_domain_refs_batch
from backend.entity.access.membership import person_of, readable_entity_ids
from backend.entity.access.scope import ReadScope
from backend.entity.data.discovery import (
    list_readable_domains,
    resolve_domain_filter,
)
from backend.entity.errors import EntityRequestInvalid
from backend.entity.mcp.arguments import (
    DESCRIBE_ENTITY_FIELDS,
    LIST_DICTIONARY_CODES_FIELDS,
    LIST_DOMAINS_FIELDS,
    LIST_ENTITIES_FIELDS,
    DescribeEntityInput,
    FieldRule,
    ListDictionaryCodesInput,
    ListDomainsInput,
    ListEntitiesInput,
)
from backend.entity.mcp.catalog import (
    MCP_TOOLS,
    TOOLS_LIST_TTL_MS,
    McpToolSpec,
    tools_for_permissions,
)
from backend.entity.mcp.describe import describe_for, dictionary_codes, mcp_domain
from backend.entity.mcp.guidance import SERVER_INSTRUCTIONS
from backend.entity.records import BusinessEntityRecord
from backend.entity.store import get_entity_store
from backend.tags.api import KIND_ENTITY, read_assignments_batch


_EXECUTION_META_KEY = "io.refraq/execution"
_WRAPPED_STRING: dict[str, Any] = {
    "title": "WrappedString",
    "type": "object",
    "properties": {"result": {"type": "string"}},
    "required": ["result"],
}

Handler = Callable[[Principal, Mapping[str, Any]], dict[str, Any]]


@dataclass(frozen=True, slots=True)
class ToolBinding:
    """One tool: the catalog row, the advertised schema, and the dict handler."""

    spec: McpToolSpec
    schema_model: type[BaseModel]
    fields: Mapping[str, FieldRule]
    handler: Handler
    admits: bool = False
    reject_narrow: bool = False

    @property
    def input_schema(self) -> dict[str, Any]:
        return self.schema_model.model_json_schema()


_BINDINGS: dict[str, ToolBinding] = {}


def register_binding(binding: ToolBinding) -> None:
    """Register a tool once. ``MCP_TOOLS`` is the tools/list order."""
    _BINDINGS.setdefault(binding.spec.name, binding)


def _ordered_bindings() -> list[ToolBinding]:
    return [_BINDINGS[spec.name] for spec in MCP_TOOLS if spec.name in _BINDINGS]


def tool_spec(name: str) -> McpToolSpec:
    for spec in MCP_TOOLS:
        if spec.name == name:
            return spec
    raise KeyError(name)


def _envelope(exc: Exception) -> str:
    """Tool-error envelope ``{ "error": { "code", "message" } }``."""
    if isinstance(exc, AppError):
        payload: dict[str, str] = {"code": exc.code, "message": exc.message}
    else:
        payload = {"code": "MCP_ERROR", "message": str(exc)}
    record_mcp_outcome(payload["code"], payload["message"])
    return json.dumps({"error": payload})


def _matches(value: Any, kind: str) -> bool:
    if kind == "string":
        return isinstance(value, str)
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "boolean":
        return isinstance(value, bool)
    if kind == "object":
        return isinstance(value, dict)
    if kind == "string_array":
        return isinstance(value, list) and all(isinstance(item, str) for item in value)
    if kind == "scalar":
        return isinstance(value, str) or (
            isinstance(value, int) and not isinstance(value, bool)
        )
    return False


def _check_arguments(binding: ToolBinding, arguments: Any) -> dict[str, Any]:
    """Permission has already passed. Check keys and top-level JSON types."""
    if not isinstance(arguments, dict):
        raise EntityRequestInvalid("arguments must be an object")
    if (
        binding.reject_narrow
        and "narrow" in arguments
        and arguments["narrow"] is not None
    ):
        raise EntityRequestInvalid("narrow is not accepted")
    present = set(arguments)
    if binding.reject_narrow:
        present.discard("narrow")
    unknown = present - set(binding.fields)
    if unknown:
        raise EntityRequestInvalid(
            f"Unknown argument(s): {', '.join(sorted(unknown))}"
        )
    for key, rule in binding.fields.items():
        if key not in arguments:
            if rule.required:
                raise EntityRequestInvalid(rule.missing_message)
            continue
        value = arguments[key]
        if value is None:
            if rule.required:
                raise EntityRequestInvalid(rule.type_message)
            continue
        if not _matches(value, rule.kind):
            raise EntityRequestInvalid(rule.type_message)
    return {key: arguments[key] for key in binding.fields if key in arguments}


def _open(
    name: str, arguments: dict[str, Any]
) -> tuple[ToolBinding, Principal, dict[str, Any]] | str:
    binding = _BINDINGS.get(name)
    if binding is None:
        raise ToolError(f"Unknown tool: {name}")
    reset_mcp_outcome()
    try:
        principal = require_current_principal()
        principal.require(binding.spec.permission)
        checked = _check_arguments(binding, arguments)
    except AppError as exc:
        return _envelope(exc)
    return binding, principal, checked


def _finish(value: dict[str, Any] | Exception) -> str:
    if isinstance(value, Exception):
        return _envelope(value)
    return json.dumps(value)


async def _execute(name: str, arguments: dict[str, Any]) -> str:
    opened = _open(name, arguments)
    if isinstance(opened, str):
        return opened
    binding, principal, checked = opened
    try:
        if binding.admits:
            payload = await principal.admit(
                lambda: binding.handler(principal, checked)
            )
        else:
            payload = await anyio.to_thread.run_sync(
                binding.handler, principal, checked
            )
    except Exception as exc:  # noqa: BLE001 — tool failures stay in the envelope
        return _finish(exc)
    return _finish(payload)


def _call_result(text: str) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text=text)],
        structured_content={"result": text},
        is_error=False,
    )


def _with_execution(tool: MCPTool, execution: str) -> MCPTool:
    meta = dict(tool.meta or {})
    meta[_EXECUTION_META_KEY] = execution
    return tool.model_copy(update={"meta": meta})


class RefraqEntityMcp(MCPServer):
    """Entity MCP host: tools/list is cropped to the caller's permissions."""

    async def list_tools(self) -> list[MCPTool]:
        principal = require_current_principal()
        allowed = {
            spec.name
            for spec in tools_for_permissions(principal.effective_permissions)
        }
        return [
            _with_execution(
                MCPTool(
                    name=binding.spec.name,
                    description=binding.spec.description,
                    input_schema=binding.input_schema,
                    output_schema=_WRAPPED_STRING,
                    annotations=ToolAnnotations(read_only_hint=binding.spec.execution == "read"),
                ),
                binding.spec.execution,
            )
            for binding in _ordered_bindings()
            if binding.spec.name in allowed
        ]

    async def call_tool(
        self, name: str, arguments: dict[str, Any] | None = None, context: Any = None
    ) -> CallToolResult:
        from backend.entity.access.enforce import (
            bind_access_surface,
            reset_access_surface,
        )

        reset_mcp_outcome()
        started = time.perf_counter()
        surface_token = bind_access_surface("entity_mcp")
        try:
            text = await _execute(name, arguments or {})
        except ToolError as exc:
            elapsed = max(0.0, time.perf_counter() - started)
            record_mcp_tool_result(
                surface="entity_mcp",
                tool=name,
                seconds=elapsed,
                outcome="MCP_TOOL_ERROR",
                message=str(exc),
            )
            raise
        finally:
            reset_access_surface(surface_token)
        elapsed = max(0.0, time.perf_counter() - started)
        code, message = current_mcp_outcome()
        record_mcp_tool_result(
            surface="entity_mcp",
            tool=name,
            seconds=elapsed,
            outcome=code or "ok",
            message=message,
        )
        return _call_result(text)


mcp = RefraqEntityMcp(
    "refraq-entity",
    instructions=SERVER_INSTRUCTIONS,
    cache_hints={
        "tools/list": CacheHint(ttl_ms=TOOLS_LIST_TTL_MS, scope="private"),
        "prompts/list": CacheHint(ttl_ms=TOOLS_LIST_TTL_MS, scope="private"),
    },
)


def entity_items(
    entities: list[BusinessEntityRecord],
    domain_refs: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """Project readable Entities. Tags are read in one batch."""
    subject_ids = [entity.id for entity in entities]
    assignments = (
        read_assignments_batch(kind=KIND_ENTITY, subject_ids=subject_ids)
        if subject_ids
        else {}
    )
    items: list[dict[str, Any]] = []
    for entity in entities:
        assignment = assignments.get(entity.id)
        tags = assignment.tags if assignment is not None else ()
        items.append(
            {
                "table_name": entity.table_name,
                "name": entity.name,
                "description": entity.description,
                "domain": mcp_domain(domain_refs.get(entity.domain_id or "")),
                "tags": [tag.name for tag in tags],
            }
        )
    return items


def _list_domains(
    principal: Principal, _arguments: Mapping[str, Any]
) -> dict[str, Any]:
    payload = list_readable_domains({}, principal.user)
    return {
        "items": [
            {**item, "path": [crumb["name"] for crumb in item["path"]]}
            for item in payload["items"]
        ],
        "uncategorized_entity_count": payload["uncategorized_entity_count"],
    }


def _list_entities(
    principal: Principal, arguments: Mapping[str, Any]
) -> dict[str, Any]:
    user = principal.user
    domain_ids, is_uncategorized = resolve_domain_filter(
        arguments.get("domain_id"),
        include_subdomains=arguments.get("include_subdomains", True),
        uncategorized=arguments.get("uncategorized", False),
    )
    limit = ENTITY_LIST.clamp(arguments.get("limit"))
    offset = max(0, int(arguments.get("offset") or 0))
    query_text = arguments.get("query_text")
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
    page = candidates[offset : offset + limit]
    domain_refs = read_domain_refs_batch(
        [entity.domain_id for entity in page if entity.domain_id]
    )
    return {
        "items": entity_items(page, domain_refs),
        "total": len(candidates),
        "limit": limit,
        "offset": offset,
    }


def _describe_entity(
    principal: Principal, arguments: Mapping[str, Any]
) -> dict[str, Any]:
    return describe_for(principal.user, arguments["table_name"])


def _list_dictionary_codes(
    principal: Principal, arguments: Mapping[str, Any]
) -> dict[str, Any]:
    return dictionary_codes(
        principal.user,
        arguments["table_name"],
        arguments["attribute"],
        query_text=arguments.get("query_text"),
        limit=arguments.get("limit"),
        offset=arguments.get("offset"),
    )


register_binding(
    ToolBinding(
        spec=tool_spec("list_domains"),
        schema_model=ListDomainsInput,
        fields=LIST_DOMAINS_FIELDS,
        handler=_list_domains,
    )
)
register_binding(
    ToolBinding(
        spec=tool_spec("list_entities"),
        schema_model=ListEntitiesInput,
        fields=LIST_ENTITIES_FIELDS,
        handler=_list_entities,
    )
)
register_binding(
    ToolBinding(
        spec=tool_spec("describe_entity"),
        schema_model=DescribeEntityInput,
        fields=DESCRIBE_ENTITY_FIELDS,
        handler=_describe_entity,
        reject_narrow=True,
    )
)
register_binding(
    ToolBinding(
        spec=tool_spec("list_dictionary_codes"),
        schema_model=ListDictionaryCodesInput,
        fields=LIST_DICTIONARY_CODES_FIELDS,
        handler=_list_dictionary_codes,
        reject_narrow=True,
    )
)

import backend.entity.mcp.rows as _entity_row_tools  # noqa: E402,F401
import backend.entity.mcp.sql as _entity_sql  # noqa: E402,F401
import backend.entity.mcp.search as _entity_search_tools  # noqa: E402,F401
import backend.entity.mcp.large as _large_tools  # noqa: E402,F401
