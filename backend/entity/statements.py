"""One statement on the entity owner connection for Data Channel SQL."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from psycopg.pq import TransactionStatus
from sqlalchemy import text
from sqlalchemy.engine import Result
from sqlglot import parse
from sqlglot.errors import SqlglotError

from backend.entity.ddl import ENTITY_DATA_SCHEMA
from backend.entity.entity_db import get_entity_engine

__all__ = [
    "EntityStatement",
    "EntityStatementLimit",
    "EntityStatementRejected",
    "execute_entity_statement",
]


class EntityStatementRejected(Exception):
    """The text is not exactly one PostgreSQL statement."""

    def __init__(self) -> None:
        super().__init__("SQL must be exactly one statement")


class EntityStatementLimit(Exception):
    """The statement returned more rows than the caller will hold."""

    def __init__(self, limit: int) -> None:
        super().__init__(f"statement returned more than {limit} rows")
        self.limit = limit


@dataclass(frozen=True)
class EntityStatement:
    rows: list[dict[str, Any]]
    rowcount: int | None


def _exactly_one_postgres_statement(sql: str) -> bool:
    """Same count as ``prove_one_statement`` for postgresql.

    Entity does not import metadata. One trailing semicolon is ignored.
    Driver placeholders are ignored by the count; they are not SQL syntax.
    """
    cleaned = (sql or "").strip()
    body = cleaned[:-1].strip() if cleaned.endswith(";") else cleaned
    if not body:
        return False
    try:
        statements = [
            item
            for item in parse(_without_driver_placeholders(body), read="postgres")
            if item is not None
        ]
    except SqlglotError:
        return False
    return len(statements) == 1


def _without_driver_placeholders(sql: str) -> str:
    out: list[str] = []
    index = 0
    while index < len(sql):
        if sql.startswith("%%", index):
            out.append("%%")
            index += 2
            continue
        if sql.startswith("%s", index):
            out.append("NULL")
            index += 2
            continue
        if sql.startswith("%(", index):
            end = sql.find(")s", index)
            if end != -1:
                out.append("NULL")
                index = end + 2
                continue
        out.append(sql[index])
        index += 1
    return "".join(out)


def execute_entity_statement(
    sql: str,
    *,
    timeout_sec: int,
    max_rows: int,
    params: Sequence[Any] | None = None,
    autocommit: bool = False,
    prepare: Callable[[Any], None] | None = None,
) -> EntityStatement:
    """Run ``sql`` as the entity owner with ``search_path`` set to ``entity_data``.

    The text must already be exactly one statement. By default the transaction
    commits when this returns, a driver error rolls back, and a result past
    ``max_rows`` raises and rolls back. When ``autocommit`` is true, the
    statement runs outside a transaction block with session-scoped settings that
    are reset before the connection returns to the pool. ``prepare`` loads
    statement-scoped temporary tables and requires that transaction, so it is
    rejected together with ``autocommit``. ``params`` is omitted from the
    driver call when it is absent. A present list, including an empty one, is
    bound.
    """
    if autocommit and prepare is not None:
        raise ValueError("datasets cannot be used when autocommit is true")
    if not _exactly_one_postgres_statement(sql):
        raise EntityStatementRejected()
    if autocommit:
        raw_conn = get_entity_engine().connect()
        conn = raw_conn.execution_options(isolation_level="AUTOCOMMIT")
        body_failed = False
        try:
            return _run_statement(
                conn,
                sql,
                timeout_sec=timeout_sec,
                max_rows=max_rows,
                params=params,
                is_local=False,
            )
        except Exception:
            body_failed = True
            raise
        finally:
            _reset_autocommit_connection(raw_conn, conn, body_failed=body_failed)
    with get_entity_engine().begin() as conn:
        if prepare is not None:
            prepare(conn)
        if not _exactly_one_postgres_statement(sql):
            raise EntityStatementRejected()
        return _run_statement(
            conn,
            sql,
            timeout_sec=timeout_sec,
            max_rows=max_rows,
            params=params,
            is_local=True,
        )


def _reset_autocommit_connection(
    raw_conn: Any, conn: Any, *, body_failed: bool
) -> None:
    try:
        try:
            conn.exec_driver_sql("RESET ALL")
        except Exception:
            raw_conn.invalidate()
            if not body_failed:
                raise
        else:
            info = getattr(getattr(raw_conn, "connection", None), "driver_connection", None)
            conn_info = getattr(info, "info", None)
            status = getattr(conn_info, "transaction_status", None)
            if status is not None and status != TransactionStatus.IDLE:
                raw_conn.invalidate()
    finally:
        raw_conn.close()


def _run_statement(
    conn: Any,
    sql: str,
    *,
    timeout_sec: int,
    max_rows: int,
    params: Sequence[Any] | None,
    is_local: bool = True,
) -> EntityStatement:
    timeout_ms = str(max(1, int(timeout_sec)) * 1000)
    conn.execute(
        text("SELECT set_config('search_path', :path, :is_local)"),
        {"path": ENTITY_DATA_SCHEMA, "is_local": is_local},
    )
    conn.execute(
        text("SELECT set_config('statement_timeout', :ms, :is_local)"),
        {"ms": timeout_ms, "is_local": is_local},
    )
    conn.execute(
        text("SELECT set_config('lock_timeout', :ms, :is_local)"),
        {"ms": timeout_ms, "is_local": is_local},
    )
    if params is None:
        result = conn.exec_driver_sql(sql)
    else:
        result = conn.exec_driver_sql(sql, tuple(params))
    if not result.returns_rows:
        return EntityStatement(rows=[], rowcount=_rowcount(result))
    fetched = result.mappings().fetchmany(max_rows + 1)
    if len(fetched) > max_rows:
        raise EntityStatementLimit(max_rows)
    rows = [dict(row) for row in fetched]
    return EntityStatement(rows=rows, rowcount=_rowcount(result))


def _rowcount(result: Result[Any]) -> int | None:
    count = result.rowcount
    if count is None or count < 0:
        return None
    return int(count)
