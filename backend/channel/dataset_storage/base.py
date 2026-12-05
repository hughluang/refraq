"""Dataset file storage seam and URI parsing.

Callers address artifacts by URI. File layout, Parquet row groups, and Arrow
IPC framing stay inside the local adapter.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from datetime import datetime
from typing import Any
from urllib.parse import unquote, urlparse

__all__ = [
    "DatasetStorage",
    "parse_storage_uri",
]


def parse_storage_uri(uri: str) -> tuple[str, str]:
    parsed = urlparse(uri)
    if parsed.scheme == "file":
        return "file", unquote(parsed.path)
    raise ValueError(
        f"Unsupported dataset storage URI scheme: {parsed.scheme!r}. "
        "Channel datasets use a shared file:// volume."
    )


class DatasetStorage(ABC):
    """File-backed channel datasets addressed by URI."""

    @abstractmethod
    def parquet_uri(
        self,
        *,
        created_at: datetime,
        root_job_id: str,
        dataset_id: str,
    ) -> str:
        """URI for a sealed dataset file."""

    @abstractmethod
    def buffer_uri(
        self,
        *,
        created_at: datetime,
        root_job_id: str,
        dataset_id: str,
    ) -> str:
        """URI for a run-scoped append buffer."""

    @abstractmethod
    def write_chunks(
        self,
        uri: str,
        columns: Sequence[Any],
        chunks: Iterable[Sequence[Sequence[Any]]],
        *,
        on_chunk_size: Callable[[int], None] | None = None,
    ) -> tuple[int, int]:
        """Write chunks to ``uri``. Returns ``(row_count, size_bytes)``."""

    @abstractmethod
    def append_chunks(
        self,
        uri: str,
        columns: Sequence[Any],
        chunks: Iterable[Sequence[Sequence[Any]]],
        *,
        start_ord: int,
        on_chunk_size: Callable[[int], None] | None = None,
    ) -> tuple[int, int]:
        """Append chunks to ``uri``. Returns ``(new_total_rows, size_bytes)``."""

    @abstractmethod
    def compact(self, uri: str) -> tuple[str, int]:
        """Write a sealed file for ``uri`` and return ``(new_uri, size_bytes)``.

        Does not delete ``uri``. The caller deletes it after the registry row
        points at ``new_uri``.
        """

    @abstractmethod
    def read_page(
        self,
        uri: str,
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
        columns: Sequence[Mapping[str, Any]],
        *,
        chunk_size: int,
    ) -> Iterator[list[tuple[int, dict[str, Any]]]]:
        """Stream rows in ``_ord`` order as ``[(ord, row_dict), ...]`` pages."""

    @abstractmethod
    def any_row_exists(self, uri: str) -> bool:
        """True when the artifact exists and holds at least one row."""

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
        """Return artifact URIs older than ``grace_before`` not in ``active_uris``."""
