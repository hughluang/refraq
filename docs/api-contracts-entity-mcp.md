# refraq API Contracts: Entity MCP

## 1. Purpose

This document defines the **Entity MCP endpoint**: the read-only MCP tool face for **Business Entity** data the caller's **Access Grant**s allow, including read-only SQL over Entity `table_name`s.

Entity MCP uses Streamable HTTP at `POST /mcp/entity` on the Console origin. Send a **User PAT** (`rfq_pat_`) or a **Delegated Access Token** (`rfq_oat_`) for `entity_mcp` (`{origin}/mcp/entity`) in the HTTP `Authorization: Bearer` header only. Tool arguments do not include `authorization`. Session cookies are not credentials on this path. When a trusted site origin is available, `401` responses include a `WWW-Authenticate` challenge with `resource_metadata="{origin}/.well-known/oauth-protected-resource/mcp/entity"` (`docs/api-contracts-oauth.md` §5).

The global MCP utility (`mcp`) opens `/console/mcp` from the top bar. Its Entity page, `/console/mcp/entity`, is a `mcp.show` alias. Both pages require `console:access`, not token-management permissions. The page reads the caller's Entity tool list from `GET /mcp/entity/catalog` (public `GET /api/mcp/entity/catalog`). Neither the page nor the catalog is an MCP connection.

The **Entity Data API** is the HTTP data plane at `/api/data/v1` (`docs/api-contracts-entity-data.md`). `get_row` and `query_rows` reuse its service, not its OAuth resource. Delegated tokens for `entity_mcp` and `data_api` are not interchangeable, even with `entity:data_read`. This document defines the tool arguments, the SQL gate, the SQL result, and the Problem Codes of this host. It does not define Business Entity authoring (`docs/api-contracts-entity.md`) or access-management HTTP (`docs/api-contracts-entity-access.md`).

Related boundaries:

- Entity Access Control and the Entity Access Log: `docs/business-entity-access.md`
- Entity Data API shapes that `get_row` and `query_rows` reuse: `docs/api-contracts-entity-data.md`, `docs/api-contracts-entity-access.md` §5
- Metadata MCP, a different host at `/mcp/metadata`: `docs/api-contracts-metadata-mcp.md`
- Problem Codes: `docs/conventions-errors.md`
- System Parameters `entity_page_limit_max`, `entity_query_timeout_sec`, and `entity_query_max_rows`: `docs/business-system-parameters.md` §5
- Process role, pools, and the signer login: `docs/env.md`
- Terminology: `docs/glossary.md`

## 2. Host

Process role `entity_mcp`. Entry `python -m backend.entity.mcp.http`. Bind `REFRAQ_ENTITY_MCP_HOST` (default `127.0.0.1`) and `REFRAQ_ENTITY_MCP_PORT` (default `8002`). The server is stateless. `tools/list` is cached 30000 ms, scope private.

The process opens the metadata pool and the entity reader pool. It also opens a signer pool of size 1 and overflow 0 on `ENTITY_SIGNER_DATABASE_URL`. That login may execute only `acl.ensure_signing_key()`. The process does not open the entity owner pool and does not read `ENTITY_ADMIN_DATABASE_URL`. `ENTITY_DATABASE_URL` is optional; when it is set, the reader database must be that same database. API and worker still sign access contexts with the owner pool.

Startup, when the store is persistent, refuses a missing reader URL, a reader database equal to the `DATABASE_URL` database, a superuser or `BYPASSRLS` reader login, a missing signer URL, a signer database different from the reader database, and a superuser or `BYPASSRLS` signer login.

The Console proxies `POST /mcp/entity` to `REFRAQ_ENTITY_MCP_UPSTREAM` (default `http://127.0.0.1:8002`) at path `/mcp/entity`. The proxy timeout is 305 seconds. Upstream failure is HTTP 502 `{ "error": "mcp_upstream_unavailable" }`. Compose service `entity-mcp` publishes no port. It has `DATABASE_URL`, `REDIS_URL`, `ENTITY_READER_DATABASE_URL`, and `ENTITY_SIGNER_DATABASE_URL`. It does not have the owner URL or the admin URL. Compose builds the signer URL for role `refraq_signer` by interpolating `ENTITY_SIGNER_PASSWORD`. Bootstrap reads that password from `ENTITY_SIGNER_DATABASE_URL`.

The MCP gate applies at exactly `/mcp/entity`. The separate download route uses the ticket in §9.3.

- Missing, invalid, or cookie-only credentials → HTTP 401 `AUTH_UNAUTHENTICATED`, for every method, before discovery
- After authentication, any method other than POST → HTTP 405 `HTTP_METHOD_NOT_ALLOWED` with `Allow: POST`

Those two answers are HTTP Problem Details. Tool failures are not. Tool-error envelope:

```json
{ "error": { "code": "ENTITY_NOT_FOUND", "message": "Business Entity with table_name 'orders' was not found" } }
```

`message` is the English `AppError` text. An unexpected exception is `MCP_ERROR`. The envelope has no `sqlstate` member; a SQLSTATE that this host reports is inside `message`.

Server instructions:

```text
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
```

### 2.1 `GET /mcp/entity/catalog`

Public path: `GET /api/mcp/entity/catalog`. The catalog accepts a Session cookie, User PAT, or Delegated Access Token for `api`, not `entity_mcp`. No extra **Permission** is required to fetch it.

Success `200`:

