"""English Entity MCP server instructions and tool descriptions."""

from __future__ import annotations

SERVER_INSTRUCTIONS = """\
Refraq Entity MCP provides read-only access to Business Entities: curated business records organized into Business Domains. Every response reflects only the serving Entities, rows, and columns the caller is permitted to read.

Workflow:
1. Discover: browse Business Domains with list_domains, find Entities by business concept with search_entities, or browse and match keywords with list_entities.
2. Inspect: call describe_entity before reading data to obtain visible attributes, filter operators, business key, limits, and declared references. Use list_dictionary_codes to resolve business labels to stored codes or when codes_truncated is true.
3. Read: use get_row for one record by key, query_rows for single-entity filtering and pagination, and validate_sql then run_sql for joins, aggregations, or complex PostgreSQL queries.

Data semantics:
- Joins: join Entities on the declared references from describe_entity.
- Masked columns: attributes marked masked are filtered, sorted, and grouped by their masked values.
- Withheld cells: when describe_entity includes withheld_field ("__withheld"), withheld cells read as NULL and __withheld lists those column names. Row tools attach __withheld automatically; in SQL, select __withheld only on Entities that declare withheld_field.
"""

TOOL_DESCRIPTIONS: dict[str, str] = {
    "list_domains": (
        "List the Business Domain hierarchy with readable serving Entity "
        "counts and uncategorized_entity_count. Use to orient by business "
        "area, then pass a domain id (or uncategorized=true) to list_entities "
        "or search_entities."
    ),
    "list_entities": (
        "Browse or keyword-filter readable serving Business Entities, scoped "
        "by either domain_id or uncategorized=true. Prefer search_entities "
        "for semantic concept lookup. Next: call describe_entity with a "
        "table_name."
    ),
    "describe_entity": (
        "Inspect one Business Entity's readable schema—attributes, allowed "
        "filter operators, business key, limits, dictionary codes, and "
        "declared references—before reading rows or writing SQL. Next: call "
        "list_dictionary_codes if codes_truncated is true, or proceed to "
        "get_row, query_rows, or validate_sql."
    ),
    "list_dictionary_codes": (
        "List or search stored codes and business labels for one dictionary "
        "attribute on a Business Entity. Use when codes_truncated is true or "
        "to resolve a business label to its stored code before filtering or "
        "writing SQL."
    ),
    "get_row": (
        "Fetch one record from a Business Entity by either row_id or "
        "business_key. Prefer this over query_rows or run_sql whenever the "
        "record key is known."
    ),
    "query_rows": (
        "Query rows from a single Business Entity with structured filters, "
        "projection, and sorting. Prefer this over run_sql for single-entity "
        "reads; use SQL for joins or aggregates. Supports offset pagination "
        "or keyset pagination (after_row_id without offset or total_mode). "
        "total_mode is none, estimated, or exact; include_total is ignored. "
        "limit defaults to 50 and is capped by a site-configurable "
        "maximum (initially 200; see describe_entity limits.page_limit_max)."
    ),
    "validate_sql": (
        "Validate one read-only PostgreSQL statement without executing it, "
        "checking syntax, Entity access, and row-varying columns "
        "(partial_columns). Next: call run_sql."
    ),
    "run_sql": (
        "Execute one read-only PostgreSQL query across readable Business "
        "Entities for joins, aggregations, or complex filtering. Validate "
        "non-trivial queries with validate_sql first; check truncated to see "
        "if more rows existed."
    ),
    "search_entities": (
        "Find readable serving Business Entities by business concept using "
        "query_text, ranked by cosine similarity (top-K), optionally scoped "
        "by either domain_id or uncategorized=true. Prefer this when the "
        "exact table_name is unknown; use list_entities to browse or match "
        "exact substrings. Next: call describe_entity with a matching "
        "table_name."
    ),
}
