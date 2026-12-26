"""Build one Parquet file incrementally. Nothing is published before the footer."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any, BinaryIO, Callable

import pyarrow as pa
import pyarrow.parquet as pq
import simplejson

from backend.entity.errors import EntitySqlInvalid
from backend.entity.large_queries.registry import QueryCapacity
from backend.entity.mcp.sql_encode import encode_sql_value

_NATIVE = {
    "int2": pa.int16(),
    "int4": pa.int32(),
    "int8": pa.int64(),
    "bool": pa.bool_(),
    "float4": pa.float32(),
    "float8": pa.float64(),
    "date": pa.date32(),
    "time": pa.time64("us"),
    "timestamp": pa.timestamp("us"),
    "timestamptz": pa.timestamp("us", tz="UTC"),
    "bytea": pa.binary(),
}
_BATCH_BYTES = 8 << 20
_MAX_ROWS = 8192


class _Sink:
    """Count compressed bytes including footer before writing to the shared volume."""

    def __init__(self, file: BinaryIO, limit: int):
        self.file = file
        self.limit = limit
        self.digest = hashlib.sha256()

    @property
    def closed(self) -> bool:
        return self.file.closed

    def tell(self) -> int:
        return self.file.tell()

    def write(self, data: bytes) -> int:
        if self.tell() + len(data) > self.limit:
            raise QueryCapacity("Parquet file exceeds available storage")
        written = self.file.write(data)
        if written != len(data):
            raise OSError("Short result write")
        self.digest.update(data)
        return written


def _arrow_type(pg: str, description: Any) -> pa.DataType:
    # Untyped numeric and high precision Entity decimals must never pass through float.
    if pg == "numeric":
        precision, scale = description.precision, description.scale
        if (
            precision
            and precision <= 38
            and scale is not None
            and 0 <= scale <= precision
        ):
            return pa.decimal128(precision, scale)
    return _NATIVE.get(pg, pa.string())


def _cell(value: Any, pg: str, dtype: pa.DataType) -> Any:
    if value is None or not pa.types.is_string(dtype):
        return value
    if pg in ("json", "jsonb") or pg.startswith("_"):
        encoded = encode_sql_value(value, pg)
        return simplejson.dumps(encoded, use_decimal=True, separators=(",", ":"))
    return encode_sql_value(value, pg)


def write_result(
    path: Path,
    cursor: Any,
    columns: list[dict[str, str]],
    limit: int,
    check: Callable[[], None],
) -> dict[str, Any]:
    if not columns or len({c["name"].casefold() for c in columns}) != len(columns):
        raise EntitySqlInvalid(
            "Select named, distinct columns. Use AS to disambiguate names."
        )
    types = [
        _arrow_type(col["type"], desc)
        for col, desc in zip(columns, cursor.description, strict=True)
    ]
    schema = pa.schema(
        [
            pa.field(c["name"], t, metadata={"postgres_type": c["type"]})
            for c, t in zip(columns, types, strict=True)
        ]
    )
    for col, dtype in zip(columns, types, strict=True):
        col["arrow_type"] = str(dtype)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=False)
    part = path.with_suffix(".part")
    count = 0
    with os.fdopen(
        os.open(part, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb"
    ) as file:
        sink = _Sink(file, limit)
        with pq.ParquetWriter(sink, schema, compression="zstd") as writer:

            def write_batch(values: list[list[Any]]) -> None:
                arrays = [
                    pa.array(column, type=dtype)
                    for column, dtype in zip(values, types, strict=True)
                ]
                writer.write_batch(pa.RecordBatch.from_arrays(arrays, schema=schema))

            batch = [[] for _ in columns]
            size = 0
            fetch_size = 1
            while True:
                check()
                rows = cursor.fetchmany(fetch_size)
                if not rows:
                    break
                for row in rows:
                    for i, value in enumerate(row):
                        v = _cell(value, columns[i]["type"], types[i])
                        batch[i].append(v)
                        size += len(v) * 4 if isinstance(v, (str, bytes)) else 32
                    count += 1
                    if size >= _BATCH_BYTES or len(batch[0]) >= _MAX_ROWS:
                        write_batch(batch)
                        batch = [[] for _ in columns]
                        size = 0
                fetch_size = max(
                    1, min(256, _BATCH_BYTES * len(batch[0]) // max(1, size))
                )
            if batch[0]:
                write_batch(batch)
        file.flush()
        os.fsync(file.fileno())
        size_bytes = sink.tell()
    if pq.read_metadata(part).num_rows != count or part.stat().st_size != size_bytes:
        raise OSError("Result verification failed")
    check()
    part.replace(path)
    return {
        "format": "parquet",
        "columns": columns,
        "row_count": count,
        "size_bytes": size_bytes,
        "sha256": sink.digest.hexdigest(),
    }
