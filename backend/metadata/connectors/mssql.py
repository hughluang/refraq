"""MSSQL structure connector via sys.* catalog views.

pymssql's query timeout is process-global (``dbsettime``). ``stream_statement``
sets that timeout for the fetch and restores the previous value afterward.
A long read does not change the session isolation level.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any
from urllib.parse import quote_plus

from sqlalchemy import create_engine, text

from backend.metadata.connectors.base import (
    CollectedStructure,
    CollectProgress,
    QueryColumn,
    QueryResult,
    SourceEndpoint,
    ChunkIterator,
    ConnectorError,
    StreamColumn,
    StreamedStatement,
    exec_author_sql,
    fetch_query_result,
    finish_statement,
    query_endpoint_error,
    release_stream,
    remaining_seconds,
)
from backend.metadata.connectors.structure_rows import (
    ColumnRow,
    DefinitionRow,
    ForeignKeyColumnRow,
    IndexColumnRow,
    KeyColumnRow,
    ObjectRow,
    StructureRows,
    assemble,
    require_catalog_scope,
    stream_mappings,
)

_OBJECT_TYPES = frozenset({"table", "view", "procedure", "function"})


class MssqlConnector:
    engine = "mssql"

    def test_connection(self, endpoint: SourceEndpoint) -> None:
        eng = self._engine(endpoint)
        try:
            with eng.connect() as conn:
                require_catalog_scope(
                    conn,
                    _SCOPE_SQL,
                    {"schema_filter": endpoint.schema_filter},
                    scope=endpoint.schema_filter,
                )
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ConnectorError("JOB_ENDPOINT_FAILED", str(exc)) from exc
        finally:
            eng.dispose()

    def run_readonly(
        self,
        endpoint: SourceEndpoint,
        sql: str,
        *,
        max_rows: int,
        timeout_sec: int,
    ) -> QueryResult:
        eng = self._engine(endpoint, timeout_sec=timeout_sec)
        try:
            with eng.connect() as conn:
                result = conn.execute(text(sql))
                cursor = getattr(result, "cursor", None)
                info = _mssql_query_columns(cursor) if cursor is not None else None
                return fetch_query_result(result, max_rows=max_rows, column_info=info)
        except Exception as exc:  # noqa: BLE001
            raise query_endpoint_error(exc) from exc
        finally:
            eng.dispose()

    def run_statement(
        self,
        endpoint: SourceEndpoint,
        sql: str,
        *,
        max_rows: int,
        timeout_sec: int,
        params: Sequence[Any] | None = None,
        autocommit: bool = False,
    ):
        eng = self._engine(endpoint, timeout_sec=timeout_sec, autocommit=autocommit)
        try:
            with eng.connect() as conn:
                result = exec_author_sql(conn, sql, params)
                return finish_statement(
                    conn, result, max_rows=max_rows, autocommit=autocommit
                )
        except Exception as exc:  # noqa: BLE001
            raise query_endpoint_error(exc) from exc
        finally:
            eng.dispose()

    def stream_statement(
        self,
        endpoint: SourceEndpoint,
        sql: str,
        *,
        chunk_rows: int,
        deadline: float,
    ) -> StreamedStatement:
        """Stream one read with ``fetchmany``. Isolation is left unchanged.

        The pymssql query timeout is process-global. It is set for this fetch
        and the previous value is restored when the stream closes.
        """
        eng = self._engine(endpoint)
        conn = eng.connect()
        raw = conn.connection.driver_connection
        previous = raw._conn.query_timeout
        data = None
        try:
            raw._conn.query_timeout = remaining_seconds(deadline)
            columns, data = _open_mssql_stream(raw, sql)
        except ConnectorError:
            _restore_mssql_timeout(raw, previous)
            release_stream(data, conn, eng)
            raise
        except Exception as exc:  # noqa: BLE001
            _restore_mssql_timeout(raw, previous)
            release_stream(data, conn, eng)
            raise query_endpoint_error(exc) from exc

        def pull() -> object:
            raw._conn.query_timeout = remaining_seconds(deadline)
            return data.fetchmany(chunk_rows)

        def cleanup() -> None:
            _restore_mssql_timeout(raw, previous)
            release_stream(data, conn, eng)

        return StreamedStatement(columns=columns, chunks=ChunkIterator(pull, cleanup))

    def collect_structure(
        self,
        endpoint: SourceEndpoint,
        progress: CollectProgress | None = None,
    ) -> CollectedStructure:
        eng = self._engine(endpoint)
        try:
            with eng.connect() as conn:
                params: dict[str, object] = {
                    "schema_filter": endpoint.schema_filter,
                }
                require_catalog_scope(
                    conn,
                    _SCOPE_SQL,
                    params,
                    scope=endpoint.schema_filter,
                )
                if progress is not None:
                    progress.listing_objects(endpoint.schema_filter)
                objects = [
                    ObjectRow(
                        object_key=str(int(row["object_id"])),
                        schema_name=row["schema_name"],
                        name=row["name"],
                        object_type=row["object_type"],
                        comment=row["comment"],
                        source_size_bytes=row["source_size_bytes"],
                        estimated_rows=row["estimated_rows"],
                    )
                    for row in stream_mappings(conn, _OBJECT_SQL, params)
                    if row["object_type"] in _OBJECT_TYPES
                ]
                if progress is not None:
                    progress.listed_objects(len(objects))
                return assemble(
                    StructureRows(
                        objects=objects,
                        columns=_column_rows(conn, params),
                        primary_keys=_primary_key_rows(conn, params),
                        foreign_keys=_foreign_key_rows(conn, params),
                        indexes=_index_rows(conn, params),
                        definitions=_definition_rows(conn, params),
                    ),
                    progress=progress,
                )
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ConnectorError("JOB_COLLECT_FAILED", str(exc)) from exc
        finally:
            eng.dispose()

    @contextmanager
    def inspection_connection(self, endpoint: SourceEndpoint) -> Iterator[object]:
        """One connection through this Source's engine, including its TLS mode."""
        eng = self._engine(endpoint, timeout_sec=10)
        try:
            with eng.connect() as connection:
                yield connection
        finally:
            eng.dispose()

    def _engine(
        self,
        endpoint: SourceEndpoint,
        *,
        timeout_sec: int | None = None,
        autocommit: bool = False,
    ):
        mode = endpoint.ssl_mode or "disable"
        if mode != "disable" or endpoint.ssl_root_cert or endpoint.ssl_client_cert or endpoint.ssl_client_key:
            raise ConnectorError(
                "JOB_ENDPOINT_FAILED",
                "MSSQL TLS is not supported in this slice; use ssl_mode=disable",
            )
        # Prefer pymssql URL; requires pymssql installed.
        user = quote_plus(endpoint.username)
        password = quote_plus(endpoint.password)
        db = quote_plus(endpoint.database_name)
        url = (
            f"mssql+pymssql://{user}:{password}"
            f"@{endpoint.host}:{endpoint.port}/{db}"
        )
        connect_args: dict[str, object] = {}
        if timeout_sec is not None:
            # pymssql: query timeout in seconds (not LOCK_TIMEOUT).
            connect_args["timeout"] = max(1, int(timeout_sec))
        if autocommit:
            connect_args["autocommit"] = True
            return create_engine(
                url,
                pool_pre_ping=True,
                connect_args=connect_args,
                isolation_level="AUTOCOMMIT",
            )
        return create_engine(url, pool_pre_ping=True, connect_args=connect_args)


