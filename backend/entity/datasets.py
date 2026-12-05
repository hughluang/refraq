"""Run-scoped dataset tables in the entity database.

Channel reaches these tables only through this module. The tables live in
schema ``channel_dataset``, not ``entity_data``, and are not wrapped in
row-level security.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Iterable, Iterator, Sequence
from typing import Any

from sqlalchemy import text
from sqlglot import exp, parse
from sqlglot.errors import SqlglotError

from backend.entity.data.sql import set_write_timeouts
from backend.entity.ddl import (
    CHANNEL_DATASET_SCHEMA,
    ENTITY_DATA_SCHEMA,
    ident,
    qualified_table,
)
from backend.entity.entity_db import get_entity_engine

__all__ = [
    "CHANNEL_DATASET_SCHEMA",
    "ORD_COLUMN",
    "analyze_on",
    "any_row_exists",
    "append_chunks",
    "append_from_dataset",
    "column_types",
    "copy_chunks",
    "copy_rows_on",
    "create_empty_table",
    "create_net_stage_on",
    "create_table_from_query",
    "create_table_on",
    "drop_relation",
    "drop_relation_on",
    "iter_dataset_chunks",
    "list_dataset_relations",
    "net_stage_relation",
    "physical_relation",
    "read_keyset_page",
    "relation_size_on",
    "stream_query_rows",
]

ORD_COLUMN = "_ord"
_IDENT_MAX_BYTES = 63
_RELATION_RE = re.compile(r'^"channel_dataset"\."(ds_[A-Za-z_][A-Za-z0-9_]*)"$')
_PHYSICAL_TYPE_RE = re.compile(
    r"^(?:text|bigint|double precision|boolean|date|interval|bytea|jsonb|"
    r"numeric(?:\(\d+(?:,\d+)?\))?|"
    r"timestamp(?:\([0-6]\))? (?:with|without) time zone|"
    r"time(?:\([0-6]\))? (?:with|without) time zone)$"
)


def physical_relation(dataset_id: str) -> str:
    """Qualified name ``"channel_dataset"."ds_<id>"``.

    ``dataset_id`` must be an identifier. The table name must fit PostgreSQL's
    63-byte identifier limit. Callers store this string; they do not read it
    from a dataset reference.
    """
    ident(dataset_id)
    table = f"ds_{dataset_id}"
    if len(table.encode("utf-8")) > _IDENT_MAX_BYTES:
        raise ValueError("dataset table name exceeds 63 bytes")
    return qualified_table(CHANNEL_DATASET_SCHEMA, table)


def create_table_from_query(relation: str, query: str) -> tuple[int, int]:
    """CTAS an UNLOGGED table with ``_ord`` as primary key. Returns row count and size.

    The query runs with ``search_path`` set to ``entity_data`` for that transaction.
    The table name stays schema-qualified. Capacity is not checked here.
    """
    _require_relation(relation)
    body = _one_select(query)
    ordinal = ident(ORD_COLUMN)
    # The body sits on its own line so a trailing `--` comment cannot swallow the wrapper.
    create_sql = (
        f"CREATE UNLOGGED TABLE {relation} AS "
        f"SELECT row_number() OVER () AS {ordinal}, q.* FROM (\n{body}\n) AS q"
    )
    with get_entity_engine().begin() as conn:
        conn.execute(
            text("SELECT set_config('search_path', :path, true)"),
            {"path": ENTITY_DATA_SCHEMA},
        )
        result = conn.exec_driver_sql(create_sql)
        row_count = int(result.rowcount)
        conn.exec_driver_sql(f"ALTER TABLE {relation} ADD PRIMARY KEY ({ordinal})")
        conn.exec_driver_sql(f"ANALYZE {relation}")
        size = _relation_size(conn, relation)
    return row_count, int(size)


def create_empty_table(relation: str) -> tuple[int, int]:
    """Create an empty UNLOGGED dataset table with only ``_ord``."""
    _require_relation(relation)
    ordinal = ident(ORD_COLUMN)
    with get_entity_engine().begin() as conn:
        conn.exec_driver_sql(
            f"CREATE UNLOGGED TABLE {relation} ({ordinal} bigint PRIMARY KEY)"
        )
        size = _relation_size(conn, relation)
    return 0, int(size)


# Same trigger as PostgreSQL's default autovacuum analyze threshold.
_ANALYZE_BASE_ROWS = 50
_ANALYZE_SCALE = 0.1


def append_from_dataset(
    target_relation: str,
    source_relation: str,
    *,
    on_size: Callable[[int], None] | None = None,
) -> tuple[int, int]:
    """Append all rows from ``source_relation`` into ``target_relation``."""
    _require_relation(target_relation)
    _require_relation(source_relation)
    ordinal = ident(ORD_COLUMN)
    with get_entity_engine().begin() as conn:
        source_cols = _column_types_on(conn, source_relation)
        if not source_cols:
            return _max_ord_on(conn, target_relation, ordinal), _relation_size(
                conn, target_relation
            )
        target_cols = _column_types_on(conn, target_relation)
        if not target_cols:
            for col in source_cols:
                conn.exec_driver_sql(
                    f"ALTER TABLE {target_relation} ADD COLUMN {ident(col['name'])} {col['type']}"
                )
        elif [
            (col["name"], col["type"]) for col in target_cols
        ] != [(col["name"], col["type"]) for col in source_cols]:
            raise ValueError("Buffer column schema does not match appended dataset")
        base_ord = _max_ord_on(conn, target_relation, ordinal)
        col_sql = ", ".join(ident(col["name"]) for col in source_cols)
        result = conn.execute(
            text(
                f"INSERT INTO {target_relation} ({ordinal}, {col_sql}) "
                f"SELECT :base + row_number() OVER (ORDER BY {ordinal}), {col_sql} "
                f"FROM {source_relation} ORDER BY {ordinal}"
            ),
            {"base": base_ord},
        )
        inserted = int(result.rowcount)
        total = base_ord + inserted
        if on_size is not None:
            on_size(_relation_size(conn, target_relation))
        if inserted > 0:
            _analyze_if_grown(conn, target_relation, total)
        size = _relation_size(conn, target_relation)
    return total, int(size)


def append_chunks(
    relation: str,
    columns: Sequence[tuple[str, str]],
    chunks: Iterable[Sequence[Sequence[Any]]],
    on_chunk_size: Callable[[int], None] | None = None,
) -> tuple[int, int]:
    """Append COPY chunks into an existing ``channel_dataset`` table."""
    _require_relation(relation)
    if not columns:
        raise ValueError("dataset table needs at least one column")
    ordinal = ident(ORD_COLUMN)
    names: list[str] = []
    for name, pg_type in columns:
        ident(name)
        if _PHYSICAL_TYPE_RE.fullmatch(pg_type) is None:
            raise ValueError(f"unsupported dataset column type: {pg_type}")
        names.append(name)
    copy_columns = ", ".join([ordinal, *[ident(name) for name in names]])
    with get_entity_engine().begin() as conn:
        target_cols = _column_types_on(conn, relation)
        if not target_cols:
            for name, pg_type in columns:
                conn.exec_driver_sql(
                    f"ALTER TABLE {relation} ADD COLUMN {ident(name)} {pg_type}"
                )
        elif [
            (col["name"], col["type"]) for col in target_cols
        ] != [(name, pg_type) for name, pg_type in columns]:
            raise ValueError("Buffer column schema does not match appended rows")
        base_ord = _max_ord_on(conn, relation, ordinal)
        raw = conn.connection.driver_connection
        appended = 0
        for chunk in chunks:
            rows = list(chunk)
            if rows:
                with raw.cursor() as cursor:
                    with cursor.copy(
                        f"COPY {relation} ({copy_columns}) FROM STDIN"
                    ) as copy:
                        for offset, row in enumerate(rows, start=base_ord + appended + 1):
                            copy.write_row((offset, *row))
                appended += len(rows)
            if on_chunk_size is not None:
                on_chunk_size(_relation_size(conn, relation))
        total = base_ord + appended
        if appended > 0:
            _analyze_if_grown(conn, relation, total)
        size = _relation_size(conn, relation)
    return total, int(size)


def _column_types_on(conn: Any, relation: str) -> list[dict[str, str]]:
    statement = text(
        """
        SELECT a.attname AS name, format_type(a.atttypid, a.atttypmod) AS type
        FROM pg_attribute AS a
        WHERE a.attrelid = cast(:relation AS regclass)
          AND a.attnum > 0
          AND NOT a.attisdropped
          AND a.attname <> :ordinal
        ORDER BY a.attnum
        """
    )
    rows = conn.execute(
        statement, {"relation": relation, "ordinal": ORD_COLUMN}
    ).mappings()
    return [{"name": str(row["name"]), "type": str(row["type"])} for row in rows]


def _max_ord_on(conn: Any, relation: str, ordinal: str) -> int:
    return int(
        conn.execute(
            text(f"SELECT COALESCE(MAX({ordinal}), 0) FROM {relation}")
        ).scalar_one()
    )


def _analyze_if_grown(conn: Any, relation: str, total: int) -> None:
    analyzed = float(
        conn.execute(
            text("SELECT reltuples FROM pg_class WHERE oid = cast(:relation AS regclass)"),
            {"relation": relation},
        ).scalar_one()
    )
    if analyzed < 0 or total - analyzed > _ANALYZE_BASE_ROWS + _ANALYZE_SCALE * analyzed:
        conn.exec_driver_sql(f"ANALYZE {relation}")


def create_table_on(
    conn: Any, relation: str, columns: Sequence[tuple[str, str]]
) -> str:
    """Create an UNLOGGED dataset table on ``conn`` and return its quoted column list."""
    _require_relation(relation)
    if not columns:
        raise ValueError("dataset table needs at least one column")
    ordinal = ident(ORD_COLUMN)
    definitions = [f"{ordinal} bigint PRIMARY KEY"]
    names: list[str] = []
    for name, pg_type in columns:
        ident(name)
        if _PHYSICAL_TYPE_RE.fullmatch(pg_type) is None:
            raise ValueError(f"unsupported dataset column type: {pg_type}")
        definitions.append(f"{ident(name)} {pg_type}")
        names.append(name)
    conn.exec_driver_sql(
        f"CREATE UNLOGGED TABLE {relation} ({', '.join(definitions)})"
    )
    return ", ".join([ordinal, *[ident(name) for name in names]])


def copy_rows_on(
    conn: Any,
    relation: str,
    copy_columns: str,
    rows: Sequence[Sequence[Any]],
    *,
    start_ord: int,
) -> None:
    """COPY one non-empty batch of rows into ``relation`` on ``conn``."""
    if not rows:
        return
    raw = conn.connection.driver_connection
    with raw.cursor() as cursor:
        with cursor.copy(
            f"COPY {relation} ({copy_columns}) FROM STDIN"
        ) as copy:
            for offset, row in enumerate(rows, start=start_ord):
                copy.write_row((offset, *row))


def relation_size_on(conn: Any, relation: str) -> int:
    """Total relation size in bytes on ``conn``."""
    _require_relation(relation)
    return _relation_size(conn, relation)


def analyze_on(conn: Any, relation: str) -> None:
    """Run ``ANALYZE`` on ``relation``."""
    _require_relation(relation)
    conn.exec_driver_sql(f"ANALYZE {relation}")


def net_stage_relation(relation: str) -> str:
    """Return the companion ``UNLOGGED`` stage table name for ``shape='net'``."""
    _require_relation(relation)
    match = _RELATION_RE.match(relation)
    assert match is not None
    base = match.group(1)
    candidate = f"{base}__net"
    if len(candidate.encode("utf-8")) > _IDENT_MAX_BYTES:
        candidate = f"{base[:58]}__net"
    return qualified_table(CHANNEL_DATASET_SCHEMA, candidate)


def create_net_stage_on(conn: Any, stage_relation: str) -> None:
    """Create the ``UNLOGGED`` semigroup stage table on ``conn``."""
    _require_relation(stage_relation)
    conn.exec_driver_sql(
        f"CREATE UNLOGGED TABLE {stage_relation} ("
        "physical_table text NOT NULL, "
        "identity_kind text NOT NULL, "
        "identity_key text NOT NULL, "
        "first_ord bigint NOT NULL, "
        "first_op text NOT NULL, "
        "first_seq bigint NOT NULL, "
        "first_before jsonb, "
        "last_op text NOT NULL, "
        "last_seq bigint NOT NULL, "
        "occurred_at text NOT NULL, "
        "source text, "
        "subject text, "
        "version_id text NOT NULL, "
        "version_number bigint NOT NULL, "
        "row_id bigint, "
        "business_key jsonb, "
        "last_after jsonb, "
        "PRIMARY KEY (physical_table, identity_kind, identity_key)"
        ")"
    )


def drop_relation_on(conn: Any, relation: str) -> None:
    """Drop ``relation`` if it exists on ``conn``."""
    _require_relation(relation)
    conn.exec_driver_sql(f"DROP TABLE IF EXISTS {relation}")


def copy_chunks(
    relation: str,
    columns: Sequence[tuple[str, str]],
    chunks: Iterable[Sequence[Sequence[Any]]],
    on_chunk_size: Callable[[int], None] | None = None,
) -> tuple[int, int]:
    """Create an UNLOGGED table and COPY each chunk. Returns row count and size.

    ``on_chunk_size`` receives ``pg_total_relation_size`` after every chunk. If it
    raises, the transaction rolls back and the table is gone.
    """
    with get_entity_engine().begin() as conn:
        copy_columns = create_table_on(conn, relation, columns)
        total = 0
        for chunk in chunks:
            rows = list(chunk)
            if rows:
                copy_rows_on(conn, relation, copy_columns, rows, start_ord=total + 1)
                total += len(rows)
            if on_chunk_size is not None:
                on_chunk_size(_relation_size(conn, relation))
        analyze_on(conn, relation)
        size = _relation_size(conn, relation)
    return total, size


def column_types(relation: str) -> list[dict[str, str]]:
    """Column name and PostgreSQL type, excluding ``_ord``, in table order."""
    _require_relation(relation)
    statement = text(
        """
        SELECT a.attname AS name, format_type(a.atttypid, a.atttypmod) AS type
        FROM pg_attribute AS a
        WHERE a.attrelid = cast(:relation AS regclass)
          AND a.attnum > 0
          AND NOT a.attisdropped
          AND a.attname <> :ordinal
        ORDER BY a.attnum
        """
    )
    with get_entity_engine().connect() as conn:
        rows = conn.execute(
            statement, {"relation": relation, "ordinal": ORD_COLUMN}
        ).mappings()
        return [{"name": str(row["name"]), "type": str(row["type"])} for row in rows]


def read_keyset_page(relation: str, *, after_ord: int, limit: int) -> list[dict[str, Any]]:
    """Rows with ``_ord`` greater than ``after_ord``, in ``_ord`` order."""
    _require_relation(relation)
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("limit must be a positive integer")
    if isinstance(after_ord, bool) or not isinstance(after_ord, int):
        raise ValueError("after_ord must be an integer")
    with get_entity_engine().connect() as conn:
        return _select_keyset_page(conn, relation, after_ord=after_ord, limit=limit)


def iter_dataset_chunks(
    relation: str,
    *,
    chunk_size: int,
    timeout_ms: int | None = None,
) -> Iterator[list[tuple[int, dict[str, Any]]]]:
    """Page ``relation`` by ``_ord`` on one read-only owner connection.

    The caller resolves the table name and the page size. This function does
    not read the dataset registry. The transaction is not the write transaction.
    One page is in memory at a time. ``timeout_ms`` is the write budget, applied
    after read-only is set so a long write does not drop this connection.
    """
    _require_relation(relation)
    if isinstance(chunk_size, bool) or not isinstance(chunk_size, int) or chunk_size < 1:
        raise ValueError("chunk_size must be a positive integer")
    conn = get_entity_engine().connect()
    transaction = conn.begin()
    try:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        if timeout_ms is not None:
            set_write_timeouts(conn, max(1, int(timeout_ms)))
        after = 0
        while True:
            page: list[tuple[int, dict[str, Any]]] = []
            for item in _select_keyset_page(conn, relation, after_ord=after, limit=chunk_size):
                order = int(item.pop(ORD_COLUMN))
                page.append((order, item))
            if not page:
                break
            yield page
            after = page[-1][0]
            if len(page) < chunk_size:
                break
        transaction.commit()
    finally:
        # A closed read must not hide the caller's error, including GeneratorExit
        # after the connection is already gone.
        if transaction.is_active:
            try:
                transaction.rollback()
            except Exception:  # noqa: BLE001
                pass
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


def _select_keyset_page(
    conn: Any, relation: str, *, after_ord: int, limit: int
) -> list[dict[str, Any]]:
    """Rows with ``_ord`` greater than ``after_ord``. The caller checked ``relation``."""
    ordinal = ident(ORD_COLUMN)
    statement = text(
        f"SELECT * FROM {relation} WHERE {ordinal} > :after ORDER BY {ordinal} LIMIT :limit"
    )
    rows = conn.execute(statement, {"after": after_ord, "limit": limit}).mappings()
    return [dict(row) for row in rows]


def any_row_exists(relation: str) -> bool:
    """Whether the table has any row. Uses EXISTS, not ``count(*)``."""
    _require_relation(relation)
    statement = text(f"SELECT EXISTS (SELECT 1 FROM {relation})")
    with get_entity_engine().connect() as conn:
        return bool(conn.execute(statement).scalar_one())


def drop_relation(relation: str) -> None:
    """Drop the dataset table if it is still there."""
    _require_relation(relation)
    with get_entity_engine().begin() as conn:
        conn.exec_driver_sql(f"DROP TABLE IF EXISTS {relation}")


def list_dataset_relations() -> list[str]:
    """Qualified names of ordinary ``ds_*`` tables in ``channel_dataset``.

    The underscore is literal. Tables in other schemas, and tables in this
    schema whose names do not start with ``ds_``, are not listed.
    """
    statement = text(
        """
        SELECT c.relname
        FROM pg_class AS c
        JOIN pg_namespace AS n ON n.oid = c.relnamespace
        WHERE n.nspname = :schema
          AND c.relkind = 'r'
          AND c.relname LIKE :prefix ESCAPE :escape
        ORDER BY c.relname
        """
    )
    with get_entity_engine().connect() as conn:
        names = conn.execute(
            statement,
            {"schema": CHANNEL_DATASET_SCHEMA, "prefix": r"ds\_%", "escape": "\\"},
        ).scalars()
        return [qualified_table(CHANNEL_DATASET_SCHEMA, str(name)) for name in names]


def _require_relation(relation: str) -> None:
    match = _RELATION_RE.match(relation)
    if match is None:
        raise ValueError("relation is not a dataset table")
    if len(match.group(1).encode("utf-8")) > _IDENT_MAX_BYTES:
        raise ValueError("dataset table name exceeds 63 bytes")


def _one_select(query: str) -> str:
    body = query.strip()
    while body.endswith(";"):
        body = body[:-1].strip()
    if not body:
        raise ValueError("dataset query must be one SELECT")
    try:
        statements = [
            item
            for item in parse(_without_driver_placeholders(body), read="postgres")
            if item is not None
        ]
    except SqlglotError as exc:
        raise ValueError("dataset query must be one SELECT") from exc
    if len(statements) != 1:
        raise ValueError("dataset query must be one SELECT")
    statement = statements[0]
    if statement.find(exp.Insert, exp.Update, exp.Delete, exp.Merge) is not None:
        raise ValueError("dataset query must be one SELECT")
    if not isinstance(statement, (exp.Query, exp.Values)):
        raise ValueError("dataset query must be one SELECT")
    return body


def _format_type_from_description(conn: Any, col: Any) -> str:
    fmt = str(
        conn.execute(
            text("SELECT format_type(:oid, -1)"),
            {"oid": int(col.type_code)},
        ).scalar_one()
    )
    precision = getattr(col, "precision", None)
    scale = getattr(col, "scale", None)
    if fmt == "numeric" and precision is not None:
        if scale is not None:
            return f"numeric({int(precision)},{int(scale)})"
        return f"numeric({int(precision)})"
    if precision is not None:
        for base in ("timestamp", "time"):
            if fmt.startswith(f"{base} "):
                return f"{base}({int(precision)}){fmt[len(base):]}"
    return fmt


def _without_driver_placeholders(sql: str) -> str:
    """Replace ``%s`` / ``%(name)s`` so a statement count can parse driver SQL."""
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


def stream_query_rows(
    query: str,
    *,
    chunk_size: int = 10_000,
    prepare: Callable[[Any], None] | None = None,
    params: Sequence[Any] | None = None,
) -> tuple[list[dict[str, str]], Iterator[list[tuple[Any, ...]]], Callable[[], None]]:
    """Run ``query`` and stream column metadata plus row chunks.

    Returns ``(columns, chunk_iterator, close_fn)``. Callers must invoke
    ``close_fn()`` to close the server cursor and the connection.

    A named server cursor keeps the result on the server and ``fetchmany``
    pulls one batch at a time. The cursor is closed before the transaction
    ends so PostgreSQL releases the portal.

    ``prepare`` may create a temporary table. PostgreSQL rejects
    ``CREATE TEMP TABLE`` after ``SET TRANSACTION READ ONLY``, so that
    transaction stays read-write and ``_one_select`` rejects writes in the
    statement text. Without ``prepare`` the transaction is read-only.
    """
    conn = get_entity_engine().connect()
    transaction = conn.begin()
    cursor: Any = None

    def _close_cursor() -> None:
        nonlocal cursor
        if cursor is None:
            return
        try:
            cursor.close()
        except Exception:  # noqa: BLE001
            pass
        cursor = None

    try:
        if prepare is not None:
            prepare(conn)
        else:
            conn.execute(text("SET TRANSACTION READ ONLY"))
        body = _one_select(query)
        wrapped_sql = f"SELECT q.* FROM (\n{body}\n) AS q"
        conn.execute(
            text("SELECT set_config('search_path', :path, true)"),
            {"path": ENTITY_DATA_SCHEMA},
        )
        raw = conn.connection.driver_connection
        cursor = raw.cursor(name=f"refraq_ds_{uuid.uuid4().hex[:16]}")
        if params is None:
            cursor.execute(wrapped_sql)
        else:
            cursor.execute(wrapped_sql, tuple(params))
        description = cursor.description or ()
        columns = [
            {
                "name": str(col.name),
                "type": _format_type_from_description(conn, col),
            }
            for col in description
        ]
        if any(col["name"] == ORD_COLUMN for col in columns):
            raise ValueError(f"dataset query cannot return reserved column {ORD_COLUMN}")

        def _iter() -> Iterator[list[tuple[Any, ...]]]:
            try:
                while True:
                    batch = cursor.fetchmany(chunk_size) if cursor is not None else None
                    if not batch:
                        break
                    yield [tuple(row) for row in batch]
            finally:
                _close_cursor()

        def _close() -> None:
            _close_cursor()
            if transaction.is_active:
                try:
                    transaction.commit()
                except Exception:  # noqa: BLE001
                    try:
                        transaction.rollback()
                    except Exception:  # noqa: BLE001
                        pass
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass

        return columns, _iter(), _close
    except Exception:
        _close_cursor()
        if transaction.is_active:
            try:
                transaction.rollback()
            except Exception:  # noqa: BLE001
                pass
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass
        raise


def _relation_size(conn: Any, relation: str) -> int:
    value = conn.execute(
        text("SELECT pg_total_relation_size(cast(:relation AS regclass))"),
        {"relation": relation},
    ).scalar_one()
    return int(value)
