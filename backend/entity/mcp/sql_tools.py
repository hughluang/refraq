"""validate_sql and run_sql. Importing this module registers the tools."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from backend.admin.principal import Principal
from backend.core.request_id import get_request_id
from backend.entity.mcp.arguments import (
    RUN_SQL_FIELDS,
    VALIDATE_SQL_FIELDS,
    RunSqlInput,
    ValidateSqlInput,
)
from backend.entity.mcp.server import (
    ToolBinding,
    register_binding,
    tool_spec,
)
from backend.entity.mcp.sql_prepare import prepare_entity_sql
from backend.entity.mcp.sql_run import run_entity_sql


def _validate_sql(principal: Principal, arguments: Mapping[str, Any]) -> dict[str, Any]:
    prepared = prepare_entity_sql(arguments["sql"], principal.user)
    body: dict[str, Any] = {"entities": list(prepared.entities)}
    partial = [
        {"table_name": item.table_name, "column": item.column}
        for item in prepared.partial_columns
    ]
    if partial:
        body["partial_columns"] = partial
    return body


def _run_sql(principal: Principal, arguments: Mapping[str, Any]) -> dict[str, Any]:
    return run_entity_sql(
        arguments["sql"],
        principal.user,
        pat_id=principal.actor_token_id,
        request_id=get_request_id(),
        max_rows=arguments.get("max_rows"),
    )


register_binding(
    ToolBinding(
        spec=tool_spec("validate_sql"),
        schema_model=ValidateSqlInput,
        fields=VALIDATE_SQL_FIELDS,
        handler=_validate_sql,
    )
)
register_binding(
    ToolBinding(
        spec=tool_spec("run_sql"),
        schema_model=RunSqlInput,
        fields=RUN_SQL_FIELDS,
        handler=_run_sql,
        admits=True,
    )
)