def _mssql_query_columns(cursor: object) -> list[QueryColumn]:
    """Copy a type name only when the cursor description already has one.

    pymssql fills type_code with a DB-API integer, not a type name. That integer
    is not a temporal declaration.
    """
    described = getattr(cursor, "description", None) or []
    columns: list[QueryColumn] = []
    for item in described:
        type_code = item[1] if len(item) > 1 else None
        native = None
        if isinstance(type_code, str) and type_code.strip():
            native = type_code.strip()
        nullable = item[6] if len(item) > 6 and isinstance(item[6], bool) else None
        columns.append(
            QueryColumn(name=str(item[0]), native_type=native, nullable=nullable)
        )
    return columns


def _open_mssql_stream(raw: object, sql: str) -> tuple[list[StreamColumn], object]:
    meta = raw.cursor()  # type: ignore[attr-defined]
    try:
        meta.execute(
            "EXEC sys.sp_describe_first_result_set @tsql=%s, @params=NULL, @browser_mode=0",
            (sql,),
        )
        described = meta.fetchall()
        names = [str(column[0]) for column in (meta.description or [])]
        name_at = names.index("name")
        type_at = names.index("system_type_name")
    finally:
        meta.close()
    columns = [
        StreamColumn(name=str(row[name_at]), native_type=str(row[type_at]))
        for row in described
        if row[name_at]
    ]
    data = raw.cursor()  # type: ignore[attr-defined]
    data.execute(sql)
    return columns, data


def _restore_mssql_timeout(raw: object, previous: int) -> None:
    try:
        raw._conn.query_timeout = previous  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001 — still close the connection
        pass


_SCOPE_SQL = text(
    """
    SELECT s.name
    FROM sys.schemas s
    WHERE s.name = :schema_filter
    """
)

