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

    query_text: str | None = None
    domain_id: str | None = Field(default=None, min_length=1)
    include_subdomains: bool | None = True
    uncategorized: bool | None = False
    limit: int | None = Field(default=None, ge=1, le=200)
    offset: int | None = Field(default=None, ge=0)


class DescribeEntityInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    table_name: str = Field(min_length=1)


class ListDictionaryCodesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    table_name: str = Field(min_length=1)
    attribute: str = Field(min_length=1)
    query_text: str | None = None
    limit: int | None = Field(default=None, ge=1, le=200)
    offset: int | None = Field(default=None, ge=0)


class GetRowInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    table_name: str = Field(min_length=1)
    row_id: int | None = Field(default=None, ge=1)
    business_key: str | int | None = Field(
        default=None,
        description="Scalar value of the business-key attribute. Not an object.",
    )


class QueryRowsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    table_name: str = Field(min_length=1)
    filters: FilterNode | None = None
    fields: list[Annotated[str, Field(min_length=1)]] | None = Field(
        default=None, min_length=1
    )
    sort: SortSpec | None = None
    limit: int | None = Field(default=None, ge=1)
    offset: int | None = Field(default=None, ge=0)
    include_total: bool | None = None
    after_row_id: int | None = Field(default=None, ge=1)


class ValidateSqlInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sql: str = Field(min_length=1)


class RunSqlInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sql: str = Field(min_length=1)
    max_rows: int | None = Field(default=None, ge=1)


class SearchEntitiesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query_text: str = Field(min_length=1, max_length=2000)
    domain_id: str | None = Field(default=None, min_length=1)
    include_subdomains: bool | None = True
    uncategorized: bool | None = False
    limit: int | None = Field(default=None, ge=1, le=50)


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
