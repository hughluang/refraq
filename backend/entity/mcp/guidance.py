"""English Entity MCP server instructions and tool descriptions."""

from __future__ import annotations

SERVER_INSTRUCTIONS = """\
Refraq Entity MCP is the read-only face for Business Entity data the current user can read.

Workflow: call list_entities to discover Entities, describe_entity to see the attributes you can use, validate_sql to check a statement, then run_sql to execute it.

Join Entities on the declared references returned by describe_entity. Do not guess join keys from column names.

Masked columns group and filter on masked values, not on the underlying values.

Withheld cells are NULL and are listed in __withheld.

This face does not write Entity data, change definitions, or read the Change Log.
"""

TOOL_DESCRIPTIONS: dict[str, str] = {
    "list_domains": (
        "List the Business Domain hierarchy in depth-first sibling order. "
        "Business Domains are hierarchical containers that organize Business "
        "Entities by business area; an Entity belongs to at most one "
        "domain, or none when uncategorized. Each item has id, name, "
        "description, parent_id, path (ancestors from root to this domain), "
        "direct_entity_count, and entity_count (including subdomains). Counts "
        "include only serving Entities the current user can read; domains "
        "with zero readable Entities still appear. Requires entity:data_read. "
        "Next: pass a domain id to list_entities or search_entities."
    ),
    "list_entities": (
        "Page the Business Entities the current user can read that are serving. "
        "Each item has table_name, name, description, domain (with id, name, "
        "and hierarchy path, or null when uncategorized), and tags. "
        "query_text is an optional case-insensitive substring of name, table_name, "
        "or description. Narrow by Business Domain with domain_id "
        "(include_subdomains defaults to true to include descendant domains; "
        "set false for direct members only) or pass uncategorized=true for "
        "Entities with no domain; do not combine domain_id and uncategorized. "
        "limit defaults to 50 and is at most 200. "
        "Entities without an effective read grant are omitted. "
        "Requires entity:data_read. Next: describe_entity, and join later SQL "
        "on the references that tool declares."
    ),
    "describe_entity": (
        "Describe one Business Entity as the current user can read it. "
        "Returns attributes in that read shape, with types, descriptions, "
        "the business key, presentation levels, may_be_withheld, and "
        "withheld_field, plus domain (with id, name, and hierarchy path, or "
        "null when uncategorized). Dictionary attributes include up to 50 codes with "
        "labels and active; codes_truncated is true when more exist. "
        "references lists each reference attribute's target table_name and "
        "target business key, or null when that Entity is not visible. "
        "inbound_references lists visible Entities and attributes that "
        "reference this one. Unknown and unreadable table_name values fail "
        "the same way. Does not accept narrow. Requires entity:data_read. "
        "Join later SQL on these declared references. Next: "
        "list_dictionary_codes when codes_truncated is true."
    ),
    "list_dictionary_codes": (
        "Page the dictionary codes of one attribute on an Entity the current "
        "user can read. Codes are the published head snapshot, with current "
        "labels and active taken from the Dictionary. Each item is code, "
        "label, and active. query_text is an optional case-insensitive "
        "substring of code or label. limit defaults to 50 and is at most 200. "
        "An attribute that is missing, hidden, or not a dictionary is "
        "REQUEST_INVALID. Does not accept narrow. Requires entity:data_read."
    ),
    "get_row": (
        "Read one row of a Business Entity the current user can read. "
        "Pass table_name and exactly one of row_id (an integer >= 1) or "
        "business_key. Returns row, the same object Entity Data API get "
        "returns. Unknown and unreadable table_name values fail the same "
        "way. A missing row is ENTITY_ROW_NOT_FOUND. Does not accept "
        "narrow. Requires entity:data_read."
    ),
    "query_rows": (
        "Query rows of a Business Entity the current user can read. "
        "filters, fields, sort, limit, offset, and include_total follow Entity "
        "Data API query. filters supports all, any, and not combinators and "
        "the per-attribute operators returned by describe_entity (including "
        "eq, ne, ieq, gt, gte, lt, lte, between, in, not_in, contains, "
        "not_contains, starts_with, ends_with, is_null, is_not_null, and JSON "
        "operators). sort accepts {field, direction} with direction asc or desc. "
        "Omit after_row_id for an offset page of items, "
        "total, limit, and offset. Pass after_row_id, including null, for "
        "a keyset page of items, limit, and next_after_row_id; do not "
        "combine it with offset, include_total, or sort. limit defaults to 50 "
        "and must not exceed the site-configurable page cap (initially 200). "
        "offset is an integer >= 0 and has no maximum. "
        "Out-of-range limits are REQUEST_INVALID and are not clamped. "
        "Unknown and unreadable "
        "table_name values fail the same way. Does not accept narrow. "
        "Requires entity:data_read."
    ),
    "validate_sql": (
        "Check one read-only SQL statement that names Business Entities by "
        "table_name. Returns entities, the referenced table_name values sorted, "
        "and partial_columns, the row-varying columns the statement names. "
        "Does not execute the statement and writes no Entity Access Log record. "
        "An unknown table_name and a table_name without an effective read grant "
        "fail with the same error. Requires entity:data_read. Next: run_sql."
    ),
    "run_sql": (
        "Execute one read-only SQL statement that names Business Entities by "
        "table_name. max_rows is optional, clamped to between 1 and the site "
        "cap, and echoed. Returns columns with name and PostgreSQL type, rows, "
        "row_count, truncated, max_rows, the submitted sql, entities, and "
        "partial_columns. An unknown table_name and a table_name without an "
        "effective read grant fail with the same error. A timeout is "
        "ENTITY_SQL_TIMEOUT. Does not accept narrow. Requires entity:data_read."
    ),
    "search_entities": (
        "Rank Business Entities the current user can read that are serving "
        "by cosine similarity to query_text. query_text is required, trimmed, "
        "and at most 2000 characters. Narrow by Business Domain with domain_id "
        "(include_subdomains defaults to true to include descendant domains; "
        "set false for direct members only) or pass uncategorized=true for "
        "Entities with no domain; do not combine domain_id and uncategorized. "
        "limit defaults to 10 and must be an "
        "integer from 1 through 50. Out-of-range limits are REQUEST_INVALID "
        "and are not clamped. Each item has table_name, name, description, "
        "domain (with id, name, and hierarchy path, or null when "
        "uncategorized), tags, and score. score is cosine similarity. Results "
        "are ordered by score descending, then table_name ascending. There is "
        "no threshold, offset, total, or pagination. Entities without an "
        "effective read grant are omitted. A result does not authorize "
        "describe_entity, row reads, or SQL. Requires entity:data_read."
    ),
}
