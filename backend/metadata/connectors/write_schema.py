"""Target metadata and conservative Dataset to database column mappings."""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import text

from backend.core.errors import AppError
from backend.core.staging_types import StagingColumnType


class WriteError(AppError):
    http_status = 422

    def __init__(self, reason: str, message: str, **context: Any):
        self.code = "SOURCE_WRITE_" + reason
        self.context = context
        super().__init__(message)


_TYPES = {
    "postgresql": dict(
        string="TEXT",
        integer="BIGINT",
        boolean="BOOLEAN",
        number="DOUBLE PRECISION",
        binary="BYTEA",
        json="JSONB",
        date="DATE",
        time="TIME",
        timestamp="TIMESTAMP",
    ),
    "mssql": dict(
        string="NVARCHAR(MAX)",
        integer="BIGINT",
        boolean="BIT",
        number="FLOAT(53)",
        binary="VARBINARY(MAX)",
        json="NVARCHAR(MAX)",
        date="DATE",
        time="TIME",
        timestamp="DATETIME2",
    ),
    "mysql": dict(
        string="LONGTEXT",
        integer="BIGINT",
        boolean="BOOLEAN",
        number="DOUBLE",
        binary="LONGBLOB",
        json="JSON",
        date="DATE",
        time="TIME",
        timestamp="DATETIME",
    ),
    "oracle": dict(
        string="CLOB",
        integer="NUMBER(19,0)",
        boolean="NUMBER(1,0)",
        number="BINARY_DOUBLE",
        binary="BLOB",
        json="CLOB",
        date="DATE",
        timestamp="TIMESTAMP",
    ),
}


def identifier(engine: str, name: str) -> str:
    limit = {"postgresql": 63, "mysql": 64, "mssql": 128, "oracle": 128}[engine]
    length = len(name.encode()) if engine in ("postgresql", "oracle") else len(name)
    if not name.strip() or name != name.strip() or "\0" in name or length > limit:
        raise WriteError("IDENTIFIER", "Invalid or oversized database identifier.")
    left, right = {"mssql": ("[", "]"), "mysql": ("`", "`")}.get(engine, ('"', '"'))
    return left + name.replace(right, right * 2) + right


def check_names(engine, names):
    for name in names:
        identifier(engine, name)
    folded = [n.casefold() if engine in ("mysql", "mssql") else n for n in names]
    if len(set(folded)) != len(names):
        raise WriteError("MAPPING", "Two input columns map to the same target column.")


def _type(engine, col, key):
    physical = col["type"]
    kind = col.get("normalized_type", physical)
    facts = StagingColumnType.from_postgres_format_type(physical)
    precision = col.get("precision")
    scale = col.get("scale")
    if precision is None:
        precision = facts.precision
    if scale is None:
        scale = facts.scale
    if kind == "decimal":
        max_digits = {"postgresql": 1000, "mysql": 65}.get(engine, 38)
        if precision is None and engine == "postgresql":
            return "NUMERIC"
        if (
            isinstance(precision, int)
            and isinstance(scale, int)
            and 0 <= scale <= precision <= max_digits
            and precision > 0
            and (engine != "mysql" or scale <= 30)
        ):
            return f"DECIMAL({int(precision)},{int(scale)})"
        return None
    native = _TYPES[engine].get(kind)
    if kind == "string":
        match = re.fullmatch(r"(?:character varying|varchar)\((\d+)\)", physical)
        if match:
            length = int(match[1])
            if (
                length
                <= {
                    "oracle": 1000,
                    "mssql": 4000,
                    "mysql": 16383,
                    "postgresql": 10485760,
                }[engine]
            ):
                base = {"oracle": "VARCHAR2", "mssql": "NVARCHAR"}.get(
                    engine, "VARCHAR"
                )
                return f"{base}({length}{' CHAR' if engine == 'oracle' else ''})"
        if key and engine != "postgresql":
            return None
    if key and kind in ("binary", "json"):
        return None
    if native and kind in ("time", "timestamp"):
        temporal = col.get("temporal_kind") or facts.temporal_kind
        valid = (
            ("time", "time_with_offset")
            if kind == "time"
            else ("local_datetime", "timestamp_with_time_zone")
        )
        if temporal not in valid:
            return None
        precision = 6 if precision is None else precision
        if not isinstance(precision, int) or not 0 <= precision <= 6:
            return None
        if temporal in ("timestamp_with_time_zone", "time_with_offset"):
            if engine == "mssql" and kind == "timestamp":
                return f"DATETIMEOFFSET({int(precision)})"
            if engine not in ("postgresql", "oracle"):
                return None
            return f"{native}({int(precision)}) WITH TIME ZONE"
        return f"{native}({int(precision)})"
    return native


