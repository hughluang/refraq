"""HTTP request and response shapes for Entity Data API discovery and schema."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.entity.attribute_type.operators import SUPPORTED_OPERATORS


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
    access_patterns: list[str] = Field(default_factory=list)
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


def _drop_default(schema: dict[str, Any]) -> None:
    """Keep an optional operand out of the advertised default so callers send it."""
    schema.pop("default", None)


class FilterLeaf(BaseModel):
    """One comparison. ``is_null`` and ``is_not_null`` omit ``value``."""

    model_config = ConfigDict(extra="forbid")

    field: str = Field(
        min_length=1,
        description="Attribute name from describe_entity, or row_id.",
    )
    op: str = Field(
        min_length=1,
        description="Operator advertised for this attribute.",
        json_schema_extra={"enum": list(SUPPORTED_OPERATORS)},
    )
    value: Any = Field(
        default=None,
        description=(
            "Operand. Required except for is_null and is_not_null, which omit value. "
            "between takes [low, high]. in, not_in, has_any_keys, and has_all_keys "
            "take a non-empty array."
        ),
        json_schema_extra=_drop_default,
    )


class FilterAll(BaseModel):
    model_config = ConfigDict(extra="forbid")

    all: list["FilterNode"] = Field(min_length=1)


class FilterAny(BaseModel):
    model_config = ConfigDict(extra="forbid")

    any: list["FilterNode"] = Field(min_length=1)


class FilterNot(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    not_: "FilterNode" = Field(alias="not")


FilterNode = FilterLeaf | FilterAll | FilterAny | FilterNot
FilterAll.model_rebuild()
FilterAny.model_rebuild()
FilterNot.model_rebuild()


class SortSpec(BaseModel):
    """One sort key. ``field`` is ``row_id`` or a visible scalar attribute."""

    model_config = ConfigDict(extra="forbid")

    field: str = Field(min_length=1)
    direction: Literal["asc", "desc"]


class EntityDataGetRequest(BaseModel):
    """HTTP get body. OpenAPI only; the route still parses JSON after permission."""

    model_config = ConfigDict(extra="forbid")

    row_id: int | None = Field(default=None, ge=1)
    business_key: str | int | None = None
    narrow: SchemaNarrowIn | None = None
    resolve_references: bool = False
    include_clear_user_fields: bool = False


class EntityDataQueryRequest(BaseModel):
    """HTTP query body. OpenAPI only; the route still parses JSON after permission."""

    model_config = ConfigDict(extra="forbid")

    filters: FilterNode | None = None
    fields: list[str] | None = None
    sort: SortSpec | None = None
    limit: int | None = None
    offset: int | None = None
    include_total: bool | None = None
    total_mode: Literal["none", "estimated", "exact"] | None = None
    after_row_id: int | None = None
    narrow: SchemaNarrowIn | None = None
    resolve_references: bool = False
    include_clear_user_fields: bool = False
