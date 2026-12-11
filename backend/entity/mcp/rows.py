"""get_row and query_rows. Importing this module registers the tools."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from backend.admin.principal import Principal
from backend.entity.data import service as data_service
from backend.entity.mcp.arguments import (
    GET_ROW_FIELDS,
    QUERY_ROWS_FIELDS,
    GetRowInput,
    QueryRowsInput,
)
from backend.entity.mcp.server import (
    ToolBinding,
    register_binding,
    tool_spec,
)


def _get_row(principal: Principal, arguments: Mapping[str, Any]) -> dict[str, Any]:
    body: dict[str, Any] = {}
    if arguments.get("row_id") is not None:
        body["row_id"] = arguments["row_id"]
    if arguments.get("business_key") is not None:
        body["business_key"] = arguments["business_key"]
    return {"row": data_service.get_row(arguments["table_name"], body, principal.user)}


def _query_rows(principal: Principal, arguments: Mapping[str, Any]) -> dict[str, Any]:
    body: dict[str, Any] = {}
    for key in (
        "filters",
        "fields",
        "sort",
        "limit",
        "offset",
        "include_total",
        "total_mode",
    ):
        if arguments.get(key) is not None:
            body[key] = arguments[key]
    if "after_row_id" in arguments:
        body["after_row_id"] = arguments["after_row_id"]
    return data_service.query_rows(arguments["table_name"], body, principal.user)


register_binding(
    ToolBinding(
        spec=tool_spec("get_row"),
        schema_model=GetRowInput,
        fields=GET_ROW_FIELDS,
        handler=_get_row,
        admits=True,
        reject_narrow=True,
    )
)
register_binding(
    ToolBinding(
        spec=tool_spec("query_rows"),
        schema_model=QueryRowsInput,
        fields=QUERY_ROWS_FIELDS,
        handler=_query_rows,
        admits=True,
        reject_narrow=True,
    )
)