```json
{
  "public_path": "/mcp/entity",
  "tools": [
    {
      "name": "list_entities",
      "permission": "entity:data_read",
      "description": "…",
      "execution": "read"
    }
  ]
}
```

`tools` is the caller's cropped catalog, in the order in §4. An empty array is valid. Each tool object includes `execution` beside `name`, `permission`, and `description`. The browser builds `{origin}{public_path}`.

## 3. Authorization

Every tool requires `entity:data_read`. Without it, `tools/list` and `GET /mcp/entity/catalog` are empty. A call that still invokes a tool is `AUTH_FORBIDDEN` with message `Missing permission entity:data_read`.

An Entity is reachable when the caller has at least one effective **Access Grant** with action `read` (directly, through the Role, or through a **User Group**). `entity:write` and `entity:access_manage` do not add Entities or columns. The shape, rows, and cells are the caller's un-narrowed `read` shape, the same shape the Entity Data API uses when `narrow` is omitted. The stored `mcp_query` and `export` actions are not evaluated.

An unregistered `table_name` and a registered `table_name` with no effective `read` grant produce the same `ENTITY_NOT_FOUND` and the same message: `Business Entity with table_name '{name}' was not found`. In SQL, `{name}` is the identifier as written.

Deprecated, not-serving, pending, and combination-limit states use the Entity Data API codes: `ENTITY_DEPRECATED`, `ENTITY_NOT_SERVING`, `ENTITY_ACCESS_PENDING` (retryable), `ENTITY_ACCESS_COMBINATION_LIMIT`. A deprecated or not-serving Entity that still has a `read` grant is a visible SQL name and then fails with its lifecycle code. A successor publish does not block schema or reads.

`describe_entity`, `list_dictionary_codes`, `get_row`, and `query_rows` do not advertise `narrow`. A non-null `narrow` on those tools is `REQUEST_INVALID` with message `narrow is not accepted`, before admission. The other tools have no `narrow` argument. Passing `narrow` to one of those other tools is `REQUEST_INVALID` with message `Unknown argument(s): narrow`.

Every tool `inputSchema` is a JSON object with `additionalProperties` false. A key the tool does not declare is `REQUEST_INVALID` with message `Unknown argument(s): {names}` before admission. A boolean is not an integer. A string is not parsed again as JSON. Permission is checked before argument shape: a caller who lacks `entity:data_read` receives `AUTH_FORBIDDEN` even when an argument has the wrong JSON type. A wrong JSON type on an authorized call is the tool-error envelope `REQUEST_INVALID`, not `MCP_TOOL_ERROR`. Value ranges that the tool clamps, an empty SQL statement, an unknown `table_name`, and a filter tree still reach the tool body so their existing codes and Entity Access Log rows stay in place.

The nine synchronous tools and `get_large_query` have `execution` `read`. Submission, link rotation and cancellation have `execution` `write` and `readOnlyHint=false` because they change Job or ticket state. Entity data remains read-only. `read` does not mean the tool skips audit or maintenance effects. `tools/list` copies that class onto the tool as `_meta["io.refraq/execution"]`. Absent `_meta`, an absent key, or any other value is not `read`. `readOnlyHint` is advisory and is not this class; it does not replace the gate or the read-only transaction.

## 4. Tool Catalog

Order, Permission `entity:data_read` on every row:

| Tool | Purpose |
| --- | --- |
| `list_domains` | Read-only list of Business Domains with readable serving Entity counts |
| `list_entities` | Offset Page of serving Entities the caller can read |
| `describe_entity` | One Entity as the caller can read it |
| `list_dictionary_codes` | Offset Page of one dictionary attribute's codes |
| `get_row` | One row, wrapped as `{ "row": … }` |
| `query_rows` | Entity Data API query envelope |
| `validate_sql` | Gate, bind, and access-check one statement; no execution |
| `run_sql` | Execute that statement on the reader |
| `search_entities` | Cosine rank of serving Entities the caller can read |
| `submit_large_query` | Queue a complete asynchronous SQL result |
| `get_large_query` | Poll state and result metadata |
| `get_query_download_url` | Issue a short-lived download capability |
| `cancel_large_query` | Cancel a queued or running query |

`get_row`, `query_rows`, and `run_sql` run inside platform admission (`await_admitted` on the User id). `ADMISSION_CAPACITY_EXCEEDED` and `ADMISSION_ACTOR_LIMIT_EXCEEDED` are the tool-error envelope. A reader-pool checkout timeout is `PLATFORM_CAPACITY_EXCEEDED`. Discovery tools, `validate_sql`, and `search_entities` do not enter admission and do not open an entity connection.

`get_row`, `query_rows`, and `run_sql` carry the calling request id and the Bearer credential id into the admitted callable. A missing request id stays null. The HTTP gate also binds the credential id, so `describe_entity` and `list_dictionary_codes` record it on the request thread.

## 5. Discovery Tools

### 5.0 `list_domains`

Arguments: none.

Result: `{ "items": […], "uncategorized_entity_count" }`. Each item is `{ "id", "name", "description", "parent_id", "path", "direct_entity_count", "entity_count" }`, ordered depth-first in sibling order (`sort_order`, `name_key`, `id`). `path` is the domain names from the root to this domain. `direct_entity_count` and `entity_count` (subtree) count serving Entities the caller can read (`read` grant). `uncategorized_entity_count` counts serving Entities the caller can read that have no domain. Pass that domain `id` to `list_entities` or `search_entities`, or pass `uncategorized: true` when the uncategorized count is non-zero.

