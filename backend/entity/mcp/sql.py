"""Entity SQL for the Entity MCP endpoint.

``validate_entity_sql`` and ``run_entity_sql`` are the whole interface. Gate,
binding, context signing, the reader-pool query, the Entity Access Log, and
view-name rewriting stay behind those two operations. Importing this module
registers ``validate_sql`` and ``run_sql``.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from backend.admin.principal import Principal
from backend.admin.user_store import UserRecord
from backend.core.admission import (
    admission_cancel_fired,
    bind_admission_cancel,
    clear_admission_cancel,
)
from backend.core.db import map_platform_db_error
from backend.core.errors import AppError
from backend.core.request_id import get_request_id
from backend.entity.access.context import CONTEXT_TTL_SEC
from backend.entity.access.enforce import (
    DataAccess,
    decide_sql_read,
    open_sql_access,
    sign_read_contexts,
)
from backend.entity.access.membership import person_of, readable_entity_ids
from backend.entity.access.scope import ReadScope
from backend.entity.ddl import ENTITY_ACCESS_SCHEMA, qualified_table
from backend.entity.entity_db import get_entity_reader_engine
from backend.entity.errors import (
    EntityNotFound,
    EntitySqlCancelled,
    EntitySqlFailed,
    EntitySqlInvalid,
    EntitySqlTimeout,
)
from backend.entity.mcp.arguments import (
    RUN_SQL_FIELDS,
    VALIDATE_SQL_FIELDS,
    RunSqlInput,
    ValidateSqlInput,
)
from backend.entity.mcp.server import ToolBinding, register_binding, tool_spec
from backend.entity.mcp.sql_encode import encode_sql_value
from backend.entity.parameters import entity_query_max_rows, entity_query_timeout_sec
from backend.entity.sql_gate import (
    EntitySqlError as GateSqlError,
    EntitySqlNotFound as GateSqlNotFound,
    bind_entity_sql,
)
from backend.entity.store import get_entity_store

_PLACEHOLDER = qualified_table(ENTITY_ACCESS_SCHEMA, "placeholder")
_IDENT = r"[A-Za-z_][A-Za-z0-9_]*"
_SKIP_AUDIT = frozenset(
    {
        "PLATFORM_CAPACITY_EXCEEDED",
        "ADMISSION_CAPACITY_EXCEEDED",
        "ADMISSION_ACTOR_LIMIT_EXCEEDED",
    }
)
_TIMEOUT_TYPE_NAMES = frozenset({"QueryCanceled"})


@dataclass(frozen=True, slots=True)
class _PartialColumn:
    """One row-varying column the statement names."""

    table_name: str
    column: str


@dataclass(frozen=True, slots=True)
class _PreparedSql:
    """Bound statement and the per-Entity facts execution needs.

    ``submitted_sql`` is the caller's text. A result may echo the referenced
    entities and must not echo ``bound_sql``. ``entities`` is the referenced
    ``table_name`` values, sorted. ``partial_columns`` is sorted by
    ``table_name`` then ``column``. ``decisions[i]`` is the read
    :class:`DataAccess` for ``entities[i]``. ``views`` maps each bare Profile
    View name to that Entity's ``table_name`` so a database error can replace
    the view identifier. ``physical_names`` maps each bare physical table or
    head name the same way.
    """

    submitted_sql: str
    bound_sql: str
    entities: tuple[str, ...]
    partial_columns: tuple[_PartialColumn, ...]
    decisions: tuple[DataAccess, ...]
    views: dict[str, str]
    physical_names: dict[str, str]


def validate_entity_sql(sql: str, user: UserRecord) -> dict[str, Any]:
    """Gate and resolve read access. No connection and no access log."""

    prepared = _prepare_sql(sql, user)
    body: dict[str, Any] = {"entities": list(prepared.entities)}
    partial = _partial_payload(prepared)
    if partial:
        body["partial_columns"] = partial
    return body


def run_entity_sql(
    sql: str,
    user: UserRecord,
    *,
    pat_id: str | None,
    request_id: str | None,
    max_rows: int | None,
) -> dict[str, Any]:
    """Prepare, sign, execute, and append one access-log row per Entity.

    Gate rejection and an unknown or invisible name raise before execution and
    write no access log. The result echoes the referenced entities and omits
    the submitted text.
    """

    prepared = _prepare_sql(sql, user)
    timeout_sec = int(entity_query_timeout_sec())
    cap = int(entity_query_max_rows())
    limit = cap if max_rows is None else min(cap, max(1, int(max_rows)))
    ttl_sec = max(CONTEXT_TTL_SEC, timeout_sec + 30)
    token = _sign(prepared, user, request_id or "", ttl_sec)
    with open_sql_access(
        prepared.decisions,
        user,
        pat_id=pat_id,
        request_id=request_id,
        submitted_sql=prepared.submitted_sql,
    ) as session:
        try:
            presented = _execute(prepared, token, limit, timeout_sec)
        except AppError as exc:
            if exc.code in _SKIP_AUDIT:
                session.suppress_log()
            else:
                session.fail(exc.code)
            raise
        except Exception as exc:
            mapped = _map_execution_error(exc, prepared)
            if mapped is None or mapped.code in _SKIP_AUDIT:
                session.suppress_log()
                if mapped is None:
                    raise
            else:
                session.fail(mapped.code)
            raise mapped from exc
        session.row_count = presented["row_count"]
        return presented


def _prepare_sql(sql: str, user: UserRecord) -> _PreparedSql:
    """Gate, bind, and resolve read access for every referenced Entity.

    The first failure wins: a gate rejection, then an unknown or invisible
    name, then each referenced Entity in ``table_name`` order. This step never
    opens an entity connection and never writes an Entity Access Log record.
    """

    relations = _visible_relations(user)
    probed = _gate(sql, relations)
    decisions: list[DataAccess] = []
    varying: dict[str, frozenset[str]] = {}
    views: dict[str, str] = {}
    bound_relations = dict(relations)
    for table_name in sorted(probed.entities):
        access = decide_sql_read(table_name, user)
        decisions.append(access)
        varying[table_name] = frozenset(
            column.attr.name
            for column in access.outcome.columns
            if column.row_varying
        )
        # decide_sql_read raises unless the outcome has a shape and read relation.
        assert access.outcome.shape is not None
        views[access.outcome.shape.view_name] = table_name
        bound_relations[table_name] = access.target.read_relation
    bound = _gate(sql, bound_relations, varying)
    partial = tuple(
        sorted(
            (
                _PartialColumn(item.table_name, item.column)
                for item in bound.partial_columns
            ),
            key=lambda item: (item.table_name, item.column),
        )
    )
    return _PreparedSql(
        submitted_sql=sql,
        bound_sql=bound.bound_sql,
        entities=tuple(sorted(bound.entities)),
        partial_columns=partial,
        decisions=tuple(decisions),
        views=views,
        physical_names=_physical_names(decisions),
    )


def _partial_payload(prepared: _PreparedSql) -> list[dict[str, str]]:
    return [
        {"table_name": item.table_name, "column": item.column}
        for item in prepared.partial_columns
    ]


def _physical_names(decisions: list[DataAccess]) -> dict[str, str]:
    """Map physical table and head names to Entity ``table_name`` for error text."""
    found: dict[str, str] = {}
    for access in decisions:
        table_name = access.target.entity.table_name
        names = (
            access.target.physical_table,
            access.full.physical_table,
            access.head.physical,
        )
        for name in names:
            if isinstance(name, str) and name and name != table_name:
                found[name] = table_name
    return found


def _visible_relations(user: UserRecord) -> dict[str, str]:
    """Visible ``table_name`` values, including deprecated and not-serving ones.

    The placeholder relation is only for the probe bind. The bound statement
    uses each Entity's Profile View after the access decision.
    """

    entities = get_entity_store().list_all_entities()
    visible = readable_entity_ids(
        [entity.id for entity in entities],
        ReadScope(person=person_of(user), narrow=None),
    )
    return {
        entity.table_name: _PLACEHOLDER
        for entity in entities
        if entity.id in visible
    }


def _gate(
    sql: str,
    relations: dict[str, str],
    varying: dict[str, frozenset[str]] | None = None,
):
    try:
        return bind_entity_sql(
            sql, relations=relations, row_varying_columns=varying
        )
    except GateSqlNotFound as exc:
        raise EntityNotFound(
            f"Business Entity with table_name '{exc.name}' was not found"
        ) from exc
    except GateSqlError as exc:
        raise EntitySqlInvalid(exc.message) from exc


def _rewrite_sql_message(
    message: str,
    views: Mapping[str, str],
    *,
    physical: Mapping[str, str] | None = None,
) -> str:
    """Replace known relation identifiers with Entity ``table_name`` values.

    ``views`` maps a bare Profile View name to the Entity ``table_name``.
    ``physical`` maps a bare physical table name the same way. Quoted, bare,
    and schema-qualified forms are replaced. A single leading underscore is
    the PostgreSQL array-type prefix and is kept.
    """

    pairs = [(name, table) for name, table in views.items()]
    if physical:
        pairs.extend((name, table) for name, table in physical.items())
    pairs.sort(key=lambda item: (-len(item[0]), item[0]))
    rewritten = message
    for identifier, table_name in pairs:
        if not identifier or identifier == table_name:
            continue
        rewritten = _replace_identifier(rewritten, identifier, table_name)
    return rewritten


def _replace_identifier(message: str, identifier: str, table_name: str) -> str:
    escaped = re.escape(identifier)
    # Optional "_" is pg_type's array prefix (_viewname). It is not part of the
    # identifier, so a longer name such as name9 or x_name still does not match.
    array_prefix = r"(?P<array>_)?"
    patterns = (
        rf'"(?:[^"]*)"\s*\.\s*"{array_prefix}{escaped}"',
        rf'\b{_IDENT}\s*\.\s*"{array_prefix}{escaped}"',
        rf'"(?:[^"]*)"\s*\.\s*{array_prefix}{escaped}\b',
        rf"\b{_IDENT}\s*\.\s*{array_prefix}{escaped}\b",
        rf'"{array_prefix}{escaped}"',
        rf"\b{array_prefix}{escaped}\b",
    )

    def _replacement(match: re.Match[str]) -> str:
        return (match.group("array") or "") + table_name

    rewritten = message
    for pattern in patterns:
        rewritten = re.sub(pattern, _replacement, rewritten)
    return rewritten


def _sign(
    prepared: _PreparedSql,
    user: UserRecord,
    request_id: str,
    ttl_sec: int,
) -> str:
    person = prepared.decisions[0].person if prepared.decisions else person_of(user)
    policies = [(access.policy, access.compiled) for access in prepared.decisions]
    return sign_read_contexts(
        policies,
        ReadScope(person=person, narrow=None),
        action="read",
        request_id=request_id,
        ttl_sec=ttl_sec,
    )


def _execute(
    prepared: _PreparedSql,
    token: str,
    limit: int,
    timeout_sec: int,
) -> dict[str, Any]:
    engine = get_entity_reader_engine()
    try:
        sa_conn = engine.connect()
    except PoolTimeoutError as exc:
        raise map_platform_db_error(exc) from exc
    try:
        raw = _driver(sa_conn)
        if not bind_admission_cancel(_cancel_reader(raw)):
            raise EntitySqlCancelled()
        return _query(sa_conn, prepared, token, limit, timeout_sec)
    finally:
        sa_conn.close()


def _query(
    sa_conn: Any,
    prepared: _PreparedSql,
    token: str,
    limit: int,
    timeout_sec: int,
) -> dict[str, Any]:
    transaction = None
    body_error: BaseException | None = None
    try:
        transaction = sa_conn.begin()
        sa_conn.exec_driver_sql("SET TRANSACTION READ ONLY")
        sa_conn.exec_driver_sql(
            "SELECT set_config('app.ctx', %s, true)",
            (token,),
        )
        timeout_ms = int(timeout_sec) * 1000
        sa_conn.exec_driver_sql(f"SET LOCAL statement_timeout = {timeout_ms}")
        raw = _driver(sa_conn)
        description, fetched = _execute_prepared_sql(raw, prepared, limit=limit)
        type_names = _load_type_names(raw, description)
        columns, rows, truncated = _present(
            description, fetched, type_names, prepared, limit
        )
        body: dict[str, Any] = {
            "columns": columns,
            "rows": rows,
            "row_count": len(rows),
            "truncated": truncated,
            "max_rows": limit,
            "entities": list(prepared.entities),
        }
        partial = _partial_payload(prepared)
        if partial:
            body["partial_columns"] = partial
        return body
    except Exception as exc:
        body_error = exc
        raise
    finally:
        clear_admission_cancel()
        if transaction is not None:
            try:
                transaction.rollback()
            except Exception:
                if body_error is None:
                    raise


def _cancel_reader(raw: Any) -> Callable[[], None]:
    """psycopg ``Connection.cancel`` issues ``PQcancel`` from another thread."""
    cancel = getattr(raw, "cancel", None)
    if not callable(cancel):
        raise RuntimeError("reader connection has no cancel")
    return cancel


def _execute_prepared_sql(
    raw: Any,
    prepared: _PreparedSql,
    *,
    limit: int,
) -> tuple[Any, list[Any]]:
    """Run the bound statement under the limit.

    The signed context is already installed on this transaction. The wrapper
    is one extended-protocol statement, so a literal ``%`` in the submitted
    SQL is not a client placeholder.
    """

    bounded = f"SELECT * FROM ({prepared.bound_sql}) AS _q LIMIT {int(limit) + 1}"
    with raw.cursor() as cursor:
        # ``Cursor.execute(sql)`` with no parameters uses the simple query
        # protocol (``PQsendQuery``), which runs every statement in the string.
        # ``binary=True`` keeps parameters unset (so ``%`` stays literal) and
        # selects ``PQsendQueryParams``, which rejects a second statement. The
        # psycopg cursor is slotted, so ``_execute_send`` cannot be replaced.
        cursor.execute(bounded, binary=True)
        description = cursor.description
        fetched = cursor.fetchall() if description else []
    return description, list(fetched)


def _driver(sa_conn: Any) -> Any:
    fairy = sa_conn.connection
    raw = getattr(fairy, "driver_connection", None)
    if raw is None:
        raw = getattr(fairy, "dbapi_connection", None)
    if raw is None:
        raise RuntimeError("reader connection has no driver")
    return raw


def _load_type_names(raw: Any, description: Any) -> dict[int, str]:
    if not description:
        return {}
    known: dict[int, str] = {}
    missing: list[int] = []
    for col in description:
        oid = _column_oid(col)
        if not oid:
            continue
        typname = getattr(col, "typname", None)
        if isinstance(typname, str) and typname:
            known[oid] = typname
        elif oid not in known and oid not in missing:
            missing.append(oid)
    if not missing:
        return known
    with raw.cursor() as meta:
        meta.execute(
            "SELECT oid, typname FROM pg_catalog.pg_type WHERE oid = ANY(%s)",
            (missing,),
        )
        found = meta.fetchall()
    known.update({int(oid): str(typname) for oid, typname in found})
    return known


def _present(
    description: Any,
    fetched: Any,
    type_names: dict[int, str],
    prepared: _PreparedSql,
    limit: int,
) -> tuple[list[dict[str, str]], list[list[Any]], bool]:
    columns: list[dict[str, str]] = []
    raw_types: list[str] = []
    for column in description or []:
        oid = _column_oid(column)
        raw_type = type_names.get(oid or -1, "unknown")
        shown = _rewrite_sql_message(
            raw_type, prepared.views, physical=prepared.physical_names
        )
        columns.append({"name": _column_name(column), "type": shown})
        raw_types.append(raw_type)
    truncated = len(fetched) > limit
    rows: list[list[Any]] = []
    for fetched_row in list(fetched)[:limit]:
        rows.append(
            [
                encode_sql_value(value, raw_types[index])
                for index, value in enumerate(fetched_row)
            ]
        )
    return columns, rows, truncated


def _column_name(column: Any) -> str:
    name = getattr(column, "name", None)
    if name is None:
        name = column[0]
    return str(name)


def _column_oid(column: Any) -> int | None:
    code = getattr(column, "type_code", None)
    if code is None and not hasattr(column, "type_code"):
        try:
            code = column[1]
        except (TypeError, IndexError):
            return None
    if code is None:
        return None
    return int(code)


def _map_execution_error(exc: BaseException, prepared: _PreparedSql) -> Any:
    if _is_timeout(exc):
        if admission_cancel_fired():
            return EntitySqlCancelled()
        return EntitySqlTimeout()
    mapped = map_platform_db_error(exc)
    if mapped is not None:
        return mapped
    state = _sqlstate(exc)
    if state or _looks_like_database_error(exc):
        primary = _rewrite_sql_message(
            _primary_message(exc),
            prepared.views,
            physical=prepared.physical_names,
        )
        if state:
            primary = f"{primary} (SQLSTATE {state})"
        return EntitySqlFailed(primary, sqlstate=state)
    return None


def _is_timeout(exc: BaseException) -> bool:
    if _sqlstate(exc) == "57014":
        return True
    for item in _chain(exc):
        if type(item).__name__ in _TIMEOUT_TYPE_NAMES:
            return True
    return False


def _looks_like_database_error(exc: BaseException) -> bool:
    for item in _chain(exc):
        module = type(item).__module__
        if module.startswith("psycopg") or module.startswith("sqlalchemy.exc"):
            if type(item).__name__ in {"TimeoutError", "PoolTimeoutError"}:
                continue
            if module.startswith("psycopg") or type(item).__name__ in {
                "DBAPIError",
                "OperationalError",
                "ProgrammingError",
                "DataError",
                "IntegrityError",
                "InternalError",
                "DatabaseError",
            }:
                return True
    return False


def _sqlstate(exc: BaseException) -> str | None:
    for item in _chain(exc):
        code = getattr(item, "sqlstate", None) or getattr(item, "pgcode", None)
        if isinstance(code, str) and code:
            return code
    return None


def _primary_message(exc: BaseException) -> str:
    for item in _chain(exc):
        diag = getattr(item, "diag", None)
        primary = getattr(diag, "message_primary", None) if diag is not None else None
        if isinstance(primary, str) and primary.strip():
            return primary
    return "Entity SQL execution failed"


def _chain(exc: BaseException) -> list[BaseException]:
    seen: set[int] = set()
    out: list[BaseException] = []
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        out.append(current)
        orig = getattr(current, "orig", None)
        if isinstance(orig, BaseException) and id(orig) not in seen:
            seen.add(id(orig))
            out.append(orig)
        current = current.__cause__ or current.__context__
    return out


def _validate_sql(principal: Principal, arguments: Mapping[str, Any]) -> dict[str, Any]:
    return validate_entity_sql(arguments["sql"], principal.user)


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
