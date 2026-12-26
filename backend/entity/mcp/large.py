"""Large query control tools. Download capabilities are issued only on explicit calls."""

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from backend.admin.principal import Principal
from backend.core.errors import AppError
from backend.core.time import format_instant, utc_now
from backend.entity.errors import EntitySqlInvalid
from backend.entity.large_queries.access import check_access, fingerprint
from backend.entity.large_queries.download import issue, require_download_configuration
from backend.entity.large_queries.registry import (
    QUERY_ID,
    QueryUnavailable,
    enqueue,
    lookup,
    owned_by,
)
from backend.entity.mcp import sql
from backend.entity.mcp.arguments import VALIDATE_SQL_FIELDS, FieldRule
from backend.entity.mcp.server import ToolBinding, register_binding, tool_spec
from backend.jobs.store import TERMINAL, get_job_store, mark_cancelled


class SubmitInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sql: str = Field(min_length=1, description="One read-only Entity SQL statement.")
    request_key: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
        description="Reuse only to retry the same submission.",
    )


class QueryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query_id: str = Field(pattern=f"^{QUERY_ID.pattern}$")


def _status(query_id: str, job) -> dict[str, Any]:
    result = {"query_id": query_id, "status": job.status}
    if job.status not in TERMINAL:
        result["poll_after_seconds"] = 5
    if job.status == "failed":
        result["error_code"] = job.error_code
    return result


def _submit(principal: Principal, arguments: Mapping[str, Any]) -> dict:
    require_download_configuration()
    prepared = sql._prepare_sql(arguments["sql"], principal.user)
    if not prepared.entities:
        raise EntitySqlInvalid("Large queries must reference a readable Entity")
    row, job = enqueue(
        principal,
        prepared.submitted_sql,
        list(prepared.entities),
        fingerprint(prepared.decisions),
        arguments.get("request_key"),
    )
    return _status(row.id, job)


def _owned(principal: Principal, arguments: Mapping[str, Any]):
    row = lookup(arguments["query_id"])
    if not owned_by(row, principal):
        raise QueryUnavailable()
    job = get_job_store().get(row.job_id)
    if job is None:
        raise QueryUnavailable()
    if job.status == "succeeded" and row.expires_at is None:
        row = lookup(row.id)
    return row, job


def _get(principal: Principal, arguments: Mapping[str, Any]) -> dict:
    row, job = _owned(principal, arguments)
    result = _status(row.id, job)
    if job.status == "succeeded":
        if not row.manifest or not row.expires_at or row.expires_at <= utc_now():
            result["result_status"] = "expired"
        else:
            try:
                check_access(row, principal.user)
            except AppError:
                raise QueryUnavailable() from None
            result["result_status"] = "ready"
            result["result"] = {
                **row.manifest,
                "expires_at": format_instant(row.expires_at),
            }
    return result


def _issue(principal: Principal, arguments: Mapping[str, Any]) -> dict:
    row, job = _owned(principal, arguments)
    if job.status != "succeeded":
        raise QueryUnavailable("Result is not ready")
    if not principal.actor_token_id:
        raise QueryUnavailable()
    return issue(row, principal.actor_token_id)


def _cancel(principal: Principal, arguments: Mapping[str, Any]) -> dict:
    row, job = _owned(principal, arguments)
    if job.status not in TERMINAL:
        job = mark_cancelled(job.id)
        if job is None:
            raise QueryUnavailable()
    return _status(row.id, job)


def _protected(handler):
    def call(principal, arguments):
        try:
            return handler(principal, arguments)
        except AppError:
            raise
        except Exception:
            # Driver errors may include SQL parameters, ticket data or paths.
            raise RuntimeError("Large query operation failed") from None

    return call


register_binding(
    ToolBinding(
        spec=tool_spec("submit_large_query"),
        schema_model=SubmitInput,
        fields={
            **VALIDATE_SQL_FIELDS,
            "request_key": FieldRule(
                "string", type_message="request_key must be a string"
            ),
        },
        handler=_protected(_submit),
        admits=True,
    )
)
for name, handler in (
    ("get_large_query", _get),
    ("get_query_download_url", _issue),
    ("cancel_large_query", _cancel),
):
    register_binding(
        ToolBinding(
            spec=tool_spec(name),
            schema_model=QueryInput,
            fields={
                "query_id": FieldRule(
                    "string", True, "query_id is required", "query_id must be a string"
                )
            },
            handler=_protected(handler),
        )
    )