### 5.1 `list_entities`

Arguments: `query_text` (optional), `domain_id` (optional), `include_subdomains` (optional boolean, default `true`), `uncategorized` (optional boolean), `limit` (optional), `offset` (optional).

`domain_id` and `uncategorized` narrow the candidate set with SQL before listing. An unknown `domain_id` is `DOMAIN_NOT_FOUND`. Passing `uncategorized: true` together with `domain_id` is `REQUEST_INVALID`.

Result is an **Offset Page** `{ "items", "total", "limit", "offset" }`. `limit` defaults to 50. A supplied value is clamped to the integers 1 through 200, and the clamped value is echoed. `offset` below 0 is 0.

Each item is `{ "table_name", "name", "description", "domain", "tags" }`. `domain` is `{ "id", "name", "path": [<name>, …] } | null`. `path` is the domain names from the root. `domain.id` is the value to pass as `domain_id`. `tags` is a list of tag names.

The page includes Entities whose list status is `serving` (a serving head with a publishing successor is `serving`) and on which the caller holds an effective `read` grant. Order is `table_name` ascending.

`query_text` is a case-insensitive substring of `name`, `table_name`, or `description`. A whitespace-only `query_text` is not a filter: the candidate listing strips it and then treats it as absent. `list_dictionary_codes` does not strip; see §5.3.

### 5.2 `describe_entity`

Argument: `table_name`.

The document is the caller's un-narrowed read shape (`docs/api-contracts-entity-data.md` §5, `docs/api-contracts-entity-access.md` §5.2), projected for this host. It is `{ "entity", "domain", "row_id", "business_key", "title_attribute", "attributes", "limits", "references", "inbound_references" }`, plus `withheld_field` when the shape withholds cells.

`entity` is `{ "table_name", "name", "description" }`. `domain` is `{ "id", "name", "path": [<name>, …] } | null`. `path` is the domain names from the root. `domain` is null when the Entity has no domain. `withheld_field`, when present, is `"__withheld"`. The document omits `head` and `access`. `limits` keeps `page_limit_default`, `page_limit_max`, `filter_leaves_max`, `filter_depth_max`, and `filter_in_values_max`, and omits `row_write_max`. `row_id` keeps `{ "type", "operators" }`.

Each attribute is `{ "name", "display_name", "type", "description", "required", "unique", "indexed", "access_patterns", "operators" }`. `access_patterns` lists the effective lookup patterns from the Entity Data API schema. All Business Keys support `exact` lookup. String keys also support `prefix` lookup. `display_name` and `description` are omitted when null. `required`, `unique`, and `indexed` stay booleans, including false. A dictionary attribute also has `codes` and `codes_truncated`. `codes` are at most 50 objects `{ "code", "label", "active" }`, in snapshot order, where `active` is that schema code's writable flag. `codes_truncated` is true when the snapshot has more than 50 codes, otherwise false. An attribute includes `masked: true` when a presentation level is not clear, `row_varying: true` when visibility varies by row, and `may_be_withheld: true` when a cell of that column can be withheld. A clear column omits those three keys. The attribute does not repeat `business_key`, `target`, `config`, dictionary identity, presentation levels, or `attribute_id`.

`references` is `[{ "attribute", "target" }]` for each reference attribute still in the shape; `target` is `{ "table_name", "business_key" }` or `null`. `inbound_references` is `[{ "table_name", "attribute" }]`.

`references[].target` is `null` when the caller has no effective `read` grant on the target Entity. `entity:write` and `entity:access_manage` do not make a target visible. A self-reference is visible. When the target is visible, `references[].target` is `{ "table_name", "business_key" }`. Operators still follow the snapshotted key type.

Inbound references are collected from each Entity's latest published head. A deprecated Entity that still has a published head is included. An unpublished current version is not the source. The caller's effective `read` grant then drops hidden referrers. Of a visible referrer, only attributes in that referrer's un-narrowed read shape are listed. An over-limit combination or an empty shape omits that referrer's attributes. When the serving head cannot be loaded, the attribute name is kept. `entity:write` does not widen this list.

Both this tool and `list_dictionary_codes` call the schema path, so the Entity Access Log verb is `schema`. `limits.page_limit_max` reflects the effective `entity_page_limit_max` at schema read time, while `limits.page_limit_default` remains 50. The maximum may change before a subsequent `query_rows` call.

### 5.3 `list_dictionary_codes`

Arguments: `table_name`, `attribute`, optional `query_text`, `limit`, `offset`.

The attribute must be a dictionary attribute in the caller's read shape. A missing or hidden attribute is `REQUEST_INVALID` with message `Attribute '{name}' was not found`. A visible attribute that is not a dictionary is `REQUEST_INVALID` with message `Attribute '{name}' is not a dictionary`.

Codes come from the head snapshot only, with current labels. `active` is the schema code's `writable`. `query_text` is a case-insensitive substring of `code` or `label`. A whitespace-only `query_text` is not stripped. It matches a `code` or `label` only when that text contains the same whitespace. `limit` defaults to 50. A supplied value is clamped to the integers 1 through 200, and the clamped value is echoed. `offset` below 0 is 0. The result is an Offset Page of `{ "code", "label", "active" }`.

### 5.4 `search_entities`

