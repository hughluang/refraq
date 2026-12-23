"""Type Mapping HTTP schemas."""

from __future__ import annotations

from typing import Literal

from backend.core.pagination import OffsetPage
from backend.core.time import Instant
from pydantic import BaseModel, Field

__all__ = [
    "TypeMappingListResponse",
    "TypeMappingOut",
    "TypeMappingPatchRequest",
    "TypeMappingReceipt",
    "TypeMappingWriteResponse",
]

TypeMappingOrigin = Literal["product", "job", "user"]
# Wire accepts closed-set members including unknown so the service can
# refuse unknown with TYPE_MAPPING_UNKNOWN_FORBIDDEN; operators PATCH onto
# the 12 non-unknown buckets (PATCHABLE_NORMALIZED_TYPES).
PatchableNormalizedType = Literal[
    "string",
    "integer",
    "number",
    "decimal",
    "boolean",
    "date",
    "timestamp",
    "time",
    "interval",
    "binary",
    "json",
    "array",
    "unknown",
]


class TypeMappingOut(BaseModel):
    id: str
    engine: str
    native_type: str
    normalized_type: str
    origin: TypeMappingOrigin
    created_at: Instant
    updated_at: Instant


class TypeMappingListResponse(OffsetPage[TypeMappingOut]):
    pass


class TypeMappingReceipt(BaseModel):
    id: str


class TypeMappingWriteResponse(BaseModel):
    mapping: TypeMappingOut | TypeMappingReceipt


class TypeMappingPatchRequest(BaseModel):
    normalized_type: PatchableNormalizedType = Field(...)
