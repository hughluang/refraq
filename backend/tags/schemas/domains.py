"""HTTP schemas for Business Domains and Domain Panorama."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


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
    name: str
    description: str | None = None
    parent_id: str | None = None
    sort_order: int = 0


class DomainPatchRequest(BaseModel):
    name: str | None = None
    description: str | None = None
    parent_id: str | None = None
    sort_order: int | None = None


class DomainResponse(BaseModel):
    domain: DomainOut


class PanoramaEntityOut(BaseModel):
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


class PanoramaChannelOut(BaseModel):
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


class PanoramaEdgeOut(BaseModel):
    channel_id: str
    entity_id: str
    role: Literal["write", "read"]


class PanoramaEntityReferenceOut(BaseModel):
    entity_id: str
    attribute_name: str
    attribute_display_name: str | None
    target_entity_id: str


class PanoramaChannelCallOut(BaseModel):
    channel_id: str
    target_channel_id: str


class DomainPanoramaResponse(BaseModel):
    domain: DomainOut
    path: list[DomainBreadcrumbOut] = Field(default_factory=list)
    subdomains: list[DomainOut] = Field(default_factory=list)
    entities: list[PanoramaEntityOut] = Field(default_factory=list)
    channels: list[PanoramaChannelOut] = Field(default_factory=list)
    edges: list[PanoramaEdgeOut] = Field(default_factory=list)
    entity_references: list[PanoramaEntityReferenceOut]
    channel_calls: list[PanoramaChannelCallOut]