Arguments: `query_text` (required), `domain_id` (optional), `include_subdomains` (optional boolean, default `true`), `uncategorized` (optional boolean), `limit` (optional).

`domain_id` and `uncategorized` narrow the candidate set with SQL before vector ranking. An unknown `domain_id` is `DOMAIN_NOT_FOUND`. Passing `uncategorized: true` together with `domain_id` is `REQUEST_INVALID`. Domain names are not part of the embedded text (`docs/business-entity.md` §8), so renaming or moving a domain takes effect immediately without re-embedding.

`query_text` is trimmed. Empty or whitespace-only text is `REQUEST_INVALID` with message `query_text is required`. Longer than 2000 characters is `REQUEST_INVALID` with message `query_text must be at most 2000 characters`. `limit` defaults to 10. A supplied value must be an integer from 1 through 50. A boolean, a non-integer, or a value outside that range is `REQUEST_INVALID` with message `limit must be an integer from 1 through 50`. Out-of-range limits are not clamped.

The tool requires the same `entity:data_read` gate and an effective `read` grant as `list_entities`. It ranks only serving Entities. Authoring permission and Super Admin status do not add Entities. Deprecated and not-serving Entities are omitted.

Before ranking, the call requires an in-use embedding service with a URL, an open purpose, and an Entity index that is ready on that service's generation. No in-use service is `MODEL_SERVICE_NOT_IN_USE`. A closed purpose is `MODEL_SERVICE_CLOSED`. A missing URL is `MODEL_SERVICE_ENDPOINT_MISSING`. An index that is not ready, or ready on another generation, is `ENTITY_INDEX_NOT_READY`. Those failures are not an empty `items` list.

When the index is ready and no currently readable Entity has a current projection, the result is `{ "items": [] }` and the embedding endpoint is not called.

Otherwise the result is `{ "items": [ … ] }` ordered by `score` descending, then `table_name` ascending. Each item is `{ "table_name", "name", "description", "domain", "tags", "score" }`. `domain` and `tags` match §5.1. `score` is cosine similarity. It is not a confidence and not a probability. There is no score cutoff, including no distance cutoff, and there is no `offset`, `total`, or further page. A concurrent grant or definition change may return fewer than `limit` items. The tool does not fill the count with a stale row.

A model call that fails, or that does not return one usable vector, is `ENTITY_SEARCH_EMBED_FAILED`. A generation or control revision that changes during the call is `MODEL_SERVICE_GENERATION_MISMATCH` or `MODEL_SERVICE_CONTROL_REVISION_MISMATCH`. The tool does not fall back to `list_entities` or to a lexical rank. A hit does not authorize `describe_entity`, a row read, or SQL.

## 6. Row Tools

`get_row` and `query_rows` call the Entity Data service. Encodings, filters, and lifecycle errors match that API. `__withheld` is present on the returned row or rows when the shape's `withheld_field` is `"__withheld"`: an array of withheld column names, empty when none of those cells are withheld on that row. A shape that does not withhold leaves the row without that key. Withheld cells are `null`.

### 6.1 `get_row`

Arguments: `table_name`, and exactly one of `row_id` (integer ≥ 1) or `business_key`. `business_key` is the scalar string or integer value of the business-key attribute `describe_entity` names. It is not an object of field names. A boolean is not an integer key. Both locators, or neither, is `REQUEST_INVALID`. A missing row, or a row the caller cannot see, is `ENTITY_ROW_NOT_FOUND`.

Result: `{ "row": <Entity Data API get object> }`.

### 6.2 `query_rows`

Supply `table_name` and any of the Entity Data API query fields `filters`, `fields`, `sort`, `limit`, `offset`, `total_mode` and `after_row_id`. Optional nulls are omitted except for `after_row_id`. Omitting that key selects offset mode. Sending JSON null starts a keyset walk. Keyset mode rejects `offset`, `sort` and any `total_mode` other than `none` with `REQUEST_INVALID`. The legacy boolean `include_total` is ignored in both modes.

An offset query accepts a single `sort` object with exactly two keys, `field` and `direction`. The direction is `asc` or `desc`. The field is `row_id` or a visible scalar attribute.

`filters` is one leaf or one group. A leaf is `{"field": "<attribute|row_id>", "op": "<op>", "value": <value>}`. `is_null` and `is_not_null` omit `value`. `between` takes `[low, high]`. `in`, `not_in`, `has_any_keys`, and `has_all_keys` take a non-empty array. Groups are `{"all": [<node>, ...]}`, `{"any": [<node>, ...]}`, and `{"not": <node>}`. An object keyed by column name is not a filter. `op` is one of the operators `describe_entity` advertises for that attribute. `fields`, when sent, is a non-empty array of attribute names and may include `row_id`. It must not include `__withheld`. Omitted `fields` returns `row_id` and every visible attribute. A filter tree, operator, operand, or unknown, hidden, or unsortable field that fails in the Entity Data service is `ENTITY_ROW_INVALID` or `REQUEST_INVALID` from that service, and the query still writes an Entity Access Log row.

`limit` defaults to 50 and must be an integer from 1 through the effective `entity_page_limit_max`, shared with HTTP Entity Data offset/keyset queries and access preview. The parameter belongs to owner/group `entity`, has seed 200, and is configurable from 50 through 10000; requests of 1–49 remain valid. Pagination validation reads the effective maximum once per call. Changes apply to subsequent calls without restart or another Entity bootstrap, not to in-flight calls. Excess returns the tool-error envelope with code `REQUEST_INVALID` (AppError status 422) and message `limit must be <= {effective_max}`; the corresponding HTTP Entity Data failure uses that text as `detail`. Tool descriptions describe a configurable maximum rather than caching its current value.

