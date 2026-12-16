"""Entity-database SQL for Entity Data API action verbs.

A ``row_id`` page executes the profile view's query text with the page bound in
one block, on the reader connection. Under that same condition, an offset total
counts that view text. A custom order or a row-dependent profile with a
non-leakproof filter reads and counts the security_barrier view. Writes run on
the owner connection against the physical table and return only ``row_id``; the
caller presents written rows through its read view.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from contextlib import contextmanager
from typing import Any, Iterator, Literal

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from backend.core.admission import bind_admission_cancel, clear_admission_cancel
from backend.core.config import get_settings
from backend.core.db import bind_checkout_budget, map_platform_db_error
from backend.core.errors import (
    AppError,
    PlatformCapacityExceeded,
    PlatformTimeout,
    ReadLaneSaturated,
)
from backend.core.metrics import record_reject
from backend.core.read_gate import current_reader_actor, get_reader_gate
from backend.entity.data.deadline import deadline_active, remaining_ms
from backend.entity.attribute_type import resolve
from backend.entity.data.capabilities import ROW_WRITE_LIMIT
from backend.entity.data.filters import CompiledFilter
from backend.entity.data.head import HeadTarget
from backend.entity.data.paging import RowSort
from backend.entity.data.values import decode_row, reference_value_attr
from backend.entity.change_log import SOURCE_GUC, SUBJECT_GUC
from backend.entity.ddl import (
    ENTITY_ACCESS_SCHEMA,
    ENTITY_DATA_SCHEMA,
    ROW_ID_COLUMN,
    ident,
    qualified_table,
)
from backend.entity.entity_db import (
    get_entity_engine,
    get_entity_reader_engine,
    get_entity_reader_slow_engine,
)
from backend.entity.errors import (
    EntityNotServing,
    EntityRowConflict,
    EntityRowInvalid,
    EntityRowLimitExceeded,
    EntityRowNotFound,
)
from backend.entity.write_fence import acquire_write_fence

logger = logging.getLogger(__name__)

__all__ = [
    "analyze_write_stage",
    "clear_target_rows",
    "copy_write_stage",
    "create_write_stage",
    "drop_write_stage",
    "delete_ids",
    "entity_connection",
    "entity_read_connection",
    "index_write_stage",
    "insert_row",
    "query_in_rows",
    "query_keyset",
    "query_offset",
    "require_entity_capacity",
    "require_entity_reader_capacity",
    "select_by_column",
    "select_ids",
    "select_matching",
    "select_stored_matching",
    "select_stored_row",
    "set_change_log_actor",
    "set_write_timeouts",
    "update_ids",
    "write_staged_counts",
]


def require_entity_capacity() -> Engine:
    settings = get_settings()
    if settings.store_backend == "memory":
        raise PlatformCapacityExceeded()
    try:
        return get_entity_engine()
    except PoolTimeoutError as exc:
        mapped = map_platform_db_error(exc)
        raise mapped or PlatformCapacityExceeded() from exc


def require_entity_reader_capacity() -> Engine:
    settings = get_settings()
    if settings.store_backend == "memory":
        raise PlatformCapacityExceeded()
    try:
        return get_entity_reader_engine()
    except PoolTimeoutError as exc:
        mapped = map_platform_db_error(exc)
        raise mapped or PlatformCapacityExceeded() from exc


@contextmanager
def entity_connection(
    target: HeadTarget, *, pulse: Callable[[], int] | None = None
) -> Iterator[Connection]:
    """Owner connection for writes. Reads use ``entity_read_connection``."""
    engine = require_entity_capacity()
    try:
        with engine.begin() as conn:
            if pulse is not None:
                set_write_timeouts(conn, pulse())
            acquire_write_fence(conn, target)
            yield conn
    except Exception as exc:
        raise _translate(exc) from exc


def _statement_budget_ms(explicit: int | None) -> int | None:
    if deadline_active():
        left = remaining_ms()
        if explicit is None:
            return left
        return min(left, max(1, int(explicit)))
    if explicit is None:
        return None
    return max(1, int(explicit))


def _bind_reader_cancel(conn: Connection) -> None:
    fairy = getattr(conn, "connection", None)
    raw = getattr(fairy, "driver_connection", None) or getattr(
        fairy, "dbapi_connection", None
    )
    cancel = getattr(raw, "cancel", None)
    if not callable(cancel):
        return
    if not bind_admission_cancel(cancel):
        raise PlatformTimeout()


@contextmanager
def entity_read_connection(
    ctx: str | None,
    *,
    statement_timeout_ms: int | None = None,
    lane: str = "fast",
) -> Iterator[Connection]:
    """``refraq_reader`` connection with the signed access context set for this transaction.

    Profile views are granted only to the reader role; the owner cannot select them.
    ``lane="slow"`` takes the single slow-lane slot and fails immediately when it
    is already held. Checkout wait and ``statement_timeout`` use the request
    deadline when one is active.
    """
    gate = get_reader_gate()
    slow = False
    try:
        with gate.hold(current_reader_actor()):
            if lane == "slow":
                if not gate.try_slow():
                    record_reject(ReadLaneSaturated.code)
                    raise ReadLaneSaturated()
                slow = True
                engine = get_entity_reader_slow_engine()
            else:
                engine = require_entity_reader_capacity()
            timeout_ms = _statement_budget_ms(statement_timeout_ms)
            checkout = (remaining_ms() / 1000.0) if deadline_active() else None
            with bind_checkout_budget(checkout):
                with engine.begin() as conn:
                    conn.execute(
                        text("SELECT set_config('app.ctx', :token, true)"),
                        {"token": ctx or ""},
                    )
                    if timeout_ms is not None:
                        conn.execute(
                            text("SELECT set_config('statement_timeout', :ms, true)"),
                            {"ms": str(timeout_ms)},
                        )
                    _bind_reader_cancel(conn)
                    try:
                        yield conn
                    finally:
                        clear_admission_cancel()
    except Exception as exc:
        raise _translate(exc) from exc
    finally:
        if slow:
            gate.release_slow()


def _read_from(target: HeadTarget) -> str:
    if target.read_relation is None:
        raise EntityNotServing()
    return target.read_relation


def insert_row(conn: Connection, target: HeadTarget, values: dict[str, Any]) -> int:
    columns = list(values.keys())
    col_sql = ", ".join(ident(name) for name in columns)
    param_sql = ", ".join(f":{name}" for name in columns)
    sql = (
        f"INSERT INTO {target.qualified_table} ({col_sql}) "
        f"VALUES ({param_sql}) RETURNING {ident('row_id')}"
    )
    return int(conn.execute(text(sql), values).scalar_one())


def select_by_column(
    conn: Connection,
    target: HeadTarget,
    column: str,
    value: Any,
    *,
    lock: bool = False,
    withheld_field: str | None = None,
) -> dict[str, Any]:
    """One row by locator. ``lock`` takes ``FOR UPDATE`` on the physical table.

    ``withheld_field`` is selected only from the read view. The physical table
    has no marker column.
    """
    marker = None if lock else withheld_field
    row = _fetch_one(conn, target, column, value, lock=lock, withheld_field=marker)
    if row is None:
        raise EntityRowNotFound()
    return decode_row(_column_names(target, marker), row, target)


def select_stored_row(
    conn: Connection,
    target: HeadTarget,
    column: str,
    value: Any,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Locked physical row as ``(decoded, driver)``.

    Grants and presentation use the decoded row. An equal-value check compares
    driver values with the encoded assignment, which is what ``IS DISTINCT FROM``
    compares.
    """
    row = _fetch_one(conn, target, column, value, lock=True)
    if row is None:
        raise EntityRowNotFound()
    names = _column_names(target)
    return decode_row(names, row, target), dict(zip(names, row, strict=True))


