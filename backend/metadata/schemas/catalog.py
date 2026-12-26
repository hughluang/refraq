"""Catalog browse, semantics, and join API schemas."""

from __future__ import annotations

from backend.core.pagination import OffsetPage
from backend.core.time import Instant
from backend.metadata.catalog.object_category import ObjectCategory
from backend.metadata.mirrors.schemas import SnapshotSlotHolder
from typing import Literal

from pydantic import BaseModel, Field

__all__ = [
    "CatalogColumnOut",
    "CatalogColumnResponse",
    "CatalogColumnSearchResponse",
    "CatalogColumnsSemanticsBatchRequest",
    "CatalogColumnsSemanticsBatchResponse",
    "CatalogColumnSemanticsBatchItem",
    "CatalogDdlResponse",
    "CatalogForeignKeyOut",
    "CatalogIndexOut",
    "CatalogMirrorSettingResponse",
    "CatalogMirrorTableListResponse",
    "CatalogObjectListResponse",
    "CatalogObjectOut",
    "CatalogObjectResponse",
    "CatalogObjectSearchResponse",
    "ColumnSemanticsModel",
    "ColumnSemanticsPatchRequest",
    "EnumCatalogEntry",
    "JoinBatchResponse",
    "JoinBatchUpsertRequest",
    "JoinListResponse",
    "JoinOut",
    "JoinPathHopOut",
    "JoinPathOut",
    "JoinPathResponse",
    "JoinPatchRequest",
    "JoinResponse",
    "JoinUpsertRequest",
    "ObjectCategory",
    "ObjectSemanticsPatchRequest",
    "SemanticsChangeListResponse",
    "SemanticsChangeOut",
    "SemanticSource",
]

SemanticSource = Literal["mcp", "user_input"]


class ColumnSemanticsModel(BaseModel):
    semantic_type: str | None = None
    value_pattern: str | None = None
    unit: str | None = None


class EnumCatalogEntry(BaseModel):
    code: str
    label: str
    description: str | None = None


class CatalogColumnOut(BaseModel):
    id: str
    locator_key: str
    name: str
    data_type: str
    nullable: bool
    default_value: str | None = None
    comment: str | None = None
    business_name: str | None = None
    business_description: str | None = None
    column_semantics: ColumnSemanticsModel | None = None
    enum_catalog: list[EnumCatalogEntry] | None = None
    semantic_source: SemanticSource | str | None = None
    field_kind: str = "column"
    ordinal: int = 0
    is_present: bool = True
    normalized_type: str | None = None


class CatalogForeignKeyOut(BaseModel):
    name: str
    columns: list[str]
    ref_schema: str
    ref_table: str
    ref_columns: list[str]
    is_present: bool = True
    ref_object_id: str | None = None


class CatalogIndexOut(BaseModel):
    name: str
    columns: list[str]
    is_unique: bool
    is_present: bool = True


class CatalogMirrorOut(BaseModel):
    status: str | None = Field(default=None,exclude_if=lambda value:value is None)
    delete_token: str | None = Field(default=None, exclude_if=lambda value: value is None)
    deletion_pending: bool = Field(default=False, exclude_if=lambda value: not value)
    enabled: bool
    can_enable: bool
    can_disable: bool
    mirror_id: str | None


class CatalogMirrorSettingResponse(BaseModel):
    mirror: CatalogMirrorOut
    operation_id: str | None


class CatalogMirrorTable(BaseModel):
    object_id: str
    source_id: str
    source_key: str
    source_name: str
    qualified_table: str
    storage_destination: str
    source_size_bytes: int | None
    estimated_rows: int | None
    mirror: CatalogMirrorOut | None
    snapshot_holder: SnapshotSlotHolder | None
    publication_wait: SnapshotSlotHolder | None = None


class CatalogMirrorTableListResponse(OffsetPage[CatalogMirrorTable]):
    pass


class CatalogSourceOut(BaseModel):
    id: str
    key: str
    name: str
    engine: str | None


class CatalogSourceListResponse(OffsetPage[CatalogSourceOut]):
    pass


class CatalogObjectOut(BaseModel):
    mirror: CatalogMirrorOut | None = None
    source: CatalogSourceOut | None = None
    id: str
    locator_key: str
    source_id: str
    object_type: str
    schema_name: str
    name: str
    comment: str | None = None
    primary_key: list[str] | None = None
    business_name: str | None = None
    business_description: str | None = None
    object_category: ObjectCategory | str | None = None
    grain_description: str | None = None
    business_primary_key: list[str] | None = None
    evidence_summary: list[str] | None = None
    open_questions: list[str] | None = None
    semantic_source: SemanticSource | str | None = None
    business_semantics_ready: bool = False
    semantics_updated_at: Instant | None = None
    columns: list[CatalogColumnOut] = Field(default_factory=list)
    foreign_keys: list[CatalogForeignKeyOut] = Field(default_factory=list)
    indexes: list[CatalogIndexOut] = Field(default_factory=list)
    ddl: str | None = None
    is_present: bool = True
    collected_at: Instant | None = None
    source_size_bytes: int | None = None
    estimated_rows: int | None = None