`offset` must be an integer >= 0 and has no maximum. An invalid `limit` or `offset` is `REQUEST_INVALID`. These tools do not clamp either value. Management/discovery list limits are unchanged; `run_sql` uses the unrelated `entity_query_max_rows` (§9). Larger pages increase database work, memory use, and response size; the configurable range is not a capacity guarantee.

The result follows `docs/api-contracts-entity-data.md` §7. Offset pages contain `items`, `total`, `has_more`, `limit` and `offset`. Use `has_more` to decide whether to fetch another page.

| `total_mode` | Count behavior |
| --- | --- |
| `none` (default) | `total` is null. One extra row determines `has_more`. |
| `estimated` | The same probe applies. `total` stays null and `estimated_total` holds the planner estimate when available. |
| `exact` | A separate count supplies the filtered `total`. |

Keyset pages contain `items`, `limit` and `next_after_row_id`. Repeat the query with that continuation until it is null. The service reads one extra row and derives the continuation from the last returned row even when `fields` omits `row_id`.

## 7. SQL Gate And Name Binding

`validate_sql` and `run_sql` share one prepare step. Dialect is PostgreSQL. The gate runs before any entity connection.

Accepted: exactly one statement; top-level `SELECT`, `UNION`, `INTERSECT`, or `EXCEPT`; CTEs including `WITH RECURSIVE`; joins of any number of Entities; subqueries; `LATERAL`; window functions; aggregates; one trailing semicolon and trailing comments.

Rejected as `ENTITY_SQL_INVALID` with a message that names the construct:

| Condition | Message |
| --- | --- |
| Empty input | `SQL statement is empty` |
| Parse or tokenize failure | `Invalid SQL: …` (one line, no highlighted snippet) |
| More than one statement | `Multiple statements are not allowed` |
| Root is not a read query | `{label} is not allowed` (`EXPLAIN`, `SHOW`, `VACUUM`, `DO`, and any other opaque command use the command word) |
| `SELECT INTO` | `SELECT INTO is not allowed` |
| Locking clause | `Row locking ({clause}) is not allowed` (the clause text, including `FOR SHARE`) |
| `SET`, `RESET`, transaction, `COMMIT`, `ROLLBACK`, write, DDL, or `COPY`, anywhere in the tree, including a data-modifying CTE | `{label} is not allowed` |
| Schema-qualified relation | `Schema-qualified relation {name} is not allowed` |
| Cast to `oid` or a `reg*` type, bare, quoted, or schema-qualified | `Cast to {label} is not allowed` |
| Schema-qualified function call | `Schema-qualified function {schema}.{name} is not allowed` |
| Blocked function | `Function {name} is not allowed` |
| Non-recursive self-referencing CTE whose name is not a visible Entity | `Self-referencing CTE '{name}' requires WITH RECURSIVE` |

Schema qualification is read from the submitted token at the call's source location. A catalog function the parser inserts for SQL syntax is not that call, including `EXTRACT`, `SUBSTRING`, `TRIM`, `OVERLAY`, `POSITION`, `NORMALIZE`, `AT TIME ZONE`, `LIKE` or `ILIKE` with `ESCAPE`, and `SIMILAR TO` with or without `ESCAPE`. A qualifier the text writes, including `pg_catalog.like_escape` and `pg_catalog.similar_to_escape`, is rejected.

Blocked function names: `set_config`, `current_setting`, every name that starts with `pg_` (including `pg_sleep`, `pg_get_viewdef`, `pg_get_functiondef`, and file functions), `has_*_privilege`, `to_reg*`, `lo_*`, `dblink*`, and names that start with `query_to_xml`, `table_to_xml`, `cursor_to_xml`, `schema_to_xml`, or `database_to_xml`. A typed function is matched by its SQL name and by its class name, not only by an anonymous label.

Name matching folds an unquoted identifier to lower case and matches a quoted identifier exactly. Entity `table_name`s are the lower-case stem charset. An unknown name and a name absent from the caller's visible set are the same `ENTITY_NOT_FOUND`, message `Business Entity with table_name '{name}' was not found`, with `{name}` as written. Visible names include deprecated and not-serving Entities that have a `read` grant; those bind, then fail their lifecycle code.

Binding rewrites each unqualified relation that is not a CTE in scope to that caller's **Profile View** for the head (`entity_access.<view>`), aliased to the original name. An alias the statement already has is kept. A CTE name that shadows an Entity name binds to the CTE. Schema-qualified relations are rejected before binding. The bound text is `statement.sql(dialect="postgres")`. Callers echo the submitted text. Bound SQL is never returned and never logged. Physical table names, stem view names, and Profile View names do not appear in a successful result or in an error message.

`partial_columns` lists `{ "table_name", "column" }` for each row-varying column of a referenced Entity that the statement names. An unqualified column is attributed only to Entities of the nearest scope. A bare `*` or `alias.*` includes every row-varying column of the Entities that star selects. `__withheld` is a legal SQL column name. The list is sorted by `table_name`, then `column`. `entities` is the referenced `table_name`s, sorted. §8 and §9 omit `partial_columns` when that list is empty.

Failure order: gate rejection, then the first unknown or invisible name in scope-walk order, then access decisions in `table_name` order. The first failure wins.

