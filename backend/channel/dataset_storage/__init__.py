"""External dataset storage."""

from __future__ import annotations

from backend.channel.dataset_storage.local import LocalFileDatasetStorage, parse_storage_uri
from backend.core.config import get_settings

__all__ = [
    "LocalFileDatasetStorage",
    "get_dataset_storage",
    "parse_storage_uri",
]


def get_dataset_storage() -> LocalFileDatasetStorage:
    uri = get_settings().channel_dataset_storage_uri
    parse_storage_uri(uri)
    return LocalFileDatasetStorage(uri)