def _fetch_one(
    conn: Connection,
    target: HeadTarget,
    column: str,
    value: Any,
    *,
    lock: bool,
    withheld_field: str | None = None,
) -> tuple[Any, ...] | None:
    returning = _returning_cols(target, withheld_field)
    relation = target.qualified_table if lock else _read_from(target)
    sql = (
        f"SELECT {returning} FROM {relation} "
        f"WHERE {ident(column)} = :_locator"
        + (" FOR UPDATE" if lock else "")
    )
    found = conn.execute(text(sql), {"_locator": value}).one_or_none()
    if found is None:
        return None
    return tuple(found)


def select_ids(
    conn: Connection,
    target: HeadTarget,
    row_ids: list[int],
    *,
    withheld_field: str | None = None,
) -> dict[int, dict[str, Any]]:
    """Rows by id from the read relation; ids the relation does not show are absent."""
    if not row_ids:
        return {}
    returning = _returning_cols(target, withheld_field)
    sql = (
        f"SELECT {returning} FROM {_read_from(target)} "
        f"WHERE {ident('row_id')} = ANY(:ids)"
    )
    rows = conn.execute(text(sql), {"ids": list(row_ids)}).all()
    names = _column_names(target, withheld_field)
    decoded = [decode_row(names, tuple(row), target) for row in rows]
    return {int(row["row_id"]): row for row in decoded}


