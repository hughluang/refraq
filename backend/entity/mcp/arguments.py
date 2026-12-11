"""Advertised Entity MCP input schemas and top-level argument rules.

``inputSchema`` is generated from these models. The host seam checks only the
top-level JSON types in ``FieldRule``. Range clamps, empty SQL, and filter
trees stay in the domain so those errors and access logs do not move.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.entity.schemas.data import FilterNode, SortSpec

Kind = Literal["string", "integer", "boolean", "object", "string_array", "scalar"]


@dataclass(frozen=True, slots=True)
class FieldRule:
    """One top-level JSON argument. ``integer`` rejects booleans."""

    kind: Kind
    required: bool = False
    missing_message: str | None = None
    type_message: str | None = None


class ListDomainsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ListEntitiesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query_text: str | None = Field(
        default=None,
        description="Case-insensitive substring matched against name, table_name, or description.",
    )
    domain_id: str | None = Field(
        default=None,
        min_length=1,
        description="Business Domain id from list_domains.",
    )
    include_subdomains: bool | None = Field(
        default=True,
        description="Include child domains when domain_id is set.",
    )
    uncategorized: bool | None = Field(
        default=False,
        description="When true, match only Entities with no domain.",
    )
    limit: int | None = Field(
        default=None, ge=1, le=200, description="Page size (default 50)."
    )
    offset: int | None = Field(
        default=None, ge=0, description="Zero-based offset."
    )


class DescribeEntityInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    table_name: str = Field(
        min_length=1,
        description="Entity table_name from discovery or references.",
    )


class ListDictionaryCodesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    table_name: str = Field(min_length=1, description="Entity table_name.")
    attribute: str = Field(
        min_length=1, description="Dictionary attribute name from describe_entity."
    )
    query_text: str | None = Field(
        default=None,
        description="Case-insensitive substring matched against code or label.",
    )
    limit: int | None = Field(
        default=None, ge=1, le=200, description="Page size (default 50)."
    )
    offset: int | None = Field(
        default=None, ge=0, description="Zero-based offset."
    )


class GetRowInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    table_name: str = Field(min_length=1, description="Entity table_name.")
    row_id: int | None = Field(
        default=None,
        ge=1,
        description="Internal row identifier.",
    )
    business_key: str | int | None = Field(
        default=None,
        description="Scalar value of the Entity's business_key attribute.",
    )


class QueryRowsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    table_name: str = Field(min_length=1, description="Entity table_name.")
    filters: FilterNode | None = Field(
        default=None,
        description="Filter tree using attributes and operators from describe_entity.",
    )
    fields: list[Annotated[str, Field(min_length=1)]] | None = Field(
        default=None,
        min_length=1,
        description="Visible attribute names (and optional row_id) to project; omit for all visible fields.",
    )
    sort: SortSpec | None = Field(
        default=None,
        description="Sort by row_id or a visible scalar attribute.",
    )
    limit: int | None = Field(
        default=None,
        ge=1,
        description="Page size (default 50).",
    )
    offset: int | None = Field(
        default=None,
        ge=0,
        description="Zero-based row offset.",
    )
    include_total: bool | None = Field(
        default=None,
        description="Ignored. Use total_mode.",
    )
    total_mode: Literal["none", "estimated", "exact"] | None = Field(
        default=None,
        description="none (default) returns has_more, estimated returns a planner row estimate, exact counts.",
    )
    after_row_id: int | None = Field(
        default=None,
        ge=1,
        description="Keyset cursor: null for the first page, then next_after_row_id.",
    )


class ValidateSqlInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sql: str = Field(
        min_length=1,
        description="Single read-only PostgreSQL statement referencing Entities by unqualified table_name.",
    )


class RunSqlInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sql: str = Field(
        min_length=1,
        description="Single read-only PostgreSQL statement referencing Entities by unqualified table_name.",
    )
    max_rows: int | None = Field(
        default=None,
        ge=1,
        description="Maximum rows to return, bounded by the site cap.",
    )


class SearchEntitiesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query_text: str = Field(
        min_length=1,
        max_length=2000,
        description="Business concept or natural-language search phrase.",
    )
    domain_id: str | None = Field(
        default=None,
        min_length=1,
        description="Business Domain id from list_domains.",
    )
    include_subdomains: bool | None = Field(
        default=True,
        description="Include child domains when domain_id is set.",
    )
    uncategorized: bool | None = Field(
        default=False,
        description="When true, search only Entities with no domain.",
    )
    limit: int | None = Field(
        default=None,
        ge=1,
        le=50,
        description="Maximum results to return (default 10).",
    )


LIST_DOMAINS_FIELDS: dict[str, FieldRule] = {}

LIST_ENTITIES_FIELDS: dict[str, FieldRule] = {
    "query_text": FieldRule("string", type_message="query_text must be a string"),
    "domain_id": FieldRule("string", type_message="domain_id must be a string"),
    "include_subdomains": FieldRule(
        "boolean", type_message="include_subdomains must be a boolean"
    ),
    "uncategorized": FieldRule(
        "boolean", type_message="uncategorized must be a boolean"
    ),
    "limit": FieldRule("integer", type_message="limit must be an integer"),
    "offset": FieldRule("integer", type_message="offset must be an integer"),
}

DESCRIBE_ENTITY_FIELDS: dict[str, FieldRule] = {
    "table_name": FieldRule(
        "string",
        required=True,
        missing_message="table_name is required",
        type_message="table_name must be a string",
    ),
}

LIST_DICTIONARY_CODES_FIELDS: dict[str, FieldRule] = {
    "table_name": FieldRule(
        "string",
        required=True,
        missing_message="table_name is required",
        type_message="table_name must be a string",
    ),
    "attribute": FieldRule(
        "string",
        required=True,
        missing_message="attribute is required",
        type_message="attribute must be a string",
    ),
    "query_text": FieldRule("string", type_message="query_text must be a string"),
    "limit": FieldRule("integer", type_message="limit must be an integer"),
    "offset": FieldRule("integer", type_message="offset must be an integer"),
}

GET_ROW_FIELDS: dict[str, FieldRule] = {
    "table_name": FieldRule(
        "string",
        required=True,
        missing_message="table_name is required",
        type_message="table_name must be a string",
    ),
    "row_id": FieldRule("integer", type_message="row_id must be an integer >= 1"),
    "business_key": FieldRule(
        "scalar", type_message="business_key must be a string or integer"
    ),
}

QUERY_ROWS_FIELDS: dict[str, FieldRule] = {
    "table_name": FieldRule(
        "string",
        required=True,
        missing_message="table_name is required",
        type_message="table_name must be a string",
    ),
    "filters": FieldRule("object", type_message="filters must be an object"),
    "fields": FieldRule(
        "string_array", type_message="fields must be an array of strings"
    ),
    "sort": FieldRule("object", type_message="sort must be an object"),
    "limit": FieldRule("integer", type_message="limit must be an integer"),
    "offset": FieldRule("integer", type_message="offset must be an integer"),
    "include_total": FieldRule(
        "boolean", type_message="include_total must be a boolean"
    ),
    "total_mode": FieldRule(
        "string", type_message="total_mode must be none, estimated, or exact"
    ),
    "after_row_id": FieldRule(
        "integer", type_message="after_row_id must be an integer"
    ),
}

VALIDATE_SQL_FIELDS: dict[str, FieldRule] = {
    "sql": FieldRule(
        "string",
        required=True,
        missing_message="sql is required",
        type_message="sql must be a string",
    ),
}

RUN_SQL_FIELDS: dict[str, FieldRule] = {
    "sql": FieldRule(
        "string",
        required=True,
        missing_message="sql is required",
        type_message="sql must be a string",
    ),
    "max_rows": FieldRule(
        "integer", type_message="max_rows must be an integer >= 1"
    ),
}

SEARCH_ENTITIES_FIELDS: dict[str, FieldRule] = {
    "query_text": FieldRule(
        "string",
        required=True,
        missing_message="query_text is required",
        type_message="query_text must be a string",
    ),
    "domain_id": FieldRule("string", type_message="domain_id must be a string"),
    "include_subdomains": FieldRule(
        "boolean", type_message="include_subdomains must be a boolean"
    ),
    "uncategorized": FieldRule(
        "boolean", type_message="uncategorized must be a boolean"
    ),
    "limit": FieldRule(
        "integer", type_message="limit must be an integer from 1 through 50"
    ),
}