_OBJECT_SQL = text(
    """
    SELECT
      s.name AS schema_name,
      o.name AS name,
      CASE o.type
        WHEN 'U' THEN 'table'
        WHEN 'V' THEN 'view'
        WHEN 'P' THEN 'procedure'
        WHEN 'FN' THEN 'function'
        WHEN 'IF' THEN 'function'
        WHEN 'TF' THEN 'function'
        ELSE RTRIM(o.type)
      END AS object_type,
      o.object_id AS object_id,
      CASE WHEN o.type = 'U' THEN stats.source_size_bytes END AS source_size_bytes,
      CASE WHEN o.type = 'U' THEN stats.estimated_rows END AS estimated_rows,
      CAST(ep.value AS nvarchar(max)) AS comment
    FROM sys.objects o
    JOIN sys.schemas s ON s.schema_id = o.schema_id
    LEFT JOIN sys.extended_properties ep
      ON ep.major_id = o.object_id
     AND ep.minor_id = 0
     AND ep.name = 'MS_Description'
     AND ep.class = 1
    LEFT JOIN (
      SELECT p.object_id,
             CAST(SUM(CASE WHEN p.index_id IN (0, 1) THEN p.rows ELSE 0 END) AS bigint) AS estimated_rows,
             CAST(SUM(a.total_pages) * 8192 AS bigint) AS source_size_bytes
      FROM sys.partitions p
      JOIN sys.allocation_units a
        ON a.container_id = CASE WHEN a.type IN (1, 3) THEN p.hobt_id ELSE p.partition_id END
      WHERE p.index_id IN (0, 1)
      GROUP BY p.object_id
    ) stats ON stats.object_id = o.object_id
    WHERE o.type IN ('U', 'V', 'P', 'FN', 'IF', 'TF')
      AND s.name NOT IN ('sys', 'INFORMATION_SCHEMA')
      AND s.name = :schema_filter
    ORDER BY s.name, o.name
    """
)

_COLUMN_SQL = text(
    """
    SELECT
      c.object_id AS object_key,
      c.name AS name,
      c.column_id AS ordinal,
      CASE
        WHEN t.name IN ('decimal', 'numeric')
          THEN t.name + '(' + CAST(c.precision AS varchar(10))
               + ',' + CAST(c.scale AS varchar(10)) + ')'
        WHEN t.name IN ('varchar', 'nvarchar', 'char', 'nchar', 'binary', 'varbinary')
          THEN t.name + '(' + CASE
            WHEN c.max_length < 0 THEN 'max'
            WHEN t.name LIKE 'n%' THEN CAST(c.max_length / 2 AS varchar(10))
            ELSE CAST(c.max_length AS varchar(10))
          END + ')'
        ELSE t.name
      END AS data_type,
      c.is_nullable AS nullable,
      dc.definition AS default_value,
      CAST(ep.value AS nvarchar(max)) AS comment
    FROM sys.columns c
    JOIN sys.objects o ON o.object_id = c.object_id
    JOIN sys.schemas s ON s.schema_id = o.schema_id
    JOIN sys.types t ON t.user_type_id = c.user_type_id
    LEFT JOIN sys.default_constraints dc
      ON dc.parent_object_id = c.object_id AND dc.parent_column_id = c.column_id
    LEFT JOIN sys.extended_properties ep
      ON ep.major_id = c.object_id
     AND ep.minor_id = c.column_id
     AND ep.name = 'MS_Description'
     AND ep.class = 1
    WHERE o.type IN ('U', 'V')
      AND s.name NOT IN ('sys', 'INFORMATION_SCHEMA')
      AND s.name = :schema_filter
    ORDER BY c.object_id, c.column_id
    """
)

_PRIMARY_KEY_SQL = text(
    """
    SELECT
      i.object_id AS object_key,
      c.name AS name,
      ic.key_ordinal AS ordinal
    FROM sys.indexes i
    JOIN sys.index_columns ic
      ON ic.object_id = i.object_id AND ic.index_id = i.index_id
    JOIN sys.columns c
      ON c.object_id = ic.object_id AND c.column_id = ic.column_id
    JOIN sys.objects o ON o.object_id = i.object_id
    JOIN sys.schemas s ON s.schema_id = o.schema_id
    WHERE i.is_primary_key = 1
      AND o.type IN ('U', 'V')
      AND s.name NOT IN ('sys', 'INFORMATION_SCHEMA')
      AND s.name = :schema_filter
    ORDER BY i.object_id, ic.key_ordinal
    """
)

