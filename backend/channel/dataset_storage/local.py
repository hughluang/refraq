"""Local filesystem (shared volume) Parquet and Arrow IPC dataset storage."""

from __future__ import annotations

import io
import os
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.ipc as ipc
import pyarrow.parquet as pq

from backend.channel.dataset_storage.base import DatasetStorageBackend, parse_storage_uri
from backend.channel.dataset_storage.types import (
    arrow_schema_for_columns,
    decode_arrow_table_rows,
    encode_rows_to_batch,
)
from backend.entity.datasets import ORD_COLUMN

__all__ = ["LocalFileDatasetStorage"]

_PARQUET_ROW_GROUP_SIZE = 65_536
_ARROW_IPC_EOS = b"\xff\xff\xff\xff\x00\x00\x00\x00"


def _local_path(uri: str) -> Path:
    scheme, path = parse_storage_uri(uri)
    if scheme != "file":
        raise ValueError(f"LocalFileDatasetStorage requires file:// URI, got {uri!r}")
    return Path(path)


class LocalFileDatasetStorage(DatasetStorageBackend):
    """Stores dataset files under ``base_uri`` on a local/shared POSIX filesystem."""

    def __init__(self, base_uri: str) -> None:
        self._base_uri = base_uri.rstrip("/")
        self._root = _local_path(self._base_uri)

    def write_parquet_chunks(
        self,
        uri: str,
        columns: Sequence[Any],
        chunks: Iterable[Sequence[Sequence[Any]]],
        *,
        on_chunk_size: Callable[[int], None] | None = None,
    ) -> tuple[int, int]:
        path = _local_path(uri)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        schema = arrow_schema_for_columns(columns)
        total = 0
        try:
            with pq.ParquetWriter(
                tmp_path,
                schema,
                compression="zstd",
                use_dictionary=True,
                write_statistics=True,
            ) as writer:
                for chunk in chunks:
                    rows = list(chunk)
                    if rows:
                        batch = encode_rows_to_batch(
                            columns, rows, start_ord=total + 1, schema=schema
                        )
                        writer.write_batch(batch, row_group_size=_PARQUET_ROW_GROUP_SIZE)
                        total += len(rows)
                    if on_chunk_size is not None:
                        current_size = tmp_path.stat().st_size if tmp_path.exists() else 0
                        on_chunk_size(int(current_size))
            os.replace(tmp_path, path)
            size = int(path.stat().st_size)
            return total, size
        except Exception:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            raise

    def append_arrow_ipc_chunks(
        self,
        uri: str,
        columns: Sequence[Any],
        chunks: Iterable[Sequence[Sequence[Any]]],
        *,
        start_ord: int,
        on_chunk_size: Callable[[int], None] | None = None,
    ) -> tuple[int, int]:
        path = _local_path(uri)
        path.parent.mkdir(parents=True, exist_ok=True)
        schema = arrow_schema_for_columns(columns)
        appended = 0

        if not path.exists() or path.stat().st_size == 0:
            tmp_path = path.with_name(f".{path.name}.{os.getpid()}.tmp")
            try:
                with open(tmp_path, "wb") as handle:
                    with ipc.new_stream(handle, schema) as writer:
                        for chunk in chunks:
                            rows = list(chunk)
                            if rows:
                                batch = encode_rows_to_batch(
                                    columns,
                                    rows,
                                    start_ord=start_ord + appended,
                                    schema=schema,
                                )
                                writer.write_batch(batch)
                                appended += len(rows)
                            if on_chunk_size is not None:
                                handle.flush()
                                on_chunk_size(int(tmp_path.stat().st_size))
                os.replace(tmp_path, path)
                return start_ord - 1 + appended, int(path.stat().st_size)
            except Exception:
                if tmp_path.exists():
                    try:
                        tmp_path.unlink()
                    except OSError:
                        pass
                raise

        schema_prefix_len = _schema_header_size(schema)
        with open(path, "r+b") as handle:
            handle.seek(0, os.SEEK_END)
            end_pos = handle.tell()
            if end_pos >= len(_ARROW_IPC_EOS):
                handle.seek(-len(_ARROW_IPC_EOS), os.SEEK_END)
                if handle.read(len(_ARROW_IPC_EOS)) == _ARROW_IPC_EOS:
                    handle.seek(-len(_ARROW_IPC_EOS), os.SEEK_END)
                    handle.truncate()

            for chunk in chunks:
                rows = list(chunk)
                if rows:
                    batch = encode_rows_to_batch(
                        columns,
                        rows,
                        start_ord=start_ord + appended,
                        schema=schema,
                    )
                    buf = io.BytesIO()
                    with ipc.new_stream(buf, schema) as writer:
                        writer.write_batch(batch)
                    payload = buf.getvalue()[schema_prefix_len:-len(_ARROW_IPC_EOS)]
                    handle.write(payload)
                    handle.flush()
                    appended += len(rows)
                if on_chunk_size is not None:
                    on_chunk_size(int(path.stat().st_size))
            handle.write(_ARROW_IPC_EOS)
            handle.flush()
        return start_ord - 1 + appended, int(path.stat().st_size)

    def seal_arrow_ipc_to_parquet(
        self,
        ipc_uri: str,
        parquet_uri: str,
    ) -> int:
        ipc_path = _local_path(ipc_uri)
        pq_path = _local_path(parquet_uri)
        if not ipc_path.exists():
            if pq_path.exists():
                return int(pq_path.stat().st_size)
            raise FileNotFoundError(ipc_path)
        pq_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = pq_path.with_name(f".{pq_path.name}.{os.getpid()}.tmp")
        try:
            with ipc.open_stream(ipc_path) as reader:
                with pq.ParquetWriter(
                    tmp_path,
                    reader.schema,
                    compression="zstd",
                    use_dictionary=True,
                    write_statistics=True,
                ) as writer:
                    for batch in reader:
                        writer.write_batch(batch, row_group_size=_PARQUET_ROW_GROUP_SIZE)
            os.replace(tmp_path, pq_path)
            size = int(pq_path.stat().st_size)
            try:
                ipc_path.unlink()
            except FileNotFoundError:
                pass
            return size
        except Exception:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            raise

    def read_keyset_page(
        self,
        uri: str,
        storage_kind: str,
        columns: Sequence[Mapping[str, Any]],
        *,
        after_ord: int,
        limit: int,
    ) -> list[dict[str, Any]]:
        if limit < 1:
            return []
        path = _local_path(uri)
        if not path.exists():
            return []
        if storage_kind == "arrow_ipc":
            return _read_arrow_ipc_page(path, columns, after_ord=after_ord, limit=limit)
        return _read_parquet_page(path, columns, after_ord=after_ord, limit=limit)

    def iter_chunks(
        self,
        uri: str,
        storage_kind: str,
        columns: Sequence[Mapping[str, Any]],
        *,
        chunk_size: int,
    ) -> Iterator[list[tuple[int, dict[str, Any]]]]:
        path = _local_path(uri)
        if not path.exists():
            return
        after = 0
        while True:
            page = self.read_keyset_page(
                uri, storage_kind, columns, after_ord=after, limit=chunk_size
            )
            if not page:
                break
            chunk: list[tuple[int, dict[str, Any]]] = []
            for item in page:
                order = int(item.pop(ORD_COLUMN))
                chunk.append((order, item))
            yield chunk
            after = chunk[-1][0]
            if len(page) < chunk_size:
                break

    def any_row_exists(self, uri: str, storage_kind: str) -> bool:
        path = _local_path(uri)
        if not path.exists():
            return False
        if storage_kind == "arrow_ipc":
            with ipc.open_stream(path) as reader:
                for batch in reader:
                    if batch.num_rows > 0:
                        return True
            return False
        pf = pq.ParquetFile(path)
        return pf.metadata.num_rows > 0

    def delete(self, uri: str) -> None:
        path = _local_path(uri)
        try:
            path.unlink()
        except FileNotFoundError:
            return
        _prune_empty_parents(path.parent, stop_at=self._root)

    def list_orphan_uris(
        self,
        active_uris: set[str],
        *,
        grace_before: datetime,
    ) -> list[str]:
        if not self._root.exists():
            return []
        cutoff_ts = grace_before.timestamp()
        orphans: list[str] = []
        for dirpath, _dirnames, filenames in os.walk(self._root):
            for name in filenames:
                if not (name.endswith(".parquet") or name.endswith(".arrows")):
                    continue
                full = Path(dirpath) / name
                uri = full.as_uri()
                if uri in active_uris:
                    continue
                try:
                    mtime = full.stat().st_mtime
                except FileNotFoundError:
                    continue
                if mtime <= cutoff_ts:
                    orphans.append(uri)
        return orphans