A pending access decision does not write an Entity Access Log record and does not open an entity connection in this process. It can still enqueue the `entity_access_views` Job. `ENTITY_ACCESS_COMBINATION_LIMIT` uses the same message as the Entity Data read path: `access configuration over limit for this subject`.

## 8. `validate_sql`

Argument: `sql` (the submitted text).

Result:

```json
{
  "entities": ["customers", "orders"],
  "partial_columns": [{ "table_name": "orders", "column": "amount" }]
}
```

`partial_columns` is omitted when the statement names no row-varying column. The tool writes no Entity Access Log record. It does not open an entity connection. A statement that references no Entity (for example `SELECT 1`) returns `{ "entities": [] }`.

## 9. `run_sql`

Arguments: `sql`, optional `max_rows`.

Prepare is §7. The signed context expiry is `max(60, timeout_sec + 30)` seconds, where `timeout_sec` is `entity_query_timeout_sec`. One payload covers every referenced Entity. Policies are ordered by `entity_id`. Grants follow that order, then each policy's own grant order, and the first copy of a grant id is kept. Subject Attribute values are the union, with keys sorted. `rev` maps each referenced `entity_id` to its policy revision, in `entity_id` order. Payload key order stays `sub`, `grants`, `attrs`, `rev`, `exp`, `req`, `kid`. A one-policy token matches the single-policy issuer; that issuer is unchanged. There is no cap on how many Entities one statement may reference. Cost is bounded by the statement timeout and by admission.

Omitted `max_rows` uses `entity_query_max_rows`. Any other value is clamped to `[1, cap]` and the applied value is echoed. `cap` is that System Parameter (seed 1000, range 100–10000). `entity_query_timeout_sec` seed is 30, range 5–300. Neither key replaces `query_timeout_sec` or `query_max_rows`.

Execution uses a reader connection inside admission, not the Entity Data read helper:

1. `BEGIN`, then `SET TRANSACTION READ ONLY`
2. `set_config('app.ctx', token, true)` so the context is local to the transaction
3. `SET LOCAL statement_timeout` to `timeout_sec` × 1000 milliseconds
4. Each referenced Entity is bound to `entity_exposure.<view>` when that Profile View has no row-dependent predicate and its companion view plus base-table policy are already stored. Otherwise it is bound to `entity_access.<view>`. A forged, expired, or revision-mismatched context makes that view return no rows.
5. `cursor.execute` runs `SELECT * FROM (<bound statement>) AS _q LIMIT max_rows + 1` with `binary=True` and no client parameters, then `fetchall`. One extended-protocol statement rejects a second statement, and `%` stays literal. The limit is one past `max_rows` so truncation is visible. Direct execution keeps parallel workers available.
6. `ROLLBACK` on success and on database failure. If rollback fails after a body error, the body error is the one raised

When the caller disconnects while step 5 is running, the host cancels that backend query (`Connection.cancel`) and the statement ends as `ENTITY_SQL_CANCELLED`. The cancel hook is cleared before rollback, so a disconnect during rollback does not cancel a statement that already finished.

The `pg_catalog.pg_type` lookup that turns column OIDs into type names runs in that same read-only transaction, before rollback. After five identical executions on one pooled connection, psycopg may `PREPARE`. That text can remain in `pg_prepared_statements` until the connection evicts it. The connection-level prepare threshold is unchanged. The SQL gate still rejects catalog reads, so the caller cannot read that text through `run_sql`.

A statement that references no Entity still executes and writes no Entity Access Log record.

### 9.1 Result

```json
{
  "columns": [{ "name": "region", "type": "text" }],
  "rows": [["north"]],
  "row_count": 1,
  "truncated": false,
  "max_rows": 1000,
  "entities": ["orders"]
}
```

The result does not include the submitted SQL. `entities` is the referenced `table_name`s. `partial_columns` is included only when the statement names a row-varying column, in the same `{ "table_name", "column" }` shape as §8. `row_count` is the number of rows returned to the caller, after the extra probe row is dropped. `truncated` is true when the fetch returned more than `max_rows` rows. `columns[].type` is the PostgreSQL type name (`pg_type.typname`; arrays use the catalog name with one leading underscore, such as `_int4`). Those type names pass through the same identifier rewrite as error text (§9.2). An OID with no catalog row is `unknown` before that rewrite.

| Type name | JSON cell |
| --- | --- |
| `int2`, `int4`, `int8` | number |
| `numeric` | decimal string, the exact `format(d, "f")` form |
| `float4`, `float8` | number; NaN, `+Inf`, and `-Inf` are `null` |
| `bool` | boolean |
| `timestamptz` | UTC Instant via `format_instant`; microseconds when the value has a non-zero microsecond, otherwise whole seconds |
| `timestamp`, `date`, `time`, `timetz` | ISO 8601 text (`date` is the calendar date) |
| `json`, `jsonb` | decoded JSON |
| array (`_int4` and the other array type names) | JSON array; each element uses the element type |
| anything else | text |

`null` stays `null`. Actor **Display Timezone** is not applied.

### 9.2 Errors From Execution

`SQLSTATE 57014` and a `QueryCanceled` error are `ENTITY_SQL_TIMEOUT` (message `Entity SQL exceeded the platform timeout`) when the statement hit `statement_timeout`. The same SQLSTATE is `ENTITY_SQL_CANCELLED` (message `Entity SQL was canceled because the caller disconnected`) when the caller disconnected and the host canceled the backend query. Neither code is `PLATFORM_TIMEOUT` or `QUERY_TIMEOUT`. The `sql` access log records `ENTITY_SQL_CANCELLED` for that disconnect.

