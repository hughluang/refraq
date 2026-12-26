"""English Entity MCP server instructions and tool descriptions."""

from __future__ import annotations

SERVER_INSTRUCTIONS = """\
Refraq Entity MCP provides read-only access to Business Entities: curated business records organized into Business Domains. Every response reflects only the serving Entities, rows, and columns the caller is permitted to read.

Workflow:
1. Discover: browse Business Domains with list_domains, find Entities by business concept with search_entities, or browse and match keywords with list_entities.
2. Inspect: call describe_entity before reading data to obtain visible attributes, filter operators, business key, limits, and declared references. Use list_dictionary_codes to resolve business labels to stored codes or when codes_truncated is true.
3. Choose the smallest result that answers the question. Check complex SQL with validate_sql before execution.
   - Use get_row for a known key or query_rows to filter and page through one Entity.
   - Use run_sql for exploration, joins and summaries. Compute totals and groups in SQL. If truncated is true, disclose that the rows are incomplete and avoid drawing conclusions about the full set from them.
   - If the task needs all rows of a large result, go directly to submit_large_query. Poll get_large_query at the suggested interval. Use cancel_large_query if the task is abandoned.

For large downloads, call get_query_download_url only when result_status is ready and you can start the transfer. Never print or share the signed URL. Stream the Parquet file over HTTPS to a private local path without sending cookies or Authorization. Verify its size and SHA-256 before analysis.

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
        "Browse or keyword-filter readable serving Business Entities, optionally scoped "
        "by either domain_id or uncategorized=true. Prefer search_entities "
        "for semantic concept lookup. Next: call describe_entity with a "
        "table_name."
    ),
    "describe_entity": (
        "Inspect one Business Entity's readable schema—attributes, allowed "
        "filter operators, business key, limits, dictionary codes, and "
        "declared references—before reading rows or writing SQL. Use the "
        "declared references to choose join keys. If codes_truncated is true, "
        "use list_dictionary_codes to look up missing codes."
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
        "Use structured filters, projection and sorting to browse one Business "
        "Entity a page at a time. Use run_sql for joins or aggregates and "
        "submit_large_query for a complete large export. For sequential pages "
        "in row_id order, start with after_row_id=null and follow next_after_row_id "
        "until null. Omit sort, offset and total_mode on this path. "
        "For offset pages, request an estimated or exact total only if needed. "
        "limit defaults to 50 and is capped by a site-configurable "
        "maximum (initially 200; see describe_entity limits.page_limit_max)."
    ),
    "validate_sql": (
        "Check complex read-only PostgreSQL statements for syntax and Entity "
        "access without executing them. Review partial_columns before interpreting "
        "aggregates over fields whose visibility varies by row. Choose run_sql "
        "for interactive results or submit_large_query for a complete large dataset."
    ),
    "run_sql": (
        "Use read-only PostgreSQL for joins, exploration and small results. "
        "For summaries, aggregate in SQL to avoid transferring detail rows. "
        "Check complex statements with validate_sql first. If truncated is true, "
        "disclose that rows are missing. Use submit_large_query if you need all rows."
    ),
    "search_entities": (
        "Find readable serving Business Entities by business concept using "
        "query_text, ranked by cosine similarity (top-K), optionally scoped "
        "by either domain_id or uncategorized=true. Prefer this when the "
        "exact table_name is unknown; use list_entities to browse or match "
        "exact substrings. Next: call describe_entity with a matching "
        "table_name."
    ),
    "submit_large_query": (
        "Submit SQL directly when you need a complete large dataset as Parquet "
        "for export or local analysis. Prefer run_sql for summaries. Select only "
        "needed rows and columns from readable Entities. Use unique column names "
        "even when ignoring case. Reuse request_key only to retry the same SQL. "
        "Pass query_id to get_large_query and download within the site's "
        "retention period (initially 60 minutes)."
    ),
    "get_large_query": (
        "Check progress by query_id. Wait poll_after_seconds between checks "
        "while queued or running. Stop on failure or cancellation. If "
        "result_status=ready, review the file size and expiry before calling "
        "get_query_download_url. If result_status=expired and you still need "
        "the data, call submit_large_query with a new request_key."
    ),
    "get_query_download_url": (
        "Request a private HTTPS link just before downloading a ready result. "
        "Each issuance replaces the previous link. Never log or share it. "
        "Download without cookies or Authorization. Resume with Range and "
        "If-Range using the quoted SHA-256 ETag. Verify size and SHA-256 before "
        "opening. If the link expires, renew only if get_large_query still reports ready."
    ),
    "cancel_large_query": (
        "Cancel a queued or running query when its result is no longer needed. "
        "Check the returned status in case it already finished. Completed "
        "queries are unchanged."
    ),
}
