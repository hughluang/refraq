"""HTTP request and response shapes for Entity Data API discovery and schema."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class DomainBreadcrumbOut(BaseModel):
    id: str
    name: str


class DomainRefOut(BaseModel):
    id: str
    name: str
    path: list[DomainBreadcrumbOut]


class TagOut(BaseModel):
    id: str
    name: str


class EntityDataDomainsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EntityDataDomainItemOut(BaseModel):
    id: str
    name: str
    description: str | None = None
    parent_id: str | None = None
    path: list[DomainBreadcrumbOut]
    direct_entity_count: int
    entity_count: int


class EntityDataDomainsResponse(BaseModel):
    items: list[EntityDataDomainItemOut]
    uncategorized_entity_count: int


class EntityDataEntitiesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    domain_id: str | None = None
    include_subdomains: bool | None = True
    uncategorized: bool | None = False
    query_text: str | None = None
    limit: int | None = Field(default=None, ge=1, le=200)
    offset: int | None = Field(default=None, ge=0)


class EntityDataEntityItemOut(BaseModel):
    entity_id: str
    table_name: str
    name: str
    description: str
    business_key: str | None = None
    title_attribute: str | None = None
    domain: DomainRefOut | None = None
    tags: list[TagOut]


class EntityDataEntitiesResponse(BaseModel):
    items: list[EntityDataEntityItemOut]
    total: int
    limit: int
    offset: int


class DictionaryCodesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    attribute: str = Field(min_length=1)
    query_text: str | None = None
    limit: int | None = Field(default=None, ge=1, le=200)
    offset: int | None = Field(default=None, ge=0)


class DictionaryCodeOut(BaseModel):
    code: str
    label: str | None = None
    writable: bool


class DictionaryCodesResponse(BaseModel):
    items: list[DictionaryCodeOut]
    total: int
    limit: int
    offset: int


class SchemaNarrowIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["user", "role", "group"]
    id: str | None = None


class EntityDataSchemaRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    narrow: SchemaNarrowIn | None = None


class SchemaEntityOut(BaseModel):
    id: str
    table_name: str
    name: str
    description: str
    writable: bool


class SchemaHeadOut(BaseModel):
    version_id: str
    version: int


class SchemaRowIdOut(BaseModel):
    type: str
    operators: list[str]


class SchemaReferenceTargetOut(BaseModel):
    entity_id: str
    name: str
    table_name: str
    business_key: str | None = None
    title_attribute: str | None = None


class SchemaDictionaryOut(BaseModel):
    id: str
    name: str
    display_name: str
    deprecated: bool


class SchemaPresentationLevelOut(BaseModel):
    key: str
    mode: str | dict[str, Any]


class SchemaPresentationOut(BaseModel):
    row_varying: bool
    levels: list[SchemaPresentationLevelOut]
    may_be_withheld: bool


class SchemaAttributeOut(BaseModel):
    name: str
    display_name: str | None = None
    type: str
    required: bool
    unique: bool
    indexed: bool
    business_key: bool
    description: str | None = None
    config: dict[str, Any]
    operators: list[str]
    upsert_key: bool
    target: SchemaReferenceTargetOut | None = None
    dictionary: SchemaDictionaryOut | None = None
    codes: list[DictionaryCodeOut] | None = None
    codes_truncated: bool | None = None
    attribute_id: str | None = None
    presentation: SchemaPresentationOut | None = None
    writable: bool | None = None


class SchemaLimitsOut(BaseModel):
    page_limit_default: int
    page_limit_max: int
    filter_leaves_max: int
    filter_depth_max: int
    filter_in_values_max: int
    row_write_max: int


class SchemaAccessOut(BaseModel):
    policy_revision: int
    narrowed: bool


class InboundReferenceOut(BaseModel):
    entity_id: str
    table_name: str
    entity_name: str
    attribute: str
    attribute_display_name: str | None = None


class EntityDataSchemaResponse(BaseModel):
    entity: SchemaEntityOut
    head: SchemaHeadOut
    row_id: SchemaRowIdOut
    business_key: str | None = None
    title_attribute: str | None = None
    attributes: list[SchemaAttributeOut]
    limits: SchemaLimitsOut
    withheld_field: str | None = None
    access: SchemaAccessOut
    inbound_references: list[InboundReferenceOut]