def creation_columns(engine, columns, primary_key):
    if any("type" not in col for col in columns):
        raise WriteError("SCHEMA", "Materialize the input before creating a table.")
    names = [c["name"] for c in columns]
    check_names(engine, names)
    if (
        not names
        or not set(primary_key).issubset(names)
        or len(set(primary_key)) != len(primary_key)
    ):
        raise WriteError(
            "SCHEMA", "Creation requires typed columns and valid key names."
        )
    result = []
    for col in columns:
        name = col["name"]
        native = _type(engine, col, name in primary_key)
        if not native:
            raise WriteError(
                "TYPE",
                "Cannot infer a safe target type. Pre-create the table.",
                column=name,
            )
        result.append(
            dict(
                name=name,
                type=native,
                nullable=name not in primary_key and col.get("nullable") is not False,
            )
        )
    return result


# Each catalog query is scoped by bound values. Unique indexes must cover all
# rows and consist solely of ordinary columns. Included columns are not keys.
_CATALOG = {
    "postgresql": (
        """SELECT c.relkind FROM pg_catalog.pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
           WHERE n.nspname=:scope AND c.relname=:tbl""",
        """SELECT a.attname,format_type(a.atttypid,a.atttypmod),NOT a.attnotnull,
             a.atthasdef,a.attgenerated<>'' OR a.attidentity<>'' OR
             pg_get_serial_sequence(format('%I.%I',n.nspname,c.relname),a.attname) IS NOT NULL
           FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid JOIN pg_namespace n ON n.oid=c.relnamespace
           WHERE n.nspname=:scope AND c.relname=:tbl AND a.attnum>0 AND NOT a.attisdropped ORDER BY a.attnum""",
        """SELECT i.indexrelid,a.attname,i.indisprimary,false
           FROM pg_index i JOIN pg_class c ON c.oid=i.indrelid JOIN pg_namespace n ON n.oid=c.relnamespace
           JOIN LATERAL unnest(i.indkey) WITH ORDINALITY k(num,ord) ON k.ord<=i.indnkeyatts
           JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum=k.num
           WHERE n.nspname=:scope AND c.relname=:tbl AND i.indisunique AND i.indisvalid
             AND i.indpred IS NULL AND i.indexprs IS NULL ORDER BY i.indexrelid,k.ord""",
    ),
    "mysql": (
        """SELECT IF(table_type='BASE TABLE',engine,table_type) FROM information_schema.tables
           WHERE table_schema=:scope AND table_name=:tbl""",
        """SELECT column_name,column_type,is_nullable='YES',column_default IS NOT NULL,
             extra LIKE '%auto_increment%' OR generation_expression<>''
           FROM information_schema.columns WHERE table_schema=:scope AND table_name=:tbl ORDER BY ordinal_position""",
        """SELECT index_name,column_name,index_name='PRIMARY',0 FROM information_schema.statistics
           WHERE table_schema=:scope AND table_name=:tbl AND non_unique=0 ORDER BY index_name,seq_in_index""",
    ),
    "mssql": (
        """SELECT o.type FROM sys.objects o JOIN sys.schemas s ON s.schema_id=o.schema_id
           WHERE s.name=:scope AND o.name=:tbl""",
        """SELECT c.name,CASE WHEN TYPE_NAME(c.user_type_id) IN ('numeric','decimal')
             THEN CONCAT(TYPE_NAME(c.user_type_id),'(',c.precision,',',c.scale,')')
             ELSE TYPE_NAME(c.user_type_id) END,c.is_nullable,c.default_object_id,
             CASE WHEN c.is_computed=1 OR c.is_identity=1 OR c.system_type_id=189 OR c.generated_always_type<>0 THEN 1 ELSE 0 END
           FROM sys.columns c JOIN sys.tables t ON c.object_id=t.object_id JOIN sys.schemas s ON t.schema_id=s.schema_id
           WHERE s.name=:scope AND t.name=:tbl ORDER BY c.column_id""",
        """SELECT i.index_id,c.name,i.is_primary_key,i.ignore_dup_key
           FROM sys.indexes i JOIN sys.index_columns ic ON i.object_id=ic.object_id AND i.index_id=ic.index_id
           JOIN sys.columns c ON c.object_id=i.object_id AND c.column_id=ic.column_id
           JOIN sys.tables t ON t.object_id=i.object_id JOIN sys.schemas s ON t.schema_id=s.schema_id
           WHERE s.name=:scope AND t.name=:tbl AND i.is_unique=1 AND i.has_filter=0 AND i.is_disabled=0
           AND i.is_hypothetical=0 AND ic.key_ordinal>0 ORDER BY i.index_id,ic.key_ordinal""",
    ),
    "oracle": (
        """SELECT object_type FROM all_objects WHERE owner=:scope AND object_name=:tbl
           AND object_type IN ('TABLE','VIEW','MATERIALIZED VIEW','SYNONYM') ORDER BY object_type""",
        """SELECT column_name,CASE WHEN data_type='NUMBER' AND data_precision IS NOT NULL
             THEN 'NUMBER('||data_precision||','||data_scale||')' ELSE data_type END,CASE nullable WHEN 'Y' THEN 1 ELSE 0 END, default_length,
             CASE WHEN virtual_column='YES' OR identity_column='YES' THEN 1 ELSE 0 END
           FROM all_tab_cols WHERE owner=:scope AND table_name=:tbl AND hidden_column='NO' ORDER BY column_id""",
        """SELECT i.index_name,c.column_name,CASE WHEN p.constraint_type='P' THEN 1 ELSE 0 END,0
           FROM all_indexes i JOIN all_ind_columns c ON i.owner=c.index_owner AND i.index_name=c.index_name
           LEFT JOIN all_constraints p ON p.index_owner=i.owner AND p.index_name=i.index_name AND p.constraint_type='P'
           WHERE i.table_owner=:scope AND i.table_name=:tbl AND i.uniqueness='UNIQUE' AND i.status='VALID'
             AND i.index_type='NORMAL' ORDER BY i.index_name,c.column_position""",
    ),
}


