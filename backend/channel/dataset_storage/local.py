"""Local filesystem (shared volume) dataset storage."""

from __future__ import annotations

import io
import os
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlparse

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.ipc as ipc
import pyarrow.parquet as pq

from backend.channel.dataset_storage.types import (
    arrow_schema_for_columns,
    decode_arrow_table_rows,
    encode_rows_to_batch,
)
from backend.entity.datasets import ORD_COLUMN

__all__ = ["LocalFileDatasetStorage", "parse_storage_uri"]


def parse_storage_uri(uri: str) -> tuple[str, str]:
    parsed = urlparse(uri)
    if parsed.scheme == "file":
        return "file", unquote(parsed.path)
    raise ValueError(
        f"Unsupported dataset storage URI scheme: {parsed.scheme!r}. "
        "Channel datasets use a shared file:// volume."
    )

_PARQUET_ROW_GROUP_SIZE = 16_384
_PAGE_BATCH_FLOOR = 1_024
_PAGE_BATCH_CEILING = 8_192
_ARROW_IPC_EOS = b"\xff\xff\xff\xff\x00\x00\x00\x00"


def _local_path(uri: str) -> Path:
    _, path = parse_storage_uri(uri)
    return Path(path)


def _artifact_uri(base_uri: str, created_at: datetime, root_job_id: str, dataset_id: str, suffix: str) -> str:
    base = base_uri.rstrip("/")
    day = created_at.strftime("%Y-%m-%d")
    safe_root = quote(root_job_id, safe="-_")
    safe_id = quote(dataset_id, safe="-_")
    return f"{base}/{day}/{safe_root}/{safe_id}{suffix}"


class LocalFileDatasetStorage:
    """Stores dataset files under ``base_uri`` on a local or shared POSIX filesystem."""

    def __init__(self, base_uri: str) -> None:
        self._base_uri = base_uri.rstrip("/")
        self._root = _local_path(self._base_uri)

    def parquet_uri(
        self,
        *,
        created_at: datetime,
        root_job_id: str,
        dataset_id: str,
    ) -> str:
        return _artifact_uri(self._base_uri, created_at, root_job_id, dataset_id, ".parquet")

    def buffer_uri(
        self,
        *,
        created_at: datetime,
        root_job_id: str,
        dataset_id: str,
    ) -> str:
        return _artifact_uri(self._base_uri, created_at, root_job_id, dataset_id, ".arrows")

    def write_chunks(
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
            return total, int(path.stat().st_size)
        except Exception:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            raise

    def append_chunks(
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

    def compact(self, uri: str) -> tuple[str, int]:
        ipc_path = _local_path(uri)
        if ipc_path.suffix != ".arrows":
            raise ValueError(f"compact requires an Arrow IPC buffer URI, got {uri!r}")
        pq_path = ipc_path.with_suffix(".parquet")
        if not ipc_path.exists():
            if pq_path.exists():
                return pq_path.as_uri(), int(pq_path.stat().st_size)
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
            return pq_path.as_uri(), int(pq_path.stat().st_size)
        except Exception:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            raise

    def read_page(
        self,
        uri: str,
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
        if path.suffix == ".arrows":
            return _read_arrow_ipc_page(path, columns, after_ord=after_ord, limit=limit)
        return _read_parquet_page(path, columns, after_ord=after_ord, limit=limit)

    def iter_chunks(
        self,
        uri: str,
        columns: Sequence[Mapping[str, Any]],
        *,
        chunk_size: int,
    ) -> Iterator[list[tuple[int, dict[str, Any]]]]:
        path = _local_path(uri)
        if not path.exists():
            return
        after = 0
        while True:
            page = self.read_page(uri, columns, after_ord=after, limit=chunk_size)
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

    def any_row_exists(self, uri: str) -> bool:
        path = _local_path(uri)
        if not path.exists():
            return False
        if path.suffix == ".arrows":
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
                artifact = full.as_uri()
                if artifact in active_uris:
                    continue
                try:
                    mtime = full.stat().st_mtime
                except FileNotFoundError:
                    continue
                if mtime <= cutoff_ts:
                    orphans.append(artifact)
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


def _page_batch_size(limit: int) -> int:
    return min(max(limit, _PAGE_BATCH_FLOOR), _PAGE_BATCH_CEILING)


def _extend_page(
    rows: list[dict[str, Any]],
    table: pa.Table,
    columns: Sequence[Mapping[str, Any]],
    *,
    after_ord: int,
    remaining: int,
) -> int:
    filtered = table.filter(pc.greater(table[ORD_COLUMN], after_ord))
    if filtered.num_rows == 0:
        return remaining
    if filtered.num_rows > remaining:
        filtered = filtered.slice(0, remaining)
    rows.extend(decode_arrow_table_rows(filtered, columns))
    return remaining - filtered.num_rows


def _read_parquet_page(
    path: Path,
    columns: Sequence[Mapping[str, Any]],
    *,
    after_ord: int,
    limit: int,
) -> list[dict[str, Any]]:
    pf = pq.ParquetFile(path)
    if pf.metadata is None or pf.metadata.num_rows == 0:
        return []
    names = pf.schema_arrow.names
    try:
        ord_index = names.index(ORD_COLUMN)
    except ValueError:
        ord_index = 0
    candidates: list[int] = []
    for rg_idx in range(pf.num_row_groups):
        rg_meta = pf.metadata.row_group(rg_idx)
        stats = rg_meta.column(ord_index).statistics
        if stats is not None and stats.has_min_max:
            if stats.max is not None and int(stats.max) <= after_ord:
                continue
        candidates.append(rg_idx)
    if not candidates:
        return []
    rows: list[dict[str, Any]] = []
    remaining = limit
    for batch in pf.iter_batches(
        batch_size=_page_batch_size(limit),
        row_groups=candidates,
    ):
        if batch.num_rows == 0:
            continue
        remaining = _extend_page(
            rows,
            pa.Table.from_batches([batch]),
            columns,
            after_ord=after_ord,
            remaining=remaining,
        )
        if remaining <= 0:
            break
    return rows


def _read_arrow_ipc_page(
    path: Path,
    columns: Sequence[Mapping[str, Any]],
    *,
    after_ord: int,
    limit: int,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    remaining = limit
    with ipc.open_stream(path) as reader:
        for batch in reader:
            if batch.num_rows == 0:
                continue
            ord_col = batch[ORD_COLUMN]
            if int(ord_col[-1].as_py()) <= after_ord:
                continue
            remaining = _extend_page(
                rows,
                pa.Table.from_batches([batch]),
                columns,
                after_ord=after_ord,
                remaining=remaining,
            )
            if remaining <= 0:
                break
    return rows
