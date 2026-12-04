"""Abstract interface and URI helpers for external channel dataset storage."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from datetime import datetime
from typing import Any
from urllib.parse import quote, unquote, urlparse

__all__ = [
    "DatasetStorageBackend",
    "arrow_ipc_uri_for",
    "parquet_uri_for",
    "parse_storage_uri",
]


def parquet_uri_for(
    base_uri: str,
    *,
    created_at: datetime,
    root_job_id: str,
    dataset_id: str,
) -> str:
    base = base_uri.rstrip("/")
    day = created_at.strftime("%Y-%m-%d")
    safe_root = quote(root_job_id, safe="-_")
    safe_id = quote(dataset_id, safe="-_")
    return f"{base}/{day}/{safe_root}/{safe_id}.parquet"


def arrow_ipc_uri_for(
    base_uri: str,
    *,
    created_at: datetime,
    root_job_id: str,
    dataset_id: str,
) -> str:
    base = base_uri.rstrip("/")
    day = created_at.strftime("%Y-%m-%d")
    safe_root = quote(root_job_id, safe="-_")
    safe_id = quote(dataset_id, safe="-_")
    return f"{base}/{day}/{safe_root}/{safe_id}.arrows"


def parse_storage_uri(uri: str) -> tuple[str, str]:
    parsed = urlparse(uri)
    if parsed.scheme == "file":
        return "file", unquote(parsed.path)
    if parsed.scheme == "s3":
        return "s3", uri
    raise ValueError(f"Unsupported dataset storage URI scheme: {parsed.scheme!r}")


class DatasetStorageBackend(ABC):
    """Storage driver for externalized channel datasets (Parquet & Arrow IPC)."""

    @abstractmethod
    def write_parquet_chunks(
        self,
        uri: str,
        columns: Sequence[Any],
        chunks: Iterable[Sequence[Sequence[Any]]],
        *,
        on_chunk_size: Callable[[int], None] | None = None,
    ) -> tuple[int, int]:
        """Stream chunks into a Zstd Parquet file. Returns ``(row_count, size_bytes)``."""

    @abstractmethod
    def append_arrow_ipc_chunks(
        self,
        uri: str,
        columns: Sequence[Any],
        chunks: Iterable[Sequence[Sequence[Any]]],
        *,
        start_ord: int,
        on_chunk_size: Callable[[int], None] | None = None,
    ) -> tuple[int, int]:
        """Append chunks to a single Arrow IPC Stream file. Returns ``(new_total_rows, size_bytes)``."""

    @abstractmethod
    def seal_arrow_ipc_to_parquet(
        self,
        ipc_uri: str,
        parquet_uri: str,
    ) -> int:
        """Compact an Arrow IPC Stream file into a Zstd Parquet file and remove the IPC file."""

    @abstractmethod
    def read_keyset_page(
        self,
        uri: str,
        storage_kind: str,
        columns: Sequence[Mapping[str, Any]],
        *,
        after_ord: int,
        limit: int,
    ) -> list[dict[str, Any]]:
        """Read up to ``limit`` rows with ``_ord > after_ord`` in ``_ord`` order."""

    @abstractmethod
    def iter_chunks(
        self,
        uri: str,
        storage_kind: str,
        columns: Sequence[Mapping[str, Any]],
        *,
        chunk_size: int,
    ) -> Iterator[list[tuple[int, dict[str, Any]]]]:
        """Stream rows in ``_ord`` order as ``[(ord, row_dict), ...]`` pages."""

    @abstractmethod
    def any_row_exists(self, uri: str, storage_kind: str) -> bool:
        """True when the dataset artifact exists and holds at least one row."""

    @abstractmethod
    def delete(self, uri: str) -> None:
        """Delete the artifact at ``uri`` if it exists."""

    @abstractmethod
    def list_orphan_uris(
        self,
        active_uris: set[str],
        *,
        grace_before: datetime,
    ) -> list[str]:
        """Return dataset artifact URIs older than ``grace_before`` not in ``active_uris``."""