def _schema_header_size(schema: pa.Schema) -> int:
    buf = io.BytesIO()
    with ipc.new_stream(buf, schema):
        pass
    return len(buf.getvalue()) - len(_ARROW_IPC_EOS)


def _prune_empty_parents(directory: Path, *, stop_at: Path) -> None:
    current = directory
    while current != stop_at and stop_at in current.parents:
        try:
            current.rmdir()
        except OSError:
            break
        current = current.parent


def _read_parquet_page(
    path: Path,
    columns: Sequence[Mapping[str, Any]],
    *,
    after_ord: int,
    limit: int,
) -> list[dict[str, Any]]:
    pf = pq.ParquetFile(path)
    if pf.metadata.num_rows == 0:
        return []
    collected: list[pa.Table] = []
    remaining = limit
    for rg_idx in range(pf.num_row_groups):
        rg_meta = pf.metadata.row_group(rg_idx)
        ord_stats = rg_meta.column(0).statistics
        if ord_stats is not None and ord_stats.has_min_max:
            if ord_stats.max is not None and int(ord_stats.max) <= after_ord:
                continue
        rg_table = pf.read_row_group(rg_idx)
        filtered = rg_table.filter(pc.greater(rg_table[ORD_COLUMN], after_ord))
        if filtered.num_rows == 0:
            continue
        if filtered.num_rows > remaining:
            filtered = filtered.slice(0, remaining)
        collected.append(filtered)
        remaining -= filtered.num_rows
        if remaining <= 0:
            break
    if not collected:
        return []
    combined = pa.concat_tables(collected) if len(collected) > 1 else collected[0]
    return decode_arrow_table_rows(combined, columns)


def _read_arrow_ipc_page(
    path: Path,
    columns: Sequence[Mapping[str, Any]],
    *,
    after_ord: int,
    limit: int,
) -> list[dict[str, Any]]:
    collected: list[pa.Table] = []
    remaining = limit
    with ipc.open_stream(path) as reader:
        for batch in reader:
            if batch.num_rows == 0:
                continue
            ord_col = batch[ORD_COLUMN]
            if int(ord_col[-1].as_py()) <= after_ord:
                continue
            table = pa.Table.from_batches([batch])
            filtered = table.filter(pc.greater(table[ORD_COLUMN], after_ord))
            if filtered.num_rows == 0:
                continue
            if filtered.num_rows > remaining:
                filtered = filtered.slice(0, remaining)
            collected.append(filtered)
            remaining -= filtered.num_rows
            if remaining <= 0:
                break
    if not collected:
        return []
    combined = pa.concat_tables(collected) if len(collected) > 1 else collected[0]
    return decode_arrow_table_rows(combined, columns)
