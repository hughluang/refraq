"""Single-target transactions for projected, bounded row chunks."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Iterable
from contextlib import closing, contextmanager
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

import oracledb
from sqlalchemy import text

from backend.metadata.connectors.base import statement_rowcount
from backend.metadata.connectors.write_schema import (
    Target,
    WriteError,
    check_names,
    creation_columns,
    identifier,
)


_CONSTRAINT_CODES = {
    "postgresql": {"23505", "23503", "23502", "23514"},
    "oracle": {"1", "2291", "2292"},
    "mysql": {"1062"},
    "mssql": {"2627", "2601", "547"},
}


@dataclass(frozen=True)
class WriteBatch:
    columns: list[dict[str, Any]]
    count: int
    chunks: Iterable[list[tuple[Any, ...]]]


@contextmanager
def operation_budget(conn, engine, pulse):
    raw = conn.connection.driver_connection
    previous = raw._conn.query_timeout if engine == "mssql" else None

    def check():
        ms = pulse()
        if engine == "oracle":
            raw.call_timeout = ms
        elif engine == "mssql":
            raw._conn.query_timeout = max(1, (ms + 999) // 1000)
        elif engine == "mysql":
            raw._read_timeout = raw._write_timeout = ms / 1000
        return ms

    try:
        ms = check()
        if engine == "postgresql":
            conn.exec_driver_sql(f"SET LOCAL statement_timeout = {int(ms)}")
        elif engine == "mysql":
            conn.exec_driver_sql(
                "SET SESSION sql_mode = CONCAT_WS(',', NULLIF(@@sql_mode,''), 'STRICT_ALL_TABLES')"
            )
            conn.exec_driver_sql(
                f"SET SESSION innodb_lock_wait_timeout = {max(1, ms // 1000)}"
            )
        elif engine == "mssql":
            conn.exec_driver_sql(f"SET LOCK_TIMEOUT {int(ms)}")
        yield check
    finally:
        if previous is not None:
            raw._conn.query_timeout = previous


def _literal(conn, sql):
    return conn.exec_driver_sql(sql, execution_options={"no_parameters": True})


def _lock(conn, target, timeout_ms):
    sql = target.sql
    if target.engine == "mysql":
        # The dedicated connection is disposed on exit, releasing this session lock.
        key = hashlib.sha256(sql.casefold().encode()).hexdigest()
        if conn.execute(text("SELECT GET_LOCK(:key,0)"), {"key": key}).scalar() != 1:
            raise WriteError("LOCK", "Another writer holds the target lock.")
    elif target.engine == "mssql":
        conn.exec_driver_sql("SET LOCK_TIMEOUT 0")
        _literal(conn, f"SELECT TOP (1) 1 FROM {sql} WITH (TABLOCKX,HOLDLOCK)").close()
        conn.exec_driver_sql(f"SET LOCK_TIMEOUT {int(timeout_ms)}")
    else:
        mode = "SHARE ROW EXCLUSIVE" if target.engine == "postgresql" else "EXCLUSIVE"
        _literal(conn, f"LOCK TABLE {sql} IN {mode} MODE NOWAIT")


def _create(conn, target, batch, primary_key):
    definitions = [
        identifier(target.engine, c["name"])
        + " "
        + c["type"]
        + ("" if c["nullable"] else " NOT NULL")
        for c in creation_columns(target.engine, batch.columns, primary_key)
    ]
    if primary_key:
        keys = ", ".join(identifier(target.engine, name) for name in primary_key)
        definitions.append(f"PRIMARY KEY ({keys})")
    tail = " ENGINE=InnoDB" if target.engine == "mysql" else ""
    try:
        _literal(conn, f"CREATE TABLE {target.sql} ({', '.join(definitions)}){tail}")
    except Exception as exc:
        # Only a concurrent create permits a fresh inspection.
        if _driver_code(exc) not in {"42P07", "1050", "2714", "955"}:
            raise
        conn.rollback()
        return False
    return True


def _driver_code(exc):
    raw = getattr(exc, "orig", exc)
    first = raw.args[0] if raw.args else None
    return str(getattr(raw, "sqlstate", None) or getattr(first, "code", first) or "")


def _validate(schema, names, mode):
    cols = {c["name"]: c for c in schema["columns"]}
    for name in names:
        if name not in cols or cols[name]["generated"]:
            raise WriteError(
                "COLUMN", "Missing or generated target column.", column=name
            )
    supplied = set(names)
    if mode == "append" and not any(
        supplied.issuperset(k) for k in schema["unique_keys"]
    ):
        raise WriteError(
            "KEY", "Append requires a complete non-null primary or unique key."
        )
    for name, c in cols.items():
        if name not in supplied and not (
            c["nullable"] or c["defaulted"] or c["generated"]
        ):
            raise WriteError(
                "COLUMN", "Required target column was omitted.", column=name
            )
    return [cols[n]["type"].upper() for n in names]


def _value(value, source, native, engine):
    if value is None:
        return None
    if isinstance(value, (dict, list)) or source.get("normalized_type") == "json":
        return json.dumps(
            value, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        )
    shape = re.fullmatch(r"(?:NUMERIC|DECIMAL|NUMBER)\((\d+),\s*(\d+)\)", native)
    if shape and not isinstance(value, bool):
        try:
            number = Decimal(str(value))
        except InvalidOperation:
            raise WriteError(
                "TYPE", "Invalid numeric value.", column=source["name"]
            ) from None
        precision, scale = map(int, shape.groups())
        parts = number.as_tuple()
        keep = len(parts.digits) + parts.exponent + scale if number.is_finite() else 0
        if (
            not number.is_finite()
            or (number and number.adjusted() >= precision - scale)
            or any(parts.digits[max(0, keep) :])
        ):
            raise WriteError(
                "TYPE", "Numeric precision would be lost.", column=source["name"]
            )
    if engine == "oracle" and isinstance(value, bool):
        return int(value)
    if (
        getattr(value, "tzinfo", None) is not None
        and "WITH TIME ZONE" not in native
        and "DATETIMEOFFSET" not in native
    ):
        raise WriteError(
            "TYPE", "Target cannot preserve a time zone.", column=source["name"]
        )
    return value


def _load(conn, target, batch, types, check) -> int | None:
    engine = target.engine
    cols = ", ".join(identifier(target.engine, c["name"]) for c in batch.columns)
    raw = conn.connection.driver_connection
    count = 0
    confirmed = True

    def check_accepted(cursor, expected):
        nonlocal confirmed
        accepted = statement_rowcount(cursor)
        if accepted is None:
            confirmed = False
        elif accepted != expected:
            raise WriteError("INCOMPLETE", "The target did not accept all rows.")

    def rows():
        nonlocal count
        for chunk in batch.chunks:
            check()
            count += len(chunk)
            yield [
                tuple(
                    _value(v, c, t, engine)
                    for v, c, t in zip(row, batch.columns, types, strict=True)
                )
                for row in chunk
            ]

    with closing(raw.cursor()) as cursor:
        if engine == "postgresql":
            with cursor.copy(f"COPY {target.sql} ({cols}) FROM STDIN") as copy:
                for chunk in rows():
                    for row in chunk:
                        copy.write_row(row)
            check_accepted(cursor, count)
        else:
            prefix = f"INSERT INTO {target.sql} ({cols})"
            if engine == "oracle":
                bindings = {
                    "CLOB": oracledb.DB_TYPE_CLOB,
                    "BLOB": oracledb.DB_TYPE_BLOB,
                    "NUMBER": oracledb.DB_TYPE_NUMBER,
                    "TIMESTAMP": oracledb.DB_TYPE_TIMESTAMP,
                    "TIMESTAMP WITH TIME ZONE": oracledb.DB_TYPE_TIMESTAMP_TZ,
                    "DATE": oracledb.DB_TYPE_DATE,
                    "BINARY_DOUBLE": oracledb.DB_TYPE_BINARY_DOUBLE,
                }
                cursor.setinputsizes(
                    *(bindings.get(re.sub(r"\([^)]*\)", "", t)) for t in types)
                )
                marks = ", ".join(f":{i + 1}" for i in range(len(types)))
            else:
                prefix = prefix.replace("%", "%%")
                marks = ", ".join(["%s"] * len(types))
            for chunk in rows():
                cursor.executemany(f"{prefix} VALUES ({marks})", chunk)
                check_accepted(cursor, len(chunk))
    if count != batch.count:
        raise WriteError("INCOMPLETE", "The dataset row count changed during transfer.")
    return count if confirmed else None


def write_table(
    conn,
    target: Target,
    batch: WriteBatch,
    *,
    mode: str,
    create: bool,
    primary_key: list[str],
    allow_empty: bool,
    pulse: Callable[[], int],
):
    names = [c["name"] for c in batch.columns]
    check_names(target.engine, names)
    if mode not in ("append", "replace") or (batch.count and not names):
        raise WriteError("CONFIG", "Invalid mode or no columns selected.")
    if batch.count == 0:
        if mode == "replace" and not allow_empty:
            raise WriteError("EMPTY", "Empty replacement is disabled.")
        if any(batch.chunks):
            raise WriteError("INCOMPLETE", "A declared empty dataset contains rows.")
        if mode == "append":
            return dict(inserted=0, deleted=0, table_created=False)
    phase = "inspect"
    created = False
    try:
        with operation_budget(conn, target.engine, pulse) as check:
            if not target.exists(conn):
                if not create:
                    raise WriteError("MISSING", "Target table does not exist.")
                if mode == "append" and not primary_key:
                    raise WriteError("KEY", "Append creation requires a primary key.")
                phase = "create"
                check()
                created = _create(conn, target, batch, primary_key)
            phase = "lock"
            remaining = check()
            if target.engine == "postgresql":
                conn.exec_driver_sql(f"SET LOCAL statement_timeout = {remaining}")
            _lock(conn, target, remaining)
            phase = "inspect"
            schema = target.inspect(conn)
            if schema is None:
                raise WriteError("MISSING", "Target table disappeared.")
            types = _validate(schema, names, mode) if names else []
            phase = "delete"
            check()
            deleted = 0
            if mode == "replace" and not created:
                deleted = statement_rowcount(
                    _literal(conn, f"DELETE FROM {target.sql}")
                )
            phase = "insert"
            inserted = _load(conn, target, batch, types, check) if batch.count else 0
            check()
            phase = "commit"
            conn.commit()
            return dict(inserted=inserted, deleted=deleted, table_created=created)
    except Exception as exc:
        code = _driver_code(exc)
        try:
            conn.rollback()
        except Exception:
            conn.invalidate()
        if isinstance(exc, WriteError):
            exc.context.setdefault("phase", phase)
            raise
        if code in _CONSTRAINT_CODES[target.engine]:
            raise WriteError(
                "CONSTRAINT", "Target constraint rejected the write.", phase=phase
            ) from None
        if phase == "commit":
            raise WriteError(
                "COMMIT_UNKNOWN",
                "Commit acknowledgement lost. Verify target keys before replay.",
                phase=phase,
            ) from None
        raise WriteError(
            phase.upper(), f"Target operation failed during {phase}.", phase=phase
        ) from None