def update_ids(
    conn: Connection,
    target: HeadTarget,
    row_ids: list[int],
    values: dict[str, Any],
) -> int:
    if not row_ids:
        return 0
    assigns = ", ".join(f"{ident(name)} = :{name}" for name in values)
    params = dict(values)
    params["ids"] = row_ids
    distinct = " OR ".join(
        f"{ident(name)} IS DISTINCT FROM :{name}" for name in values
    )
    sql = (
        f"UPDATE {target.qualified_table} SET {assigns} "
        f"WHERE {ident('row_id')} = ANY(:ids) AND ({distinct})"
    )
    result = conn.execute(text(sql), params)
    return int(result.rowcount or 0)


def set_change_log_actor(conn: Connection, source: str, subject: str) -> None:
    """Attribute this write transaction. Both settings end when it commits."""
    conn.execute(
        text("SELECT set_config(:name, :value, true)"),
        {"name": SOURCE_GUC, "value": source},
    )
    conn.execute(
        text("SELECT set_config(:name, :value, true)"),
        {"name": SUBJECT_GUC, "value": subject},
    )


def set_write_timeouts(conn: Connection, remaining_ms: int) -> None:
    """Bound statement, lock, and idle-in-transaction waits to the remaining budget.

    ``idle_in_transaction_session_timeout`` is at least that budget so a gap
    spent encoding the next chunk is not cut by the connection default.
    """
    budget = str(max(1, int(remaining_ms)))
    conn.execute(text("SELECT set_config('statement_timeout', :ms, true)"), {"ms": budget})
    conn.execute(text("SELECT set_config('lock_timeout', :ms, true)"), {"ms": budget})
    conn.execute(
        text("SELECT set_config('idle_in_transaction_session_timeout', :ms, true)"),
        {"ms": budget},
    )


def create_write_stage(conn: Connection, columns: list[tuple[str, str]]) -> str:
    """Unlogged stage table in ``entity_data``, visible only until this transaction ends.

    The entity owner is not granted ``TEMP``, so this is an ``UNLOGGED`` table
    created inside the write transaction. ``drop_write_stage`` removes it
    before commit; a rollback removes the create with the rest of the write.
    """
    defs = ['"_ord" bigint NOT NULL', '"_present" text[] NOT NULL']
    for name, type_sql in columns:
        defs.append(f"{ident(name)} {type_sql}")
    qualified = qualified_table(ENTITY_DATA_SCHEMA, f"wstage_{uuid.uuid4().hex[:16]}")
    conn.execute(text(f"CREATE UNLOGGED TABLE {qualified} ({', '.join(defs)})"))
    return qualified


def analyze_write_stage(conn: Connection, table: str, key: str) -> None:
    """Refresh planner stats for the staged match key without building an index.

    Joins and anti-joins against the stage use only this column. A full-table
    ``ANALYZE`` would also sample ``_present`` and every attribute column.
    """
    conn.execute(text(f"ANALYZE {table} ({ident(key)})"))


def index_write_stage(conn: Connection, table: str, key: str) -> None:
    """Index the staged match key and refresh its planner stats.

    Heterogeneous upsert and replace look the staged row up once per conflict.
    """
    conn.execute(text(f"CREATE INDEX ON {table} ({ident(key)})"))
    conn.execute(text(f"ANALYZE {table} ({ident(key)})"))


def drop_write_stage(conn: Connection, table: str) -> None:
    conn.execute(text(f"DROP TABLE {table}"))


def copy_write_stage(
    conn: Connection,
    table: str,
    columns: list[str],
    rows: list[tuple[Any, ...]],
) -> None:
    """Copy one chunk. ``columns`` follow ``_ord`` and ``_present``."""
    if not rows:
        return
    names = ", ".join(ident(name) for name in ["_ord", "_present", *columns])
    statement = f"COPY {table} ({names}) FROM STDIN"
    raw = conn.connection.driver_connection
    with raw.cursor() as cursor:
        with cursor.copy(statement) as copy:
            for row in rows:
                copy.write_row(row)


def clear_target_rows(conn: Connection, target: str) -> int:
    """Delete every row in ``target`` inside the current write transaction."""
    result = conn.execute(text(f"DELETE FROM {target}"))
    return int(result.rowcount or 0)


def write_staged_counts(
    conn: Connection,
    *,
    target: str,
    stage: str,
    mode: str,
    key: str,
    columns: list[str],
    present_columns: Mapping[str, bool] | None = None,
    total: int,
) -> tuple[int, int, int, int, int]:
    """Set-wise insert, update, or delete. Changed counts come from ``RETURNING``.

    ``upsert`` and ``replace`` classify every staged row as inserted, updated,
    or unchanged, so unchanged is ``total`` minus the rows ``RETURNING``
    reported. ``delete`` removes every match, so unmatched is ``total`` minus
    deleted. Both depend on validation having rejected duplicate match keys.
    ``update`` still counts matches with a join, because unchanged and
    unmatched both skip the write. Locks are taken by this statement.
    """
    sql = _staged_sql(
        target, stage, mode, key, columns, present_columns, total=total
    )
    row = conn.execute(text(sql)).one()
    return tuple(int(value) for value in row)  # type: ignore[return-value]


