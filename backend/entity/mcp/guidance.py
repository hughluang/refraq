"""English Entity MCP server instructions and tool descriptions."""

from __future__ import annotations

SERVER_INSTRUCTIONS = """\
Refraq Entity MCP provides read-only access to Business Entities: curated business data organized into Business Domains. All discovery, schema, row reads, and SQL reflect only the serving Entities, rows, and columns the current user is permitted to read.

Workflow:
1. Discover Entities: use list_domains to browse Business Domains, search_entities to find Entities by business concept, or list_entities to browse and match exact keywords or domains.
2. Inspect schema: call describe_entity before querying to learn visible attributes, types, allowed filter operators, business key, limits, and declared references. Call list_dictionary_codes when a dictionary attribute has codes_truncated=true or to resolve a business label to a stored code.
3. Read data: prefer get_row for a single record by key, query_rows for single-entity filtering and pagination, and validate_sql followed by run_sql for multi-entity joins, aggregations, or complex PostgreSQL queries.

Data rules:
- Joins: join Entities using the declared references from describe_entity rather than guessing join keys from column names.
- Masked columns: filtering, sorting, and grouping operate on masked values, not the underlying raw values.
- Withheld cells: when describe_entity returns withheld_field as "__withheld", withheld cells appear as NULL and their column names are listed in __withheld. Row reads attach __withheld automatically (never list __withheld in query_rows fields); in SQL, select __withheld only on Entities whose withheld_field is "__withheld".
"""

TOOL_DESCRIPTIONS: dict[str, str] = {
    "list_domains": (
        "Browse the Business Domain hierarchy with readable Entity counts to "
        "see how Business Entities are organized by business area. Each Entity "
        "belongs to at most one domain; to find Entities with no domain, pass "
        "uncategorized=true to list_entities or search_entities. "
        "Next: pass a domain id to list_entities or search_entities."
    ),
    "list_entities": (
        "Browse or filter readable serving Business Entities. Use query_text "
        "for case-insensitive substring matching on name, table_name, or "
        "description; prefer search_entities for semantic concept search. "
        "Scope by domain_id (include_subdomains defaults to true; set false "
        "for direct members only) or uncategorized=true (mutually exclusive). "
        "Offset-paginated (limit defaults to 50, max 200). "
        "Next: call describe_entity on a table_name."
    ),
    "describe_entity": (
        "Inspect one Business Entity's readable schema before querying rows or "
        "writing SQL. Returns visible attributes (types, descriptions, allowed "
        "filter operators, business_key, title_attribute, masking, and "
        "withheld_field), query limits, up to 50 codes per dictionary "
        "attribute (codes_truncated indicates more), and declared references "
        "and inbound_references for joining Entities. "
        "Next: list_dictionary_codes if codes are truncated, get_row, "
        "query_rows, or validate_sql."
    ),
    "list_dictionary_codes": (
        "List or search valid code and label values (with active status) for "
        "one dictionary attribute on a Business Entity. Use when "
        "describe_entity reports codes_truncated=true or to resolve a business "
        "label to a stored code before filtering or writing SQL. query_text "
        "matches code or label by case-insensitive substring. "
        "Offset-paginated (limit defaults to 50, max 200)."
    ),
    "get_row": (
        "Fetch a single record from a Business Entity by identifier. Prefer "
        "this over query_rows or run_sql when you already have the key. Pass "
        "table_name and exactly one of row_id (integer >= 1) or business_key "
        "(the scalar string or integer value of the business-key attribute "
        "from describe_entity, not an object)."
    ),
    "query_rows": (
        "Query rows from one Business Entity with structured filtering, "
        "projection, sorting, and pagination. Prefer this over run_sql for "
        "single-entity reads; use SQL for joins or aggregates. filters is a "
        'tree of leaves {"field", "op", "value"} (omit value for '
        'is_null/is_not_null) and groups {"all": [...]}, {"any": [...]}, '
        '{"not": ...} - not a {column: value} map; use operators from '
        "describe_entity. fields selects visible attributes (and optional "
        "row_id); omit for all visible fields, and never include __withheld "
        '(attached automatically when applicable). sort is {"field", '
        '"direction"} (asc/desc) on row_id or a scalar attribute (not json). '
        "Use either offset pagination (omit after_row_id; optional offset and "
        "include_total, where include_total=false skips counting) or keyset "
        "pagination (pass after_row_id, starting with null, and omit offset, "
        "include_total, and sort). limit defaults to 50 and must not exceed "
        "the site-configurable cap (initially 200; see describe_entity "
        "limits.page_limit_max)."
    ),
    "validate_sql": (
        "Dry-run validate one read-only PostgreSQL statement without executing "
        "it. Use before run_sql to check syntax, Entity visibility, and column "
        "access. Reference Business Entities by unqualified table_name (no "
        "schema prefix), and reference __withheld only when describe_entity "
        "returns withheld_field as __withheld. Returns referenced entities and "
        "partial_columns (columns with row-varying visibility). "
        "Next: call run_sql to execute."
    ),
    "run_sql": (
        "Execute one read-only PostgreSQL query over readable Business "
        "Entities. Use for multi-entity joins, aggregations, or complex "
        "filtering that query_rows cannot express; validate non-trivial "
        "queries with validate_sql first. Reference Entities by unqualified "
        "table_name (no schema prefix), join on declared references from "
        "describe_entity, and reference __withheld only when describe_entity "
        "returns withheld_field as __withheld. max_rows optionally caps "
        "returned rows (bounded by the site cap); check truncated to see if "
        "more rows existed."
    ),
    "search_entities": (
        "Semantically search readable serving Business Entities by business "
        "concept using query_text, ranked by cosine similarity (top-K, no "
        "pagination). Prefer this when you know the business topic but not the "
        "exact table_name; use list_entities to browse or match exact "
        "substrings. Scope by domain_id (include_subdomains defaults to true; "
        "set false for direct members only) or uncategorized=true (mutually "
        "exclusive). limit defaults to 10 (1 to 50). "
        "Next: call describe_entity on matching table_name values."
    ),
}
