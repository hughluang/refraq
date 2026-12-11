"""PyArrow schema and cell conversion for external channel dataset files."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any

import pyarrow as pa

from backend.entity.datasets import ORD_COLUMN

__all__ = [
    "arrow_schema_for_columns",
    "column_metadata_from_specs",
    "decode_arrow_table_rows",
    "encode_json_cell",
    "encode_rows_to_batch",
    "pg_type_for_column",
]


def _col_get(col: Any, key: str, default: Any = None) -> Any:
    if isinstance(col, Mapping):
        return col.get(key, default)
    return getattr(col, key, default)


def pg_type_for_column(col: Mapping[str, Any]) -> str:
    """Return PostgreSQL column type for a stored registry column dict."""
    pg_type = col.get("type")
    if isinstance(pg_type, str) and pg_type:
        return pg_type
    normalized = str(col.get("normalized_type") or "string")
    precision = col.get("precision")
    scale = col.get("scale")
    with_tz = bool(col.get("with_time_zone", False))
    temporal_kind = col.get("temporal_kind")
    if normalized == "decimal":
        if isinstance(precision, int) and not isinstance(precision, bool):
            if isinstance(scale, int) and not isinstance(scale, bool):
                return f"numeric({precision},{scale})"
            return f"numeric({precision})"
        return "numeric"
    if normalized == "timestamp" or temporal_kind in {
        "local_datetime",
        "timestamp_with_time_zone",
        "timestamp_with_local_time_zone",
    }:
        prec = precision if isinstance(precision, int) else 6
        tz = "with" if (with_tz or temporal_kind in {"timestamp_with_time_zone", "timestamp_with_local_time_zone"}) else "without"
        return f"timestamp({prec}) {tz} time zone"
    if normalized == "time" or temporal_kind in {"time", "time_with_offset"}:
        prec = precision if isinstance(precision, int) else 6
        tz = "with" if (with_tz or temporal_kind == "time_with_offset") else "without"
        return f"time({prec}) {tz} time zone"
    return {
        "string": "text",
        "integer": "bigint",
        "number": "double precision",
        "boolean": "boolean",
        "date": "date",
        "interval": "interval",
        "binary": "bytea",
        "json": "jsonb",
    }.get(normalized, "text")


def arrow_type_for_column(col: Any) -> pa.DataType:
    """Map a DatasetColumnSpec or stored column metadata dict to a PyArrow type."""
    normalized = str(_col_get(col, "normalized_type", "string"))
    precision = _col_get(col, "precision")
    scale = _col_get(col, "scale")
    with_tz = bool(_col_get(col, "with_time_zone", False))
    temporal_kind = _col_get(col, "temporal_kind")

    if normalized == "integer":
        return pa.int64()
    if normalized == "number":
        return pa.float64()
    if normalized == "boolean":
        return pa.bool_()
    if normalized == "string":
        return pa.large_string()
    if normalized == "binary":
        return pa.large_binary()
    if normalized == "json":
        return pa.large_string()
    if normalized == "date":
        return pa.date32()
    if normalized == "interval":
        return pa.duration("us")
    if normalized == "decimal":
        if (
            isinstance(precision, int)
            and not isinstance(precision, bool)
            and 1 <= precision <= 38
        ):
            sc = scale if isinstance(scale, int) and not isinstance(scale, bool) else 0
            return pa.decimal128(precision, sc)
        return pa.large_string()
    if normalized == "timestamp" or temporal_kind in {
        "local_datetime",
        "timestamp_with_time_zone",
        "timestamp_with_local_time_zone",
    }:
        tz_flag = with_tz or temporal_kind in {
            "timestamp_with_time_zone",
            "timestamp_with_local_time_zone",
        }
        if not tz_flag:
            pg_t = _col_get(col, "type")
            if isinstance(pg_t, str) and "with time zone" in pg_t:
                tz_flag = True
        return pa.timestamp("us", tz="UTC") if tz_flag else pa.timestamp("us")
    if normalized == "time" or temporal_kind in {"time", "time_with_offset"}:
        tz_flag = with_tz or temporal_kind == "time_with_offset"
        if not tz_flag:
            pg_t = _col_get(col, "type")
            if isinstance(pg_t, str) and "with time zone" in pg_t:
                tz_flag = True
        if tz_flag:
            return pa.large_string()
        return pa.time64("us")
    return pa.large_string()


def arrow_schema_for_columns(columns: Sequence[Any]) -> pa.Schema:
    fields = [pa.field(ORD_COLUMN, pa.int64(), nullable=False)]
    for col in columns:
        name = str(_col_get(col, "name"))
        fields.append(pa.field(name, arrow_type_for_column(col), nullable=True))
    return pa.schema(fields)


def column_metadata_from_specs(specs: Sequence[Any]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for spec in specs:
        staging = getattr(spec, "staging_type", None)
        pg_type = staging.postgres_type() if staging is not None else pg_type_for_column(spec)
        normalized = str(_col_get(spec, "normalized_type", "string"))
        temporal_kind = _col_get(spec, "temporal_kind")
        precision = _col_get(spec, "precision")
        scale = _col_get(spec, "scale")
        with_tz = bool(_col_get(spec, "with_time_zone", False))
        nullable = _col_get(spec, "nullable")
        entry: dict[str, Any] = {
            "name": str(_col_get(spec, "name")),
            "type": pg_type,
            "normalized_type": normalized,
            "temporal_kind": temporal_kind,
            "precision": precision if temporal_kind or normalized == "decimal" else None,
            "nullable": nullable,
        }
        if normalized == "decimal" and scale is not None:
            entry["scale"] = scale
        if with_tz:
            entry["with_time_zone"] = True
        result.append(entry)
    return result


def encode_json_cell(value: Any) -> str:
    """Encode one decoded JSON value as compact JSON text.

    ``None`` is not a cell here. Callers store a missing cell as SQL NULL
    and do not call this function.
    """
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _coerce_write_cell(value: Any, col: Any, arrow_type: pa.DataType) -> Any:
    if value is None:
        return None
    normalized = str(_col_get(col, "normalized_type", "string"))
    if pa.types.is_decimal(arrow_type):
        if isinstance(value, Decimal):
            return value
        return Decimal(str(value))
    if normalized == "decimal":
        return str(value)
    if normalized == "json":
        return encode_json_cell(value)
    if pa.types.is_binary(arrow_type) or pa.types.is_large_binary(arrow_type):
        if isinstance(value, memoryview):
            return bytes(value)
        if isinstance(value, bytearray):
            return bytes(value)
        return value
    if pa.types.is_integer(arrow_type):
        return int(value)
    if pa.types.is_floating(arrow_type):
        return float(value)
    if pa.types.is_boolean(arrow_type):
        return bool(value)
    if pa.types.is_date(arrow_type):
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, str):
            return date.fromisoformat(value)
        return value
    if pa.types.is_timestamp(arrow_type):
        if isinstance(value, str):
            dt = datetime.fromisoformat(value)
        elif isinstance(value, datetime):
            dt = value
        else:
            return value
        if arrow_type.tz is not None:
            if dt.tzinfo is None:
                return dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        if dt.tzinfo is not None:
            return dt.replace(tzinfo=None)
        return dt
    if pa.types.is_time64(arrow_type):
        if isinstance(value, str):
            return time.fromisoformat(value)
        if isinstance(value, time) and value.tzinfo is not None:
            return value.replace(tzinfo=None)
        return value
    if pa.types.is_duration(arrow_type):
        if isinstance(value, timedelta):
            return value
        return value
    if normalized == "time" and isinstance(value, time):
        return value.isoformat()
    if isinstance(value, (date, datetime, time, Decimal)):
        return str(value)
    return str(value) if not isinstance(value, str) else value


def encode_rows_to_batch(
    columns: Sequence[Any],
    rows: Sequence[Sequence[Any]],
    *,
    start_ord: int,
    schema: pa.Schema | None = None,
) -> pa.RecordBatch:
    target_schema = schema or arrow_schema_for_columns(columns)
    ord_values = list(range(start_ord, start_ord + len(rows)))
    arrays: list[pa.Array] = [pa.array(ord_values, type=pa.int64())]
    for idx, col in enumerate(columns):
        field_type = target_schema.field(idx + 1).type
        col_vals = [
            _coerce_write_cell(row[idx] if idx < len(row) else None, col, field_type)
            for row in rows
        ]
        arrays.append(pa.array(col_vals, type=field_type))
    return pa.RecordBatch.from_arrays(arrays, schema=target_schema)


def _decode_read_cell(value: Any, col: Mapping[str, Any]) -> Any:
    if value is None:
        return None
    normalized = str(col.get("normalized_type") or "string")
    if normalized == "json" and isinstance(value, str):
        return json.loads(value)
    if normalized == "decimal" and isinstance(value, str):
        return Decimal(value)
    if normalized == "time" and isinstance(value, str):
        return time.fromisoformat(value)
    return value


def decode_arrow_table_rows(
    table: pa.Table,
    columns: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Convert an Arrow Table (including ``_ord``) to a list of row dicts."""
    if table.num_rows == 0:
        return []
    col_by_name = {str(col["name"]): col for col in columns}
    py_dict = table.to_pydict()
    names = list(py_dict.keys())
    row_count = table.num_rows
    out: list[dict[str, Any]] = []
    for idx in range(row_count):
        row: dict[str, Any] = {}
        for name in names:
            raw = py_dict[name][idx]
            if name == ORD_COLUMN:
                row[name] = int(raw)
            else:
                meta = col_by_name.get(name)
                row[name] = _decode_read_cell(raw, meta) if meta is not None else raw
        out.append(row)
    return out
