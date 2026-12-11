"""HTTP schemas for Business Domains, Relations, Couplings, and Transfer."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class DomainBreadcrumbOut(BaseModel):
    id: str
    name: str


class DomainOut(BaseModel):
    id: str
    name: str
    description: str | None = None
    parent_id: str | None = None
    sort_order: int = 0
    created_at: datetime
    updated_at: datetime


class DomainTreeNodeOut(BaseModel):
    id: str
    name: str
    description: str | None = None
    parent_id: str | None = None
    sort_order: int = 0
    depth: int
    path: list[DomainBreadcrumbOut] = Field(default_factory=list)
    direct_entity_count: int = 0
    direct_channel_count: int = 0
    entity_count: int = 0
    channel_count: int = 0
    children: list[DomainTreeNodeOut] = Field(default_factory=list)


DomainTreeNodeOut.model_rebuild()


class DomainTreeResponse(BaseModel):
    domains: list[DomainTreeNodeOut]
    uncategorized_entity_count: int = 0
    uncategorized_channel_count: int = 0


class DomainCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    description: str | None = None
    parent_id: str | None = None


class DomainPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    description: str | None = None
    parent_id: str | None = None


class DomainReorderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    parent_id: str | None = None
    ordered_ids: list[str]


class DomainReorderResponse(BaseModel):
    domains: list[DomainOut]


class DomainResponse(BaseModel):
    domain: DomainOut


class DomainTransferRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_domain_id: str | None = None
    move_subdomains: bool
    move_entities: bool
    move_channels: bool
    delete_source: bool


class DomainTransferResponse(BaseModel):
    moved_subdomain_count: int
    moved_entity_count: int
    moved_channel_count: int
    deleted: bool


class RelationEntityOut(BaseModel):
    id: str
    name: str
    table_name: str
    description: str
    domain_id: str | None = None
    in_domain: bool
    domain: DomainBreadcrumbOut | None
    status: Literal["not_serving", "serving", "deprecated"]
    publish_status: Literal["unpublished", "publishing", "published"] | None = None
    version: int | None = None
    attribute_count: int = 0


class RelationChannelOut(BaseModel):
    id: str
    name: str
    description: str | None = None
    active: bool
    domain_id: str | None = None
    in_domain: bool
    domain: DomainBreadcrumbOut | None
    effective_trigger_type: str | None = None
    published_version_number: int | None = None
    draft_ahead: bool = True
    failure_streak: int = 0
    persistently_failing: bool = False


class RelationEdgeOut(BaseModel):
    channel_id: str
    entity_id: str
    role: Literal["write", "read"]


class RelationEntityReferenceOut(BaseModel):
    entity_id: str
    attribute_name: str
    attribute_display_name: str | None
    target_entity_id: str


class RelationChannelCallOut(BaseModel):
    channel_id: str
    target_channel_id: str


class DomainRelationsResponse(BaseModel):
    domain: DomainOut
    path: list[DomainBreadcrumbOut] = Field(default_factory=list)
    entities: list[RelationEntityOut] = Field(default_factory=list)
    channels: list[RelationChannelOut] = Field(default_factory=list)
    edges: list[RelationEdgeOut] = Field(default_factory=list)
    entity_references: list[RelationEntityReferenceOut] = Field(default_factory=list)
    channel_calls: list[RelationChannelCallOut] = Field(default_factory=list)
    isolated_entity_count: int = 0
    isolated_channel_count: int = 0


class DomainCouplingOut(BaseModel):
    source_domain_id: str
    target_domain_id: str
    entity_reference_count: int = 0
    channel_read_count: int = 0
    channel_write_count: int = 0
    channel_call_count: int = 0


class DomainCouplingsResponse(BaseModel):
    couplings: list[DomainCouplingOut] = Field(default_factory=list)


class LandscapeDomainOut(BaseModel):
    id: str
    name: str
    parent_id: str | None


class LandscapeAssetOut(BaseModel):
    id: str
    name: str
    description: str | None
    kind: Literal["entity", "channel"]
    domain_id: str | None
    status: Literal["serving", "not_serving", "active", "inactive", "draft"]


class LandscapeActivityOut(BaseModel):
    id: str
    calls_7d: int = 0
    row_estimate: int | None = None
    runs_7d: int = 0
    rows_written_7d: int = 0


class LandscapeEdgeOut(BaseModel):
    source: str
    target: str
    kind: Literal["reference", "read", "write", "call"]
    attributes: list[str]


class DomainLandscapeResponse(BaseModel):
    domains: list[LandscapeDomainOut]
    assets: list[LandscapeAssetOut]
    edges: list[LandscapeEdgeOut]


class DomainLandscapeActivityResponse(BaseModel):
    assets: list[LandscapeActivityOut]