class Target:
    """One ordinary table in the registered Source scope."""

    def __init__(self, engine: str, scope: str, table: str):
        self.engine = engine
        self.scope = scope.upper() if engine == "oracle" else scope
        self.table = table
        self.sql = identifier(engine, self.scope) + "." + identifier(engine, table)

    def exists(self, conn) -> bool:
        query = _CATALOG[self.engine][0]
        params = {"scope": self.scope, "tbl": self.table}
        kinds = [str(k).strip() for k in conn.execute(text(query), params).scalars()]
        if not kinds:
            return False
        expected = {
            "postgresql": "r",
            "mysql": "InnoDB",
            "oracle": "TABLE",
            "mssql": "U",
        }
        if kinds != [expected[self.engine]]:
            raise WriteError("TABLE", "Expected an ordinary transactional table.")
        return True

    def inspect(self, conn):
        if not self.exists(conn):
            return None
        params = {"scope": self.scope, "tbl": self.table}
        _, fields, indexes = _CATALOG[self.engine]
        columns = [
            dict(
                name=name,
                type=native,
                nullable=bool(nullable),
                defaulted=bool(default),
                generated=bool(generated),
            )
            for name, native, nullable, default, generated in conn.execute(
                text(fields), params
            )
        ]
        eligible = {
            c["name"] for c in columns if not c["nullable"] and not c["generated"]
        }
        keys = {}
        primary = []
        for index, name, pk, ignore in conn.execute(text(indexes), params):
            if ignore:
                raise WriteError(
                    "KEY", "The target can silently ignore duplicate keys."
                )
            keys.setdefault(index, []).append(name)
            if pk:
                primary.append(name)
        return dict(
            columns=columns,
            primary_key=primary,
            unique_keys=[k for k in keys.values() if set(k) <= eligible],
        )