class CatalogObjectListResponse(OffsetPage[CatalogObjectOut]):
    pass


class CatalogObjectSearchResponse(BaseModel):
    items: list[CatalogObjectOut]
    limit: int
    offset: int
    rank_mode: Literal["vector", "lexical"]
    truncated: bool


class CatalogColumnSearchResponse(BaseModel):
    items: list[CatalogColumnOut]
    limit: int
    offset: int
    rank_mode: Literal["vector", "lexical"]
    truncated: bool


class CatalogObjectResponse(BaseModel):
    object: CatalogObjectOut


class CatalogColumnResponse(BaseModel):
    column: CatalogColumnOut


class CatalogDdlResponse(BaseModel):
    id: str
    ddl: str | None


class ObjectSemanticsPatchRequest(BaseModel):
    business_name: str | None = None
    business_description: str | None = None
    object_category: ObjectCategory | None = None
    grain_description: str | None = None
    business_primary_key: list[str] | None = None
    evidence_summary: list[str] | None = None
    open_questions: list[str] | None = None


class ColumnSemanticsPatchRequest(BaseModel):
    business_name: str | None = None
    business_description: str | None = None
    column_semantics: ColumnSemanticsModel | None = None
    enum_catalog: list[EnumCatalogEntry] | None = None


class CatalogColumnSemanticsBatchItem(BaseModel):
    column_name: str
    business_name: str | None = None
    business_description: str | None = None
    column_semantics: ColumnSemanticsModel | None = None
    enum_catalog: list[EnumCatalogEntry] | None = None


class CatalogColumnsSemanticsBatchRequest(BaseModel):
    columns: list[CatalogColumnSemanticsBatchItem]


class CatalogColumnsSemanticsBatchResponse(BaseModel):
    object: CatalogObjectOut
    updated_count: int
    requested_count: int
    skipped_columns: list[dict] = Field(default_factory=list)


class JoinUpsertRequest(BaseModel):
    from_column_id: str
    to_column_id: str
    evidence: str
    join_kind: str | None = "INNER"
    join_expression: str | None = None


class JoinBatchUpsertRequest(BaseModel):
    joins: list[JoinUpsertRequest]


class JoinPatchRequest(BaseModel):
    evidence: str
    join_kind: str | None = "INNER"
    join_expression: str | None = None


class JoinOut(BaseModel):
    id: str
    from_column_id: str
    to_column_id: str
    from_column_locator_key: str | None = None
    to_column_locator_key: str | None = None
    evidence: str
    join_kind: str = "INNER"
    join_expression: str | None = None
    created_by_user_id: str | None = None
    created_at: Instant
    is_rejected: bool = False
    rejected_at: Instant | None = None
    rejected_by_user_id: str | None = None


class JoinListResponse(OffsetPage[JoinOut]):
    pass


class JoinResponse(BaseModel):
    join: JoinOut


class JoinBatchResponse(BaseModel):
    created_count: int
    already_known_count: int
    rejected_count: int
    items: list[JoinOut]


class JoinPathHopOut(BaseModel):
    from_column_id: str
    to_column_id: str
    from_column_locator_key: str | None = None
    to_column_locator_key: str | None = None
    join_id: str
    join_kind: str
    join_expression: str | None = None
    evidence: str


class JoinPathOut(BaseModel):
    target_object_id: str | None = None
    target_column_id: str | None = None
    hops: list[JoinPathHopOut]
    path_summary: str


class JoinPathResponse(BaseModel):
    paths_found: int
    paths: list[JoinPathOut]
    direct_joins: list[JoinOut] = Field(default_factory=list)
    reason: str | None = None
    rank_mode: Literal["vector", "lexical"] | None = None


class SemanticsChangeOut(BaseModel):
    id: str
    object_id: str
    column_id: str | None = None
    column_name: str | None = None
    field_name: str
    old_value: object | None = None
    new_value: object | None = None
    semantic_source: str
    actor_user_id: str | None = None
    actor_display_name: str | None = None
    created_at: Instant


class SemanticsChangeListResponse(OffsetPage[SemanticsChangeOut]):
    pass
