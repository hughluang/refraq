"""Source schema and primary key observations for building a PostgreSQL mirror."""

import re

from sqlalchemy import text

from backend.metadata.capture.runtime_store import TablePrerequisiteFailed

# Keep the declared key order, even when its columns occur in a different order in the row.
_COLUMNS = {
    "postgresql": """
        SELECT a.attname, t.typname, i.numeric_precision, i.numeric_scale, k.ordinality,
               (a.attgenerated <> '' OR r.relreplident = 'n' OR r.relrowsecurity)
        FROM pg_catalog.pg_class r JOIN pg_catalog.pg_namespace n ON n.oid = r.relnamespace
        JOIN pg_catalog.pg_attribute a ON a.attrelid = r.oid
        JOIN pg_catalog.pg_type t ON t.oid = a.atttypid
        JOIN information_schema.columns i ON i.table_schema = n.nspname AND i.table_name = r.relname
          AND i.column_name = a.attname
        LEFT JOIN pg_catalog.pg_constraint p ON p.conrelid = r.oid AND p.contype = 'p' AND NOT p.condeferrable
        LEFT JOIN LATERAL unnest(p.conkey) WITH ORDINALITY k(attnum, ordinality) ON k.attnum = a.attnum
        WHERE n.nspname = :ns AND r.relname = :name AND r.relkind = 'r' AND r.relpersistence = 'p'
          AND a.attnum > 0 AND NOT a.attisdropped ORDER BY a.attnum
    """,
    "mysql": """
        SELECT c.COLUMN_NAME, CONCAT(c.DATA_TYPE, IF(c.COLUMN_TYPE LIKE '%unsigned%', ' unsigned', '')),
               c.NUMERIC_PRECISION, c.NUMERIC_SCALE, k.ORDINAL_POSITION, c.GENERATION_EXPRESSION <> ''
        FROM information_schema.COLUMNS c JOIN information_schema.TABLES t
          ON t.TABLE_SCHEMA = c.TABLE_SCHEMA AND t.TABLE_NAME = c.TABLE_NAME
        LEFT JOIN information_schema.KEY_COLUMN_USAGE k ON k.TABLE_SCHEMA = c.TABLE_SCHEMA
          AND k.TABLE_NAME = c.TABLE_NAME AND k.COLUMN_NAME = c.COLUMN_NAME AND k.CONSTRAINT_NAME = 'PRIMARY'
        WHERE BINARY c.TABLE_SCHEMA = BINARY :ns AND BINARY c.TABLE_NAME = BINARY :name
          AND t.TABLE_TYPE = 'BASE TABLE' ORDER BY c.ORDINAL_POSITION
    """,
    "mssql": """
        SELECT c.name, t.name, c.precision, c.scale, k.key_ordinal, c.is_computed
        FROM sys.tables r JOIN sys.schemas n ON r.schema_id = n.schema_id
        JOIN sys.columns c ON c.object_id = r.object_id
        JOIN sys.types t ON t.user_type_id = c.user_type_id
        LEFT JOIN sys.indexes i ON i.object_id = r.object_id AND i.is_primary_key = 1 AND i.is_disabled = 0
        LEFT JOIN sys.index_columns k ON k.object_id = r.object_id AND k.index_id = i.index_id
          AND k.column_id = c.column_id AND k.key_ordinal > 0
        WHERE n.name = :ns AND r.name = :name ORDER BY c.column_id
    """,
    "oracle": """
        SELECT c.column_name, c.data_type, c.data_precision, c.data_scale, k.position, c.virtual_column
        FROM all_tab_cols c JOIN all_tables t ON t.owner = c.owner AND t.table_name = c.table_name
        LEFT JOIN all_constraints p ON p.owner = c.owner AND p.table_name = c.table_name
          AND p.constraint_type = 'P' AND p.status = 'ENABLED' AND p.validated = 'VALIDATED'
        LEFT JOIN all_cons_columns k ON k.owner = p.owner AND k.constraint_name = p.constraint_name
          AND k.table_name = c.table_name AND k.column_name = c.column_name
        WHERE c.owner = :ns AND c.table_name = :name AND c.hidden_column = 'NO' ORDER BY c.column_id
    """,
}

# Only types represented by both the Debezium decoder and the guarded target allocator.
_TYPES = {
    "postgresql": {
        "int2": "smallint", "int4": "integer", "int8": "bigint", "bool": "boolean",
        "bpchar": "text", "varchar": "text", "text": "text", "uuid": "uuid", "date": "date",
        "timestamp": "timestamp", "timestamptz": "timestamptz", "jsonb": "jsonb", "json": "jsonb",
        "bytea": "bytea",
    },
    "mysql": {
        "tinyint": "smallint", "tinyint unsigned": "smallint", "smallint": "smallint",
        "smallint unsigned": "integer", "mediumint": "integer", "mediumint unsigned": "integer",
        "int": "integer", "int unsigned": "bigint", "bigint": "bigint", "bigint unsigned": "numeric(20,0)",
        "char": "text", "varchar": "text", "tinytext": "text", "mediumtext": "text", "text": "text",
        "longtext": "text", "enum": "text", "set": "text", "json": "jsonb",
        "date": "date", "datetime": "timestamp", "timestamp": "timestamptz",
        "binary": "bytea", "varbinary": "bytea", "tinyblob": "bytea", "blob": "bytea",
        "mediumblob": "bytea", "longblob": "bytea",
    },
    "mssql": {
        "tinyint": "smallint", "smallint": "smallint", "int": "integer", "bigint": "bigint",
        "bit": "boolean", "char": "text", "varchar": "text", "nchar": "text", "nvarchar": "text",
        "date": "date", "smalldatetime": "timestamp", "datetime": "timestamp", "datetime2": "timestamp",
        "datetimeoffset": "timestamptz", "uniqueidentifier": "uuid", "binary": "bytea", "varbinary": "bytea",
        "money": "numeric(19,4)", "smallmoney": "numeric(10,4)",
    },
    "oracle": {
        "char": "text", "nchar": "text", "varchar2": "text", "nvarchar2": "text",
        "date": "timestamp", "raw": "bytea",
    },
}


def _target_type(engine, native, precision, scale):
    kind = native.lower()
    if kind in ("number", "numeric", "decimal", "decimal unsigned"):
        if precision is not None and scale is not None and 0 <= scale <= precision <= 999 and precision > 0:
            return f"numeric({int(precision)},{int(scale)})"
        return None
    if engine == "oracle" and re.fullmatch(r"timestamp(?:\([0-9]\))?(?: with (?:local )?time zone)?", kind):
        return "timestamptz" if "time zone" in kind else "timestamp"
    return _TYPES[engine].get(kind)


def inspect_table(connection, engine, table):
    namespace, name = table.split(".")
    rows = connection.execute(text(_COLUMNS[engine]), {"ns": namespace, "name": name})
    columns, keys = {}, {}
    for column, native, precision, scale, key, unsupported in rows:
        target = _target_type(engine, native, precision, scale)
        if (not target or not column or len(column.encode()) > 63 or column in columns
                or unsupported not in (False, "NO") or (key is not None and key in keys)):
            raise TablePrerequisiteFailed(table, "schema", "unsupported_capture_column")
        columns[column] = target
        if key is not None:
            keys[key] = column
    if not columns or not keys or sorted(keys) != list(range(1, len(keys) + 1)):
        raise TablePrerequisiteFailed(table, "schema", "capture_primary_key_required")
    return {"columns": columns, "key_columns": [keys[k] for k in sorted(keys)]}
