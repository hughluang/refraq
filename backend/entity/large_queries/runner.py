"""Supervised execution of a single, authorized Entity query."""

from __future__ import annotations

from decimal import Decimal
from time import monotonic
from typing import Any

import simplejson
from psycopg.types.json import set_json_loads

from backend.core.errors import AppError
from backend.core.secrets import decrypt_secret
from backend.core.time import utc_now
from backend.entity.access.enforce import (
    bind_access_surface,
    open_sql_access,
    reset_access_surface,
)
from backend.entity.entity_db import get_entity_reader_engine, require_unprivileged_role
from backend.entity.errors import EntitySqlTimeout
from backend.entity.large_queries.access import credential_user, fingerprint, recheck
from backend.entity.large_queries.parquet import write_result
from backend.entity.large_queries.registry import (
    QueryUnavailable,
    lookup,
    publish,
    reserve,
    result_path,
)
from backend.entity.mcp import sql
from backend.jobs.store import (
    claim_for_execution,
    current_worker_id,
    get_job_store,
    mark_failed,
)


def _execute(row, prepared, job, limit: int) -> dict[str, Any]:
    timeout = job.running_timeout_sec
    deadline = monotonic() + timeout - (utc_now() - job.started_at).total_seconds()
    token = sql._sign(
        prepared, prepared.decisions[0].user, row.request_id or "", timeout + 30
    )
    with get_entity_reader_engine().connect() as conn:
        with conn.begin() as transaction:
            conn.exec_driver_sql("SET TRANSACTION READ ONLY")
            require_unprivileged_role(conn, "ENTITY_READER_DATABASE_URL", reader=True)
            if (
                conn.exec_driver_sql("SELECT current_user").scalar_one()
                != "refraq_reader"
            ):
                raise QueryUnavailable()
            conn.exec_driver_sql("SELECT set_config('app.ctx', %s, true)", (token,))
            raw = sql._driver(conn)

            refresh_at = 0.0

            def check() -> None:
                nonlocal refresh_at
                now = monotonic()
                remaining = int((deadline - now) * 1000)
                if remaining <= 0:
                    raise EntitySqlTimeout()
                # The supervisor enforces the wall clock as well. Avoid a second
                # round trip on every fetch while far from the deadline.
                if now >= refresh_at or remaining <= 1000:
                    conn.exec_driver_sql(f"SET LOCAL statement_timeout = {remaining}")
                    refresh_at = now + 0.5

            check()
            # A WITHOUT HOLD portal is local to this transaction. Its description
            # is available before the first fetch, even for an empty result.
            with raw.cursor(name="refraq_result", binary=True) as cursor:
                set_json_loads(
                    lambda data: simplejson.loads(data, parse_float=Decimal), cursor
                )
                cursor.execute(f"SELECT * FROM ({prepared.bound_sql}) AS _q")
                columns, _ = sql.describe_result(raw, cursor.description, prepared)
                result = write_result(result_path(row), cursor, columns, limit, check)
            transaction.rollback()
    result["entities"] = row.entities
    if prepared.partial_columns:
        result["partial_columns"] = sql._partial_payload(prepared)
    return result


def _failure_code(exc: Exception) -> str:
    if isinstance(exc, AppError):
        return exc.code
    return "ENTITY_SQL_TIMEOUT" if sql._is_timeout(exc) else "ENTITY_SQL_FAILED"


def run_large_query(job_id: str) -> dict[str, str]:
    job = claim_for_execution(
        job_id, celery_task_id=job_id, claimed_by=current_worker_id()
    )
    if not job:
        current = get_job_store().get(job_id)
        return {"status": current.status if current else "missing"}
    surface = bind_access_surface("entity_mcp")
    path = None
    try:
        row = lookup(job.input["query_id"])
        if row.job_id != job_id or not row.encrypted_sql:
            raise QueryUnavailable()
        user = credential_user(row, row.token_id)
        prepared = sql._prepare_sql(decrypt_secret(row.encrypted_sql), user)
        if fingerprint(prepared.decisions) != row.access_hash:
            raise QueryUnavailable()
        limit = reserve(row.id)
        path = result_path(row)
        with open_sql_access(
            prepared.decisions,
            user,
            pat_id=row.token_id,
            request_id=row.request_id,
            submitted_sql=prepared.submitted_sql,
        ) as audit:
            try:
                manifest = _execute(row, prepared, job, limit)
                recheck(row, row.token_id)
                audit.row_count = manifest["row_count"]
            except Exception as exc:
                audit.fail(_failure_code(exc))
                raise
        publish(row.id, manifest)
        return {"status": "succeeded"}
    except Exception as exc:
        # Public Job errors and Celery logs must never contain SQL, rows or paths.
        terminal = mark_failed(
            job_id,
            error_code=_failure_code(exc),
            error_summary="Large Entity query failed",
        )
        if path and terminal and terminal.status != "succeeded":
            path.with_suffix(".part").unlink(missing_ok=True)
            path.unlink(missing_ok=True)
        return {"status": terminal.status if terminal else "missing"}
    finally:
        reset_access_surface(surface)