`SQLSTATE 53300`, `08001`, and `08004`, and an error whose type is `ConnectionTimeout` or `TooManyConnections`, stay `PLATFORM_CAPACITY_EXCEEDED`. A reader or signer pool checkout timeout stays that same code.

Any other database error is `ENTITY_SQL_FAILED`. The message is the driver's primary message only, then ` (SQLSTATE {state})` when a SQLSTATE is present. Before that suffix, every Profile View identifier and every physical table name is replaced by its Entity `table_name`: bare, quoted, and schema-qualified forms, longer identifiers first. A single leading `_` is an array-type prefix and is kept (`_view` becomes `_table_name`). `name9`, `x_name`, and `__name` do not match a shorter name.

`PLATFORM_CAPACITY_EXCEEDED`, `ADMISSION_CAPACITY_EXCEEDED`, and `ADMISSION_ACTOR_LIMIT_EXCEEDED` write no `sql` log row. A gate rejection and an unknown or invisible name write no log row. No Management Audit Event is written for these reads.

### 9.3 Complete asynchronous results

Use Streamable HTTP for control. No local MCP process is required. The downloading environment needs HTTPS access to the Console origin.

1. Call `submit_large_query` with `sql` and an optional nonblank `request_key` of up to 128 characters. At least one readable Entity is required. The §7 gate and admission apply. Retry identical SQL with the same key for the same User and credential boundary. Conflicting reuse returns `REQUEST_INVALID`. Keys remain reserved until cleanup removes the query record, normally one day after result expiry or unsuccessful termination.
2. Pass the returned `query_id` to `get_large_query`. Observe `poll_after_seconds` while queued or running. Failure includes `error_code`. Use `cancel_large_query` with the same id to stop unfinished work. Terminal Jobs remain unchanged.
3. On `status=succeeded`, check `result_status`. A ready `result` includes columns with PostgreSQL and Arrow types, Entities, applicable partial-column metadata, row count, compressed size in bytes, SHA-256 and expiry. An expired result requires a new submission. Polling never returns rows or a URL.
4. Call `get_query_download_url` with the id just before download. The response includes `download_url`, `expires_at`, `format=parquet`, `size_bytes`, `sha256`, `supports_range=true` and `query_id`. Each issuance invalidates the previous link for new requests. Expiry is bounded by result retention. A request already streaming may finish after expiry.

The worker executes under `refraq_reader` in one read-only transaction with a signed context. It fetches batches through a server cursor without the interactive row cap. Use distinct output aliases ignoring case. Native scalar types include timestamps, binary and bounded decimals through precision 38. Other decimals use text. Arrays and JSON use JSON text. Oversize or failed results never publish a partial file.

Control requires the original PAT or the same User and OAuth client. The submitting credential must still be live at worker start and publication. A long Job can fail when that token expires. Each issuance and download request rechecks the issuing credential, current permissions, grants, policy context and Entity versions. A changed access fingerprint requires a new query.

The URL itself is a bearer credential. Keep it out of transcripts, shell history, logs and SQL text. Send HTTPS GET or HEAD to `/mcp/entity/results/{query_id}?ticket=…&sig=…` without cookies or Authorization. The Web proxy passes only the validated capability and range headers to the internal endpoint. Invalid, revoked and expired tickets return 404. For resume send a single byte Range and If-Range with the original quoted SHA-256 ETag. Append only on 206 with the requested offset. Restart on 200. Verify file size and SHA-256 before opening the private local file with DuckDB or PyArrow.

Additional tool errors include `ENTITY_DOWNLOAD_UNAVAILABLE` for missing configuration, `ENTITY_LARGE_QUERY_LIMIT_EXCEEDED` for concurrency or storage limits, and `ENTITY_LARGE_QUERY_NOT_FOUND` for unavailable queries or files. See `docs/env.md` §14 for deployment.

## 10. Problem Codes

Tool failures use §2's envelope. HTTP status below is the `AppError` status; the Streamable HTTP call itself stays successful when the tool returns the envelope. The 401 and 405 gate answers are Problem Details on the HTTP response.

