"""External dataset storage backend factory and URI helpers."""

from __future__ import annotations

from backend.channel.dataset_storage.base import (
    DatasetStorageBackend,
    arrow_ipc_uri_for,
    parquet_uri_for,
    parse_storage_uri,
)
from backend.channel.dataset_storage.local import LocalFileDatasetStorage
from backend.channel.dataset_storage.s3 import S3DatasetStorage
from backend.core.config import get_settings

__all__ = [
    "DatasetStorageBackend",
    "LocalFileDatasetStorage",
    "S3DatasetStorage",
    "arrow_ipc_uri_for",
    "get_dataset_storage",
    "parquet_uri_for",
    "parse_storage_uri",
]


def get_dataset_storage() -> DatasetStorageBackend:
    uri = get_settings().channel_dataset_storage_uri
    scheme, _ = parse_storage_uri(uri)
    if scheme == "file":
        return LocalFileDatasetStorage(uri)
    if scheme == "s3":
        return S3DatasetStorage(uri)
    raise ValueError(f"Unsupported dataset storage URI: {uri!r}")
