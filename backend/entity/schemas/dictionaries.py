"""HTTP request and response shapes for Dictionarys."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_serializer

from backend.core.pagination import OffsetPage
from backend.core.time import Instant


class DictionaryEntryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    label: str | None = None
    active: bool = True


class DictionaryEntryOut(BaseModel):
    code: str
    label: str | None = None
    active: bool

    @model_serializer(mode="wrap")
    def _omit_empty_label(self, handler: Any) -> dict[str, Any]:
        data = handler(self)
        if data.get("label") is None:
            data.pop("label", None)
        return data


class DictionaryUsageOut(BaseModel):
    entity_id: str
    entity_name: str
    table_name: str
    attribute_name: str
    attribute_display_name: str | None = None
    version_id: str
    version: int
    publish_status: str
    behind: bool


class DictionaryOption(BaseModel):
    id: str
    name: str
    display_name: str
    deprecated_at: Instant | None = None


class DictionaryOptions(OffsetPage[DictionaryOption]):
    pass


class DictionaryOut(BaseModel):
    in_use: bool | None = Field(default=None, exclude_if=lambda value: value is None)
    id: str
    name: str
    display_name: str
    description: str | None = None
    revision: int
    deprecated_at: Instant | None = None
    entry_count: int
    entries: list[DictionaryEntryOut] | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )
    usages: list[DictionaryUsageOut] | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )
    created_at: Instant
    updated_at: Instant


class DictionaryReceipt(BaseModel):
    id: str


class DictionaryWriteResponse(BaseModel):
    dictionary: DictionaryOut | DictionaryReceipt


class DictionaryResponse(BaseModel):
    dictionary: DictionaryOut


class DictionaryListResponse(OffsetPage[DictionaryOut]):
    pass


class DictionaryCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    display_name: str
    description: str | None = None
    entries: list[DictionaryEntryIn]


class DictionaryPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: str | None = None
    description: str | None = None
    deprecated: bool | None = None
    entries: list[DictionaryEntryIn] | None = None