| Problem Code | HTTP status | When |
| --- | --- | --- |
| `ENTITY_SQL_INVALID` | 400 | Gate rejection; `message` is the gate text |
| `ENTITY_SQL_TIMEOUT` | 504 | `run_sql` canceled by `statement_timeout` (`57014`) |
| `ENTITY_SQL_CANCELLED` | 499 | `run_sql` canceled because the caller disconnected (`57014` after `Connection.cancel`) |
| `ENTITY_SQL_FAILED` | 502 | Database error during `run_sql` that is not a timeout and not `PLATFORM_CAPACITY_EXCEEDED`; `message` includes the SQLSTATE when one is present |
| `ENTITY_NOT_FOUND` | 404 | Unknown or invisible `table_name`, same message |
| `DOMAIN_NOT_FOUND` | 404 | Unknown `domain_id` on `list_entities` or `search_entities` |
| `ENTITY_DEPRECATED` | 422 | Deprecated Entity |
| `ENTITY_NOT_SERVING` | 422 | No serving head |
| `ENTITY_ACCESS_PENDING` | 503 | Views do not match the serving head, policy revision or compiler format, or the combination view is still being generated |
| `ENTITY_ACCESS_COMBINATION_LIMIT` | 409 | Combination above `max_profile_combinations` |
| `ENTITY_ROW_NOT_FOUND` | 404 | `get_row` row missing or not visible |
| `ENTITY_ROW_INVALID` | 422 | `query_rows` filter tree, operator, operand, or unknown, hidden, or unsortable field |
| `REQUEST_INVALID` | 422 | `narrow`, query bounds, dictionary attribute, `search_entities` input, or other request-shape failures shared with the Entity Data API |
| `ENTITY_INDEX_NOT_READY` | 409 | `search_entities` while the Entity index is not ready on the current generation |
| `ENTITY_SEARCH_EMBED_FAILED` | 503 | `search_entities` query embed failed or returned no usable vector; the message names no provider body |
| `MODEL_SERVICE_NOT_IN_USE` | 409 | `search_entities` with no in-use embedding service |
| `MODEL_SERVICE_CLOSED` | 409 | `search_entities` while the embedding purpose is closed |
| `MODEL_SERVICE_ENDPOINT_MISSING` | 409 | `search_entities` while the in-use service has no URL |
| `MODEL_SERVICE_GENERATION_MISMATCH` | 409 | Embedding generation changed during `search_entities` |
| `MODEL_SERVICE_CONTROL_REVISION_MISMATCH` | 409 | Embedding control revision changed during `search_entities` |
| `AUTH_FORBIDDEN` | 403 | Authenticated caller lacks `entity:data_read` |
| `AUTH_UNAUTHENTICATED` | 401 | HTTP gate only |
| `HTTP_METHOD_NOT_ALLOWED` | 405 | HTTP gate only, after authentication |
| `PLATFORM_CAPACITY_EXCEEDED` | 503 | Reader or signer pool checkout timeout, or SQLSTATE `53300`, `08001`, or `08004`, or `ConnectionTimeout` / `TooManyConnections`; no `sql` log row |
| `ADMISSION_CAPACITY_EXCEEDED` | 503 | Admission pool full; no `sql` log row |
| `ADMISSION_ACTOR_LIMIT_EXCEEDED` | 429 | This User's admission share is full; no `sql` log row |
| `MCP_ERROR` | — | Exception that is not an `AppError` |

`ENTITY_SQL_TIMEOUT` is only this host's `run_sql` statement-timeout cancel. `ENTITY_SQL_CANCELLED` is only this host's `run_sql` caller-disconnect cancel. Entity Data API statement cancel remains `PLATFORM_TIMEOUT`. Source Controlled Query and Metadata MCP `run_sql` timeout remain `QUERY_TIMEOUT`.

## 11. Audit

The Entity Access Log field `pat_id` holds the User PAT id or the Delegated Access Token id, never the Bearer secret. `describe_entity` and `list_dictionary_codes` append one record with verb `schema`, the same record the Entity Data API schema verb writes.

`get_row` and `query_rows` append one record with verb `get` or `query`. The record carries `pat_id` and the calling request id.

`run_sql` and asynchronous SQL execution each append one record per referenced Entity, all with the same `request_id` and `pat_id`, verb `sql`, that Entity's effective grant ids, Profile View name, and policy revision, the statement's returned `row_count` (null when the statement failed), the outcome code (`ok` or the Problem Code), the duration, `sql_sha256` (SHA-256 hex of the UTF-8 bytes of the submitted SQL), and `statement_summary` (the submitted SQL truncated to 200 characters). Non-SQL verbs store null in both SQL columns.

`validate_sql` writes nothing. A gate rejection, an unknown or invisible name, a statement that references no Entity, `PLATFORM_CAPACITY_EXCEEDED`, and an admission rejection write no `sql` record. `list_domains`, `list_entities`, and `search_entities` write no Entity Access Log record. Reads do not write a Management Audit Event.

Every Entity MCP tool call (including `validate_sql`, gate rejections, and admission/capacity rejections) is still observed at the MCP boundary and recorded in the **Call Usage Ledger** (`call_usage_hourly`, `surface = "entity_mcp"`), without writing `entity_access_logs` rows.

## 12. Non-Goals

1. Entity writes, Business Entity authoring, versions, access management, Dictionary management, and Business Domain writes on this host.
2. The entity Change Log on this host.
3. An HTTP endpoint for Entity SQL, and a Console SQL workbench.
4. A semantic layer, metric definitions, saved queries, or natural-language SQL inside the platform. The caller writes the SQL. `search_entities` ranks definition text; it does not produce SQL.
5. `EXPLAIN` or any other query plan. The gate rejects the command.
6. `narrow` on these tools.
7. Evaluating the `mcp_query` or `export` grant actions. Reachability is an effective `read` grant.
8. A User PAT scope that narrows Entity access.
9. Reading a superseded Entity Version. Only the head has a Profile View.
10. Resolving reference display labels across Entities.
11. Returning or logging bound SQL, Profile View names, or physical table names.

## 13. References

- `docs/business-entity-access.md`
- `docs/business-entity.md`
- `docs/api-contracts-entity-data.md`
- `docs/api-contracts-entity-access.md`
- `docs/api-contracts-entity.md`
- `docs/api-contracts-metadata-mcp.md`
- `docs/business-system-parameters.md`
- `docs/conventions-errors.md`
- `docs/env.md`
- `docs/glossary.md`