def _staged_sql(
    target: str,
    stage: str,
    mode: str,
    key: str,
    columns: list[str],
    present_columns: Mapping[str, bool] | None,
    *,
    total: int,
) -> str:
    if mode == "delete":
        return _delete_sql(target, stage, key, total)
    assert present_columns is not None
    if mode == "update":
        return _update_sql(target, stage, key, columns, present_columns)
    if mode == "create":
        return _create_sql(target, stage, columns, present_columns)
    if mode == "replace":
        return _replace_sql(target, stage, key, columns, present_columns, total)
    return _upsert_sql(target, stage, key, columns, present_columns, total)


def _stage_expr(name: str, present_columns: Mapping[str, bool]) -> str:
    if name not in present_columns:
        return "NULL"
    if present_columns[name]:
        return f"s.{ident(name)}"
    return (
        f"CASE WHEN {_sql_lit(name)} = ANY(s.{ident('_present')}) "
        f"THEN s.{ident(name)} ELSE NULL END"
    )


def _sql_lit(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _create_sql(
    target: str,
    stage: str,
    columns: list[str],
    present_columns: Mapping[str, bool],
) -> str:
    col_sql = ", ".join(ident(name) for name in columns)
    select_sql = ", ".join(_stage_expr(name, present_columns) for name in columns)
    return f"""
WITH written AS (
    INSERT INTO {target} ({col_sql})
    SELECT {select_sql}
    FROM {stage} AS s
    RETURNING (old.{ident('row_id')} IS NULL) AS inserted
)
SELECT
    (SELECT count(*) FROM written WHERE inserted)::int,
    0,
    0,
    0,
    0
"""


def _upsert_clauses(
    stage: str,
    key: str,
    columns: list[str],
    present_columns: Mapping[str, bool],
) -> tuple[str, str, str, str]:
    others = [
        name
        for name in columns
        if name != key and name in present_columns
    ]
    col_sql = ", ".join(ident(name) for name in columns)
    select_sql = ", ".join(_stage_expr(name, present_columns) for name in columns)
    if others:
        assigns = _upsert_assigns(stage, key, others, present_columns)
        guard = _upsert_guard(stage, key, others, present_columns)
    else:
        assigns = f"{ident(key)} = excluded.{ident(key)}"
        guard = "FALSE"
    return col_sql, select_sql, assigns, guard


def _upsert_sql(
    target: str,
    stage: str,
    key: str,
    columns: list[str],
    present_columns: Mapping[str, bool],
    total: int,
) -> str:
    col_sql, select_sql, assigns, guard = _upsert_clauses(
        stage, key, columns, present_columns
    )
    unchanged = f"({int(total)} - (SELECT count(*) FROM written))::int"
    return f"""
WITH written AS (
    INSERT INTO {target} AS t ({col_sql})
    SELECT {select_sql}
    FROM {stage} AS s
    ON CONFLICT ({ident(key)}) DO UPDATE SET {assigns}
    WHERE {guard}
    RETURNING (old.{ident('row_id')} IS NULL) AS inserted
)
SELECT
    (SELECT count(*) FROM written WHERE inserted)::int,
    (SELECT count(*) FROM written WHERE NOT inserted)::int,
    {unchanged},
    0,
    0
"""


def _replace_sql(
    target: str,
    stage: str,
    key: str,
    columns: list[str],
    present_columns: Mapping[str, bool],
    total: int,
) -> str:
    col_sql, select_sql, assigns, guard = _upsert_clauses(
        stage, key, columns, present_columns
    )
    unchanged = f"({int(total)} - (SELECT count(*) FROM written))::int"
    return f"""
WITH written AS (
    INSERT INTO {target} AS t ({col_sql})
    SELECT {select_sql}
    FROM {stage} AS s
    ON CONFLICT ({ident(key)}) DO UPDATE SET {assigns}
    WHERE {guard}
    RETURNING (old.{ident('row_id')} IS NULL) AS inserted
),
removed AS (
    DELETE FROM {target} AS t
    WHERE NOT EXISTS (
        SELECT 1
        FROM {stage} AS s
        WHERE s.{ident(key)} = t.{ident(key)}
    )
    RETURNING old.{ident('row_id')}
)
SELECT
    (SELECT count(*) FROM written WHERE inserted)::int,
    (SELECT count(*) FROM written WHERE NOT inserted)::int,
    {unchanged},
    (SELECT count(*) FROM removed)::int,
    0
"""


def _upsert_assigns(
    stage: str,
    key: str,
    others: list[str],
    present_columns: Mapping[str, bool],
) -> str:
    uniform = [name for name in others if present_columns.get(name)]
    heterogeneous = [name for name in others if not present_columns.get(name)]
    parts = [f"{ident(name)} = excluded.{ident(name)}" for name in uniform]
    if heterogeneous:
        parts.append(_conflict_assign(stage, key, heterogeneous))
    return ", ".join(parts)


def _upsert_guard(
    stage: str,
    key: str,
    others: list[str],
    present_columns: Mapping[str, bool],
) -> str:
    uniform = [name for name in others if present_columns.get(name)]
    heterogeneous = [name for name in others if not present_columns.get(name)]
    terms = [
        f"t.{ident(name)} IS DISTINCT FROM excluded.{ident(name)}" for name in uniform
    ]
    if heterogeneous:
        terms.append(_conflict_guard(stage, key, heterogeneous))
    return " OR ".join(terms)


def _conflict_assign(stage: str, key: str, names: list[str]) -> str:
    cases = ", ".join(
        f"CASE WHEN {_sql_lit(name)} = ANY(g.{ident('_present')}) "
        f"THEN g.{ident(name)} ELSE t.{ident(name)} END"
        for name in names
    )
    if len(names) == 1:
        lhs = ident(names[0])
    else:
        lhs = "(" + ", ".join(ident(name) for name in names) + ")"
    return (
        f"{lhs} = (SELECT {cases} "
        f"FROM {stage} AS g "
        f"WHERE g.{ident(key)} = excluded.{ident(key)})"
    )


def _conflict_guard(stage: str, key: str, others: list[str]) -> str:
    terms = " OR ".join(
        f"({_sql_lit(name)} = ANY(g.{ident('_present')}) "
        f"AND t.{ident(name)} IS DISTINCT FROM g.{ident(name)})"
        for name in others
    )
    return (
        f"(SELECT {terms} FROM {stage} AS g "
        f"WHERE g.{ident(key)} = excluded.{ident(key)})"
    )


def _update_sql(
    target: str,
    stage: str,
    key: str,
    columns: list[str],
    present_columns: Mapping[str, bool],
) -> str:
    others = [
        name
        for name in columns
        if name != key and name in present_columns
    ]
    matched = (
        f"SELECT 1 FROM {stage} AS s "
        f"JOIN {target} AS t ON t.{ident(key)} = s.{ident(key)}"
    )
    if not others:
        return f"""
SELECT
    0,
    0,
    (SELECT count(*) FROM ({matched}) AS matched)::int,
    0,
    ((SELECT count(*) FROM {stage}) - (SELECT count(*) FROM ({matched}) AS matched))::int
"""
    assigns = ", ".join(
        (
            f"{ident(name)} = s.{ident(name)}"
            if present_columns.get(name)
            else f"{ident(name)} = CASE WHEN {_sql_lit(name)} = ANY(s.{ident('_present')}) "
            f"THEN s.{ident(name)} ELSE t.{ident(name)} END"
        )
        for name in others
    )
    guard = " OR ".join(
        (
            f"t.{ident(name)} IS DISTINCT FROM s.{ident(name)}"
            if present_columns.get(name)
            else f"({_sql_lit(name)} = ANY(s.{ident('_present')}) "
            f"AND t.{ident(name)} IS DISTINCT FROM s.{ident(name)})"
        )
        for name in others
    )
    return f"""
WITH written AS (
    UPDATE {target} AS t
    SET {assigns}
    FROM {stage} AS s
    WHERE t.{ident(key)} = s.{ident(key)}
      AND ({guard})
    RETURNING (old.{ident('row_id')} IS NOT NULL) AS updated
),
matched AS (
    {matched}
)
SELECT
    0,
    (SELECT count(*) FROM written)::int,
    ((SELECT count(*) FROM matched) - (SELECT count(*) FROM written))::int,
    0,
    ((SELECT count(*) FROM {stage}) - (SELECT count(*) FROM matched))::int
"""


def _delete_sql(target: str, stage: str, key: str, total: int) -> str:
    unmatched = f"({int(total)} - (SELECT count(*) FROM written))::int"
    return f"""
WITH written AS (
    DELETE FROM {target} AS t
    USING {stage} AS s
    WHERE t.{ident(key)} = s.{ident(key)}
    RETURNING old.{ident('row_id')}
)
SELECT
    0,
    0,
    0,
    (SELECT count(*) FROM written)::int,
    {unmatched}
"""


def delete_ids(conn: Connection, target: HeadTarget, row_ids: list[int]) -> int:
    if not row_ids:
        return 0
    result = conn.execute(
        text(
            f"DELETE FROM {target.qualified_table} "
            f"WHERE {ident('row_id')} = ANY(:ids)"
        ),
        {"ids": row_ids},
    )
    return int(result.rowcount or 0)


def select_matching(
    conn: Connection,
    target: HeadTarget,
    compiled: CompiledFilter,
) -> list[dict[str, Any]]:
    """Physical rows matching a filter, locked for write attribution. Owner connection."""
    stored = select_stored_matching(conn, target, compiled)
    return [decoded for decoded, _driver in stored]


def select_stored_matching(
    conn: Connection,
    target: HeadTarget,
    compiled: CompiledFilter,
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Each locked match as ``(decoded, driver)``. See ``select_stored_row``."""
    where_sql, params = _where(compiled)
    returning = _returning_cols(target)
    sql = (
        f"SELECT {returning} FROM {target.qualified_table}{where_sql} "
        f"ORDER BY {ident('row_id')} ASC LIMIT {ROW_WRITE_LIMIT + 1} FOR UPDATE"
    )
    rows = conn.execute(text(sql), params).all()
    if len(rows) > ROW_WRITE_LIMIT:
        raise EntityRowLimitExceeded()
    names = _column_names(target)
    return [
        (decode_row(names, raw, target), dict(zip(names, raw, strict=True)))
        for raw in (tuple(row) for row in rows)
    ]


@dataclass(frozen=True, slots=True)
class PageResult:
    items: list[dict[str, Any]]
    total: int | None
    has_more: bool
    estimated_total: int | None = None
    estimate_failed: bool = False


def query_page(
    conn: Connection,
    target: HeadTarget,
    *,
    fields: list[str],
    compiled: CompiledFilter | None,
    row_dependent: bool,
    limit: int,
    offset: int,
    total_mode: Literal["none", "estimated", "exact"],
    sort: RowSort = RowSort(),
) -> PageResult:
    """One page. ``none`` probes one extra row; ``exact`` counts; ``estimated`` asks the planner."""
    if total_mode == "exact":
        items, total = query_offset(
            conn,
            target,
            fields=fields,
            compiled=compiled,
            row_dependent=row_dependent,
            limit=limit,
            offset=offset,
            include_total=True,
            sort=sort,
        )
        has_more = total is not None and offset + len(items) < total
        return PageResult(items, total, has_more, None)
    items, _total = query_offset(
        conn,
        target,
        fields=fields,
        compiled=compiled,
        row_dependent=row_dependent,
        limit=limit + 1,
        offset=offset,
        include_total=False,
        sort=sort,
    )
    has_more = len(items) > limit
    page = items[:limit]
    estimated: int | None = None
    estimate_failed = False
    if total_mode == "estimated":
        _, estimated, estimate_failed = _estimate_count(conn, target, compiled)
    return PageResult(page, None, has_more, estimated, estimate_failed)


def explain_page_cost(
    conn: Connection,
    target: HeadTarget,
    compiled: CompiledFilter | None,
    *,
    limit: int,
    offset: int,
    sort: RowSort,
    total_mode: str,
) -> tuple[float | None, int | None, bool]:
    """Planner cost of the page (and of an exact count, when one will run).

    The third value is true when an estimate failed and the page cost is missing
    or incomplete. ``AppError`` still propagates.
    """
    page_sql = (
        f"SELECT total_cost, plan_rows FROM "
        f"{qualified_table(ENTITY_ACCESS_SCHEMA, 'profile_page_estimate')}("
        "CAST(:_view AS regclass), CAST(:_cols AS text[]), :_limit, :_offset, "
        "CAST(:_after AS bigint), CAST(:_filter AS jsonb), :_order_by, :_order_dir)"
    )
    try:
        row = conn.execute(
            text(page_sql),
            {
                "_view": _read_from(target),
                "_cols": ["row_id"],
                "_limit": int(limit),
                "_offset": int(offset),
                "_after": None,
                "_filter": None if compiled is None else compiled.profile_json,
                "_order_by": sort.field,
                "_order_dir": "desc" if sort.descending else "asc",
            },
        ).one()
    except Exception as exc:
        mapped = map_platform_db_error(exc)
        if mapped is not None:
            raise mapped from exc
        logger.warning("entity page cost estimate failed", exc_info=True)
        return None, None, True
    cost = None if row[0] is None else float(row[0])
    rows = None if row[1] is None else max(0, int(float(row[1])))
    failed = False
    if total_mode == "exact":
        count_cost, count_rows, count_failed = _estimate_count(conn, target, compiled)
        failed = count_failed
        if count_cost is not None and (cost is None or count_cost > cost):
            cost = count_cost
        if rows is None:
            rows = count_rows
    return cost, rows, failed


def _estimate_count(
    conn: Connection, target: HeadTarget, compiled: CompiledFilter | None
) -> tuple[float | None, int | None, bool]:
    sql = (
        f"SELECT total_cost, plan_rows FROM "
        f"{qualified_table(ENTITY_ACCESS_SCHEMA, 'profile_count_estimate')}("
        "CAST(:_view AS regclass), CAST(:_filter AS jsonb))"
    )
    try:
        row = conn.execute(
            text(sql),
            {
                "_view": _read_from(target),
                "_filter": None if compiled is None else compiled.profile_json,
            },
        ).one()
    except Exception as exc:
        mapped = map_platform_db_error(exc)
        if mapped is not None:
            raise mapped from exc
        logger.warning("entity count estimate failed", exc_info=True)
        return None, None, True
    cost = None if row[0] is None else float(row[0])
    rows = None if row[1] is None else max(0, int(float(row[1])))
    return cost, rows, False


def query_offset(
    conn: Connection,
    target: HeadTarget,
    *,
    fields: list[str],
    compiled: CompiledFilter | None,
    row_dependent: bool,
    limit: int,
    offset: int,
    include_total: bool,
    sort: RowSort = RowSort(),
) -> tuple[list[dict[str, Any]], int | None]:
    if _page_through_profile(compiled, row_dependent, sort):
        items = _profile_page_rows(
            conn,
            target,
            fields=fields,
            compiled=compiled,
            limit=limit,
            offset=offset,
            after=None,
            sort=sort,
        )
        total = _profile_count(conn, target, compiled) if include_total else None
        return items, total

    where_sql, params = _where(compiled)
    source = f"FROM {_read_from(target)}{where_sql}"
    select_cols = ", ".join(ident(name) for name in fields)
    sql = (
        f"SELECT {select_cols} {source} "
        f"ORDER BY {sort.order_sql()} LIMIT :_limit OFFSET :_offset"
    )
    rows = conn.execute(text(sql), {**params, "_limit": limit, "_offset": offset}).all()
    items = [decode_row(fields, tuple(row), target) for row in rows]
    total: int | None = None
    if include_total:
        if _count_through_profile(compiled, row_dependent):
            total = _profile_count(conn, target, compiled)
        else:
            total = int(conn.execute(text(f"SELECT count(*) {source}"), params).scalar_one())
    return items, total


def query_keyset(
    conn: Connection,
    target: HeadTarget,
    *,
    fields: list[str],
    compiled: CompiledFilter | None,
    row_dependent: bool,
    limit: int,
    after_row_id: int | None,
) -> tuple[list[dict[str, Any]], int | None]:
    fetch = limit + 1
    # The continuation needs the last returned row's id even for a narrower projection.
    include_row_id = ROW_ID_COLUMN in fields
    read_fields = fields if include_row_id else [*fields, ROW_ID_COLUMN]
    if _page_through_profile(compiled, row_dependent):
        items = _profile_page_rows(
            conn,
            target,
            fields=read_fields,
            compiled=compiled,
            limit=fetch,
            offset=0,
            after=after_row_id,
        )
    else:
        # With row_id ordering, only a non-leakproof filter takes this path.
        where_sql, params = _where(compiled)
        if after_row_id is not None:
            where_sql += f" AND {ident(ROW_ID_COLUMN)} > :_after"
            params["_after"] = after_row_id
        select_cols = ", ".join(ident(name) for name in read_fields)
        sql = (
            f"SELECT {select_cols} FROM {_read_from(target)}{where_sql} "
            f"ORDER BY {ident(ROW_ID_COLUMN)} ASC LIMIT :_limit"
        )
        params["_limit"] = fetch
        rows = conn.execute(text(sql), params).all()
        items = [decode_row(read_fields, tuple(row), target) for row in rows]
    page = items[:limit]
    next_after = page[-1][ROW_ID_COLUMN] if len(items) > limit else None
    if not include_row_id:
        for item in page:
            del item[ROW_ID_COLUMN]
    return page, next_after


def query_in_rows(
    conn: Connection,
    target: HeadTarget,
    *,
    fields: list[str],
    compiled: CompiledFilter,
    row_dependent: bool,
    limit: int,
) -> list[dict[str, Any]]:
    """Fetch bounded rows for a leakproof ``in`` filter via profile_page when eligible."""
    if limit < 1:
        return []
    if _page_through_profile(compiled, row_dependent):
        return _profile_page_rows(
            conn,
            target,
            fields=fields,
            compiled=compiled,
            limit=limit,
            offset=0,
            after=None,
        )
    where_sql, params = _where(compiled)
    select_cols = ", ".join(ident(name) for name in fields)
    sql = (
        f"SELECT {select_cols} FROM {_read_from(target)}{where_sql} "
        f"ORDER BY {ident('row_id')} ASC LIMIT :_limit"
    )
    rows = conn.execute(text(sql), {**params, "_limit": limit}).all()
    return [decode_row(fields, tuple(row), target) for row in rows]


def _page_through_profile(
    compiled: CompiledFilter | None,
    row_dependent: bool,
    sort: RowSort = RowSort(),
) -> bool:
    if not row_dependent:
        return True
    return (compiled is None or compiled.leakproof) and sort.field == ROW_ID_COLUMN


def _count_through_profile(
    compiled: CompiledFilter | None, row_dependent: bool
) -> bool:
    return not row_dependent or compiled is None or compiled.leakproof


def _profile_count(conn: Connection, target: HeadTarget, compiled: CompiledFilter | None) -> int:
    """Count the view text. The reader passes the view and a filter, not SQL."""
    sql = (
        f"SELECT {qualified_table(ENTITY_ACCESS_SCHEMA, 'profile_count')}("
        "CAST(:_view AS regclass), CAST(:_filter AS jsonb))"
    )
    value = conn.execute(
        text(sql),
        {
            "_view": _read_from(target),
            "_filter": None if compiled is None else compiled.profile_json,
        },
    ).scalar_one()
    return int(value)


def _profile_page_rows(
    conn: Connection,
    target: HeadTarget,
    *,
    fields: list[str],
    compiled: CompiledFilter | None,
    limit: int,
    offset: int,
    after: int | None,
    sort: RowSort = RowSort(),
) -> list[dict[str, Any]]:
    """Read one page through the profile function."""
    if limit < 1:
        raise EntityRowInvalid()
    record = _record_definition(fields, target)
    select_cols = ", ".join(ident(name) for name in fields)
    sql = (
        f"SELECT {select_cols} FROM "
        f"{qualified_table(ENTITY_ACCESS_SCHEMA, 'profile_page')}("
        "CAST(:_view AS regclass), CAST(:_columns AS text[]), "
        ":_limit, :_offset, :_after, CAST(:_filter AS jsonb), "
        "CAST(:_sort_column AS text), CAST(:_sort_direction AS text)"
        f") AS page({record})"
    )
    rows = conn.execute(
        text(sql),
        {
            "_view": _read_from(target),
            "_columns": list(fields),
            "_limit": limit,
            "_offset": offset,
            "_after": after,
            "_filter": None if compiled is None else compiled.profile_json,
            "_sort_column": sort.field,
            "_sort_direction": "desc" if sort.descending else "asc",
        },
    ).all()
    return [decode_row(fields, tuple(row), target) for row in rows]


def _record_definition(fields: list[str], target: HeadTarget) -> str:
    by_name = {attr.name: attr for attr in target.attributes}
    parts: list[str] = []
    for name in fields:
        if name == "row_id":
            sql_type = "bigint"
        elif name == "__withheld":
            sql_type = "text[]"
        else:
            attr = by_name[name]
            if attr.type == "reference":
                attr = reference_value_attr(attr, target)
            sql_type = resolve(attr.type).physical_sql(attr)
        parts.append(f"{ident(name)} {sql_type}")
    return ", ".join(parts)


def _where(compiled: CompiledFilter | None) -> tuple[str, dict[str, Any]]:
    if compiled is None:
        return "", {}
    return f" WHERE {compiled.sql}", dict(compiled.params)


def _column_names(
    target: HeadTarget, withheld_field: str | None = None
) -> list[str]:
    names = ["row_id", *[attr.name for attr in target.attributes]]
    if withheld_field:
        names.append(withheld_field)
    return names


def _returning_cols(
    target: HeadTarget, withheld_field: str | None = None
) -> str:
    return ", ".join(ident(name) for name in _column_names(target, withheld_field))


def _translate(exc: BaseException) -> BaseException:
    if isinstance(exc, AppError):
        return exc
    mapped = map_platform_db_error(exc)
    if mapped is not None:
        return mapped
    state = _sqlstate(exc)
    if state == "23505":
        return EntityRowConflict()
    if state in {"23502", "23514"} or (state and state.startswith("22")):
        return EntityRowInvalid()
    if state == "42P01":
        return EntityNotServing()
    return exc


def _sqlstate(exc: BaseException) -> str | None:
    current: BaseException | None = exc
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        code = getattr(current, "pgcode", None) or getattr(current, "sqlstate", None)
        if isinstance(code, str) and code:
            return code
        orig = getattr(current, "orig", None)
        if isinstance(orig, BaseException):
            code = getattr(orig, "pgcode", None) or getattr(orig, "sqlstate", None)
            if isinstance(code, str) and code:
                return code
        current = current.__cause__ or current.__context__
    return None