_FOREIGN_KEY_SQL = text(
    """
    SELECT
      fk.parent_object_id AS object_key,
      fk.name AS constraint_name,
      pc.name AS column_name,
      sch.name AS ref_schema,
      ref.name AS ref_table,
      rc.name AS ref_column,
      fkc.constraint_column_id AS ordinal
    FROM sys.foreign_keys fk
    JOIN sys.foreign_key_columns fkc
      ON fkc.constraint_object_id = fk.object_id
    JOIN sys.columns pc
      ON pc.object_id = fkc.parent_object_id
     AND pc.column_id = fkc.parent_column_id
    JOIN sys.columns rc
      ON rc.object_id = fkc.referenced_object_id
     AND rc.column_id = fkc.referenced_column_id
    JOIN sys.tables ref ON ref.object_id = fk.referenced_object_id
    JOIN sys.schemas sch ON sch.schema_id = ref.schema_id
    JOIN sys.objects o ON o.object_id = fk.parent_object_id
    JOIN sys.schemas ps ON ps.schema_id = o.schema_id
    WHERE o.type IN ('U', 'V')
      AND ps.name NOT IN ('sys', 'INFORMATION_SCHEMA')
      AND ps.name = :schema_filter
    ORDER BY fk.parent_object_id, fk.name, fkc.constraint_column_id
    """
)

_INDEX_SQL = text(
    """
    SELECT
      i.object_id AS object_key,
      i.name AS index_name,
      c.name AS column_name,
      ic.key_ordinal AS ordinal,
      i.is_unique AS is_unique
    FROM sys.indexes i
    JOIN sys.index_columns ic
      ON ic.object_id = i.object_id AND ic.index_id = i.index_id
    JOIN sys.columns c
      ON c.object_id = ic.object_id AND c.column_id = ic.column_id
    JOIN sys.objects o ON o.object_id = i.object_id
    JOIN sys.schemas s ON s.schema_id = o.schema_id
    WHERE i.is_primary_key = 0
      AND i.name IS NOT NULL
      AND i.type > 0
      AND ic.is_included_column = 0
      AND o.type IN ('U', 'V')
      AND s.name NOT IN ('sys', 'INFORMATION_SCHEMA')
      AND s.name = :schema_filter
    ORDER BY i.object_id, i.name, ic.key_ordinal
    """
)

_DEFINITION_SQL = text(
    """
    SELECT
      m.object_id AS object_key,
      m.definition AS ddl
    FROM sys.sql_modules m
    JOIN sys.objects o ON o.object_id = m.object_id
    JOIN sys.schemas s ON s.schema_id = o.schema_id
    WHERE o.type IN ('V', 'P', 'FN', 'IF', 'TF')
      AND s.name NOT IN ('sys', 'INFORMATION_SCHEMA')
      AND s.name = :schema_filter
    """
)


def _column_rows(conn: object, params: dict[str, object]):
    for row in stream_mappings(conn, _COLUMN_SQL, params):
        yield ColumnRow(
            object_key=str(int(row["object_key"])),
            name=row["name"],
            ordinal=int(row["ordinal"]),
            data_type=str(row["data_type"]),
            nullable=bool(row["nullable"]),
            default_value=row["default_value"],
            comment=row["comment"],
        )


def _primary_key_rows(conn: object, params: dict[str, object]):
    for row in stream_mappings(conn, _PRIMARY_KEY_SQL, params):
        yield KeyColumnRow(
            object_key=str(int(row["object_key"])),
            name=row["name"],
            ordinal=int(row["ordinal"]),
        )


def _foreign_key_rows(conn: object, params: dict[str, object]):
    for row in stream_mappings(conn, _FOREIGN_KEY_SQL, params):
        yield ForeignKeyColumnRow(
            object_key=str(int(row["object_key"])),
            constraint_name=row["constraint_name"],
            column_name=row["column_name"],
            ref_schema=row["ref_schema"],
            ref_table=row["ref_table"],
            ref_column=row["ref_column"],
            ordinal=int(row["ordinal"]),
        )


def _index_rows(conn: object, params: dict[str, object]):
    for row in stream_mappings(conn, _INDEX_SQL, params):
        yield IndexColumnRow(
            object_key=str(int(row["object_key"])),
            index_name=row["index_name"],
            column_name=row["column_name"],
            ordinal=int(row["ordinal"]),
            is_unique=bool(row["is_unique"]),
        )


def _definition_rows(conn: object, params: dict[str, object]):
    try:
        for row in stream_mappings(conn, _DEFINITION_SQL, params):
            ddl = str(row["ddl"]) if row["ddl"] else None
            yield DefinitionRow(object_key=str(int(row["object_key"])), ddl=ddl)
    except Exception:  # noqa: BLE001 — ddl optional
        return
