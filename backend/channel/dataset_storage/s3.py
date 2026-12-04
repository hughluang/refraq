"""S3 / S3-compatible object storage adapter for channel datasets."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from datetime import datetime
from typing import Any

from backend.channel.dataset_storage.base import DatasetStorageBackend

__all__ = ["S3DatasetStorage"]


class S3DatasetStorage(DatasetStorageBackend):
    """Placeholder S3/MinIO storage backend selected by ``s3://`` URI.

    Implements the same ``DatasetStorageBackend`` contract as
    ``LocalFileDatasetStorage`` for multi-worker distributed deployments.
    """

    def __init__(self, base_uri: str) -> None:
        return

    def _not_configured(self) -> RuntimeError:
        return RuntimeError(
            "S3 dataset storage backend requires fsspec/s3fs or pyarrow S3FileSystem configuration"
        )

    def write_parquet_chunks(
        self,
        uri: str,
        columns: Sequence[Any],
        chunks: Iterable[Sequence[Sequence[Any]]],
        *,
        on_chunk_size: Callable[[int], None] | None = None,
    ) -> tuple[int, int]:
        raise self._not_configured()

    def append_arrow_ipc_chunks(
        self,
        uri: str,
        columns: Sequence[Any],
        chunks: Iterable[Sequence[Sequence[Any]]],
        *,
        start_ord: int,
        on_chunk_size: Callable[[int], None] | None = None,
    ) -> tuple[int, int]:
        raise self._not_configured()

    def seal_arrow_ipc_to_parquet(self, ipc_uri: str, parquet_uri: str) -> int:
        raise self._not_configured()

    def read_keyset_page(
        self,
        uri: str,
        storage_kind: str,
        columns: Sequence[Mapping[str, Any]],
        *,
        after_ord: int,
        limit: int,
    ) -> list[dict[str, Any]]:
        raise self._not_configured()

    def iter_chunks(
        self,
        uri: str,
        storage_kind: str,
        columns: Sequence[Mapping[str, Any]],
        *,
        chunk_size: int,
    ) -> Iterator[list[tuple[int, dict[str, Any]]]]:
        raise self._not_configured()

    def any_row_exists(self, uri: str, storage_kind: str) -> bool:
        raise self._not_configured()

    def delete(self, uri: str) -> None:
        raise self._not_configured()

    def list_orphan_uris(
        self,
        active_uris: set[str],
        *,
        grace_before: datetime,
    ) -> list[str]:
        raise self._not_configured()
