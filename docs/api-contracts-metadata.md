# refraq API Contracts: Catalog, Semantics, Joins, Query

## 1. Purpose

HTTP contracts for collected **Catalog Objects**, semantics, join edges, search, join paths, controlled query, and Catalog Sample.

Business rules: `docs/business-metadata.md`.
Auth: Session or User PAT.
HTTP protocol failures: [`docs/conventions-errors.md`](conventions-errors.md).
List envelopes: [`docs/conventions-pagination.md`](conventions-pagination.md).

Slice / permission availability:

| Surface | Phase | Permissions |
| --- | --- | --- |
| Objects / columns / DDL | A | `metadata:read` |
| Semantics R/W | B + Depth | read `metadata:read`; write `metadata:write` |
| Joins R/W | C + Depth | read `metadata:read`; write `metadata:write` |
| Search / join path | Depth | `metadata:read` |
| Controlled query | D | `query:run` |
| Catalog Sample | Harden | `catalog:sample` on the object's Source |
| Type Mapping | — | Role `type_mapping:read` / `type_mapping:write` only. The list is global |

All Source and catalog responses include `locator_key`. HTTP path parameters remain surrogate ids.

A route that names one Source, or a child that resolves to one Source, checks that key on that Source after the Role check (`docs/business-metadata.md` §6.1). No level uses that resource's existing not-found code. A level without the key is `403` `AUTH_FORBIDDEN`. The Role dependency still returns `403` when the Role lacks the key, including for an unknown id.

## 2. Catalog Object Shape

```json
{
  "id": "obj_01",
  "locator_key": "obj/postgresql/demo-src/public/table/orders",
  "source_id": "src_demo",
  "object_type": "table",
  "schema_name": "public",
  "name": "orders",
  "comment": null,
  "primary_key": ["order_id"],
  "business_name": null,
  "business_description": null,
  "object_category": null,
  "grain_description": null,
  "business_primary_key": null,
  "evidence_summary": null,
  "open_questions": null,
  "semantic_source": null,
  "business_semantics_ready": false,
  "semantics_updated_at": null,
  "columns": [
    {
      "id": "col_01",
      "locator_key": "col/postgresql/demo-src/public/table/orders/column/order_id",
      "name": "order_id",
      "data_type": "integer",
      "normalized_type": "integer",
      "nullable": false,
      "default_value": null,
      "comment": null,
      "business_name": null,
      "business_description": null,
      "column_semantics": null,
      "enum_catalog": null,
      "semantic_source": null,
      "field_kind": "column",
      "ordinal": 1,
      "is_present": true
    }
  ],
    "foreign_keys": [
    {
      "name": "fk_orders_customer",
      "columns": ["customer_id"],
      "ref_schema": "public",
      "ref_table": "customers",
      "ref_columns": ["id"],
      "is_present": true,
      "ref_object_id": "obj_02"
    }
  ],
  "indexes": [
    {
      "name": "ix_orders_customer_id",
      "columns": ["customer_id"],
      "is_unique": false,
      "is_present": true
    }
  ],
  "ddl": null,
  "is_present": true,
  "collected_at": "2026-08-05T02:05:00Z",
  "source": {
    "id": "src_demo",
    "key": "demo-src",
    "name": "Demo Source",
    "engine": "postgresql"
  },
  "source_size_bytes": 8192,
  "estimated_rows": 23
}
```

Identity is `source_id` (+ object coordinates). `collected_at` is optional provenance only.
`normalized_type` is the closed coarse physical type assigned by **Type Mapping** (`string` | `integer` | `number` | `decimal` | `boolean` | `date` | `timestamp` | `time` | `interval` | `binary` | `json` | `array` | `unknown`). `number` is approximate; `decimal` is exact. It is a snapshot from the last successful structure Job, not a live lookup. Native `data_type` is unchanged. MCP catalog tools omit this field.
`field_kind` is read-only on semantics writes (structure-held). `model_routing_hint` is not in this phase.
`time_semantics`, `status_semantics`, `relation_summary`, and `confidence` are removed from read and write contracts (ADR 0015); time/status meaning lives on column descriptions (and optional free-text `semantic_type` / `enum_catalog` — closed vocabulary deferred, ADR 0016); object relationships live in join edges. `business_domain` is removed from read and write contracts (ADR 0064).
`foreign_keys` and `indexes` are included on object detail (`GET /objects/{id}`, `GET /catalog/objects/resolve`, and semantics write responses); list/search endpoints return empty arrays for these fields, empty `ddl`, and null `source` / `source_size_bytes` / `estimated_rows`. On object detail, `source` exposes the owning Source identity (`id`, `key`, `name`, `engine`), `source_size_bytes` and `estimated_rows` expose collected physical estimates when available, and `foreign_keys[].ref_object_id` resolves the referenced present Catalog Object id on the same Source when available.

## 3. Browse Endpoints (A+)

| Method | Path | Permission | Purpose |
| --- | --- | --- | --- |
| `GET` | `/catalog/sources` | `metadata:read` | Page visible Source identities (id, key, name, engine), including Sources without collected objects. Accepts `source_id`, `q`, `limit`, and `offset`. A hidden or unknown id returns an empty page. |
| `GET` | `/catalog/mirror-tables` | `metadata:read` | Offset Page of visible eligible tables and existing Mirror bindings. Accepts `source_id`, exact `object_id`, literal case-insensitive qualified-name substring `q`, `limit` (default 10, max 100), and `offset`. |
| `GET` | `/catalog/objects/resolve` | `metadata:read` | Resolve an object id or full `locator_key` (`ref` query param) directly to full object detail (`CatalogObjectResponse`) |
| `GET` | `/sources/{id}/objects` | `metadata:read` | List objects (query: `q`, `object_type`, `include_absent`, `business_semantics_ready`, `limit`, `offset`) |
| `GET` | `/objects/{id}` | `metadata:read` | Object detail including columns |
| `GET` | `/objects/{id}/ddl` | `metadata:read` | DDL text when stored |
| `GET` | `/objects/{id}/semantics-changes` | `metadata:read` | **Semantics Change** Offset Page (§6) |
| `POST` | `/objects/{id}/sample` | `catalog:sample` | Catalog Sample live peek (§8) |

**Offset Page** response: `{ "items": […], "total": N, "limit": L, "offset": O }`. `limit` default 100, max 500. `total` is the filtered set. Order: `schema_name`, `name`, `object_type`.

`GET /sources/{id}/objects`: no level, or an unknown Source, is `404` `SOURCE_NOT_FOUND`. A level without `metadata:read` is `403` `AUTH_FORBIDDEN`. `GET /objects/{id}`, DDL, semantics-changes, object semantics write, and batch column semantics (`PATCH /objects/{id}/columns/semantics`) use `404` `CATALOG_OBJECT_NOT_FOUND` when the caller has no level on the object's Source. `PATCH /columns/{id}/semantics` uses `404` `CATALOG_COLUMN_NOT_FOUND` when that column's Source is hidden. Join read uses the object's not-found code. `POST /joins` and `POST /joins:batch` use `404` `CATALOG_COLUMN_NOT_FOUND` when an endpoint Source is hidden. `PATCH`, reject, restore, and delete of a join use `404` `CATALOG_JOIN_NOT_FOUND` when an endpoint Source is hidden. A level without `metadata:write` on a write is `403` `AUTH_FORBIDDEN`.

The Mirror table picker includes present PostgreSQL tables. A user with either Mirror capability can also find existing bindings for tables that have since disappeared or whose Source is no longer eligible for a new Mirror. Visibility, filters and the qualified-name match apply before the total and page. Order is Source key, schema, table name and object ID. Items identify the Catalog Object, Source, qualified table, Mirror storage schema, and the latest collected `source_size_bytes` and `estimated_rows`. Either measurement can be null. PostgreSQL reports table storage including TOAST and excluding indexes. A partitioned parent has no local size measurement. Row estimates come from the PostgreSQL planner and can be zero.

Each item also carries the existing Catalog `mirror` setting under its normal capability rules. With Source-scoped `metadata:read`, `snapshot_holder` can identify another table occupying the Source snapshot slot by `mirror_id` and `qualified_table`. Once the preceding table finishes scanning, `publication_wait` identifies it in the same format if its pending publication still defers dispatch. Each reference is nullable. Only a Mirror reader receives either reference.

Object detail (`GET /objects/{object_id}`) includes `object.mirror` as `{enabled, can_enable, can_disable, mirror_id}` or null. Source Catalog visibility gates the object. Source metadata readers see the saved setting for eligible PostgreSQL tables and existing bindings. Maintainer access with `sources:write` permits setting it. Source-scoped `metadata:read` permits the link to Source mirrors (`mirrors`) in Data access. A missing Mirror on an eligible table reads as off. A registered table that disappears can still be switched off. The client refreshes the setting after writes and uncertain outcomes. See `docs/api-contracts-source-mirrors.md` §2.

List `q` is optional. When set, it matches a literal case-insensitive substring of `schema_name`, `name`, or `business_name` (not `locator_key`, not `business_description`). `include_absent` defaults true (tombstones stay in **Current catalog**). `business_semantics_ready` is optional `true` | `false`; omit means no readiness filter.

## 3.1 Structure Diff

A **Structure Diff** belongs to a **Source** and was produced by one successful structure **Job**. It is not a Job sub-resource. Viewing: `metadata:read`. Failed or cancelled Jobs have no Diff.

| Method | Path | Permission | Purpose |
| --- | --- | --- | --- |
| `GET` | `/sources/{id}/structure-diffs` | `metadata:read` on that Source | List Diffs for this Source (newest first; **Offset Page**). No level is `404` `SOURCE_NOT_FOUND` |
| `GET` | `/structure-diffs/{id}` | `metadata:read` on the Diff's Source | Diff detail including full `changes`. No level is `404` `STRUCTURE_DIFF_NOT_FOUND` |

**Offset Page** response: `{ "items": […], "total": N, "limit": L, "offset": O }`. `limit` default 50, max 200. Order: `created_at DESC`, `id DESC`. List item includes `id`, `source_id`, `job_id`, `class`, `counts`, `created_at` (not full `changes`). Detail adds `changes`: arrays of `{ "change", "locator_key" }` plus `from`/`to` when the change is type, PK, or nullable.

`class` / `counts` match the structure **Job result** envelope (`docs/api-contracts-jobs.md`). `change` values include `object_added`, `object_removed`, `column_added`, `column_removed`, `type_changed`, `pk_changed`, `nullable_tightened`, `nullable_widened`, `comment_or_default_changed`, and FK/index kinds that do not raise `class`.

## 4. Semantics Endpoints (B + Depth)

| Method | Path | Permission | Purpose |
| --- | --- | --- | --- |
| `PATCH` | `/objects/{id}/semantics` | `metadata:write` | Patch object semantics fields (§2 shape) |
| `PATCH` | `/columns/{id}/semantics` | `metadata:write` | Patch column semantics fields |
| `PATCH` | `/objects/{id}/columns/semantics` | `metadata:write` | Batch patch column semantics by `column_name` |

Request bodies accept any subset of the writable semantics fields in §2 (not `field_kind`; not `model_routing_hint`; not the fields removed by ADR 0015 or ADR 0064). Response envelopes: object → `{ "object": … }`; column → `{ "column": … }`. Console writes set `semantic_source=user_input`; MCP writes set `semantic_source=mcp`. On HTTP: omitted keys leave fields unchanged; a present JSON `null`, blank string (trimmed empty), or empty list/object clears the field (ADR 0018).

Batch column body:

```json
{
  "columns": [
    {
      "column_name": "status",
      "business_name": "Status",
      "business_description": "Lifecycle state",
      "column_semantics": { "semantic_type": "status", "value_pattern": null, "unit": null },
      "enum_catalog": [{ "code": "OPEN", "label": "Open", "description": null }]
    }
  ]
}
```

Batch response: `{ "object": …, "updated_count": N, "requested_count": M, "skipped_columns": [{ "column_name": "…", "reason": "…" }] }`.

Rules: omit fields leave unchanged; present `null` / blank string / empty collection clears (store SQL `NULL`).

Validation:

| Code | When |
| --- | --- |
| `SEMANTIC_COLUMN_UNKNOWN` | `business_primary_key` names a column that does not exist on the object |

`semantic_type` is free text in this phase (ADR 0016); there is no `SEMANTIC_TYPE_INVALID` reject and no derived `semantic_gaps`.

## 4.1 Type Mapping Endpoints

Write-only updates return the mapping id alone. Source list member rows and Structure Diff rows expose `can_read_jobs` for links to related schedules or Job detail.

| Method | Path | Permission | Purpose |
| --- | --- | --- | --- |
| `GET` | `/type-mappings` | `type_mapping:read` | List mappings (`q`, `engine`, `origin`; **Offset Page**, `limit` default 100, max 500) |
| `PATCH` | `/type-mappings/{id}` | `type_mapping:write` | Set `normalized_type` on a non-seed row |

No POST or DELETE. These routes are global: the Role key is enough, and a Source the caller cannot open does not hide a row. **Offset Page** response: `{ "items": […], "total": N, "limit": L, "offset": O }`. Order: `engine`, `native_type`, `id`. Mapping shape: `{ "id", "engine", "native_type", "normalized_type", "origin", "created_at", "updated_at" }`. `origin` is `product` \| `job` \| `user`.

PATCH body: `{ "normalized_type": "<one of 12 buckets>" }` — any closed Normalized Type except `unknown`. Product seeds assign exact numeric natives (`numeric`, `decimal`, `money`, SQL Server `smallmoney`, Oracle `number`) to `decimal`; approximate natives stay `number`. Product seed (`origin=product`) → `TYPE_MAPPING_SEED_IMMUTABLE`. Target `unknown` → `TYPE_MAPPING_UNKNOWN_FORBIDDEN`. Missing id → `TYPE_MAPPING_NOT_FOUND`. Successful PATCH writes a **Management Audit Event** (`resource_type=type_mapping`, `action=type_mapping.patch`).

## 5. Join Endpoints (C + Depth)

### Join edge shape

```json
{
  "id": "join_01",
  "from_column_id": "col_a",
  "to_column_id": "col_b",
  "from_column_locator_key": "col/postgresql/demo-src/public/table/orders/column/order_id",
  "to_column_locator_key": "col/postgresql/demo-src/public/table/order_lines/column/order_id",
  "evidence": "FK fk_order_lines_order",
  "join_kind": "INNER",
  "join_expression": "a.order_id = b.order_id",
  "created_by_user_id": "user_001",
  "created_at": "2026-08-05T03:00:00Z",
  "is_rejected": false,
  "rejected_at": null,
  "rejected_by_user_id": null
}
```

`is_rejected` is computed from `rejected_at`. Console, HTTP, and MCP delete are limited to human-created, non-rejected rows (`created_by_user_id` set). There is no join `origin` field and no **Join Change** HTTP resource.

| Method | Path | Permission | Purpose |
| --- | --- | --- | --- |
| `GET` | `/objects/{id}/joins` | `metadata:read` | List joins touching object, including rejected rows (**Offset Page**) |
| `POST` | `/joins` | `metadata:write` | Create a single edge (Console/User; **Join Change** attester `human`); duplicate pair refused |
| `POST` | `/joins:batch` | `metadata:write` | Batch create; asserted known pairs skipped; rejected pairs reported (`rejected_count`), not overwritten or restored |
| `PATCH` | `/joins/{id}` | `metadata:write` | Amend evidence/kind/expression only; does not change `created_by_user_id` |
| `POST` | `/joins/{id}/reject` | `metadata:write` | **Join Rejection** |
| `POST` | `/joins/{id}/restore` | `metadata:write` | Lift **Join Rejection** |
| `DELETE` | `/joins/{id}` | `metadata:write` | Remove a human-created, non-rejected edge |
| `GET` | `/joins/path` | `metadata:read` | Join path lookup (omits rejected rows) |

**Offset Page** response for `GET /objects/{id}/joins`: `{ "items": […], "total": N, "limit": L, "offset": O }`. `limit` default 50, max 200. Order: `created_at ASC`, `id ASC`. `total` is joins that touch this object, including rejected rows. No filter parameter in this slice (same default-include as **Current catalog** tombstones).

Batch request:

```json
{
  "joins": [
    {
      "from_column_id": "col_a",
      "to_column_id": "col_b",
      "evidence": "…",
      "join_kind": "INNER",
      "join_expression": null
    }
  ]
}
```

Batch response: `{ "created_count": 1, "already_known_count": 0, "rejected_count": 0, "items": [Join] }`. Asserted known pairs increment `already_known_count`. Rejected pairs increment `rejected_count` and appear in `items` with `is_rejected`; evidence is not overwritten and the row is not restored.

Path query params: `start` (object or column id or locator_key), optional `target`, optional `q` (question text; ranks objects already reachable from `start` within `max_hops`), `max_hops` (1–5, default 1; at most that many hops in every mode), `top_targets` (default 3). `target` and `q` may be combined; an explicit `target` still walks that pair and does not rank.

Path response: `{ "paths_found": N, "paths": […], "direct_joins": […], "reason": null | "…", "rank_mode": null | "vector" | "lexical" }`.
`rank_mode` is set when `q` is present and `target` is omitted (vector complete state or lexical process state on the reachable set) and `null` otherwise. A serving-time embed or neighbor failure is the same Problem Code as Catalog Search. `reason` may be set when no usable path is returned (e.g. `TARGET_UNREACHABLE` when the reachable set is empty or the rank window is empty). A start that cannot expand is `JOIN_PATH_UNAVAILABLE` (including when `q` is set). `direct_joins` is filled when start is a column and `max_hops=1`, including the `q` mode. `q` candidates are constructed from the reachable set inside the start Source's graph. An explicit `target` the caller has no level on is `404` `CATALOG_OBJECT_NOT_FOUND` before path lookup. A level without `metadata:read` is `403` `AUTH_FORBIDDEN`. An explicit `target` may be on another Source when the caller can read both ends; open-ended exploration and `q` stay in the start Source graph.

Reject joins that lack evidence with `JOIN_EVIDENCE_REQUIRED`. Self-loop → `JOIN_INVALID`. Duplicate create on an asserted pair → `JOIN_ALREADY_DEFINED` (message includes join id). Single `POST /joins` create or `PATCH` amend on a rejected pair → `JOIN_REJECTED` (batch reports via `rejected_count` instead). Reject of an already-rejected row → `JOIN_ALREADY_REJECTED`. Restore of an asserted row → `JOIN_NOT_REJECTED`. `DELETE` of an automatic edge (`created_by_user_id` null) → `JOIN_DELETE_AUTOMATIC` (including when the row is also rejected; automatic is checked first). `DELETE` of a rejected human-created row → `JOIN_REJECTED`. Create is `201`.

## 6. Search Endpoints (Depth)

| Method | Path | Permission | Purpose |
| --- | --- | --- | --- |
| `GET` | `/catalog/objects/search` | `metadata:read` | Cross-Source object search |
| `GET` | `/catalog/columns/search` | `metadata:read` | Cross-Source column search |

Query params: `q` (**required**, non-empty after strip for both objects and columns), `source_id`, `object_type`, `limit` (default 20, max 100), `offset`. Missing, empty, or whitespace-only `q` is `400 CATALOG_SEARCH_QUERY_REQUIRED` (domain-owned; HTTP does not emit `422 REQUEST_INVALID` for emptiness). MCP `search_objects` / `search_columns` use the same code in the tool-error envelope.

Both ranking paths receive only Sources on which the caller holds `metadata:read`. An empty set is an empty page and is not treated as every Source. A `source_id` the caller cannot read is `200` with empty `items` and the page's `rank_mode`. It is not a not-found error. An MCP search that passes a `source_locator_key` the caller cannot open is `SOURCE_NOT_FOUND` in the tool-error envelope before the page is built.

**Top-K Read** response: `{ "items": […], "limit": L, "offset": O, "rank_mode": "vector" | "lexical", "truncated": B }`. No `total`. `rank_mode` names the path that produced this page: `vector` when an embedding **Model Service** is in use, the purpose is not closed, and ready is true; `lexical` when those bits are off (process state). The two values do not mean "this request fell back". Complete-state ranking is approximate neighbor order: a bounded HNSW candidate set on `halfvec(1024)`, reranked at full precision, then distance `< 1` and a `target_id` tiebreaker (`COLLATE "C"`). A filtered scope of 10000 rows or fewer is exact. The page is still `k` store rows. Process-state ranking is the portable lexical ladder (ADR 0041): exact locator/name → prefix → name substring → business name/description substring, then a locator/`id` tiebreaker (`COLLATE "C"`). `source_id` and `object_type` bind both paths. `limit` / `offset` slice the declared window; `truncated` is true when the window has rows beyond this slice. An `offset` past the window is `200` with empty `items`. An empty neighbor list is a successful empty vector page. If the query embedding call fails or exceeds the model API timeout, the request is `CATALOG_SEARCH_EMBED_FAILED` (`503`). Neighbor-score failure other than platform time is `CATALOG_SEARCH_NEIGHBOR_FAILED` (`503`) (`refraq_catalog_search_vector_errors_total{reason=embed_failed|no_vectors|neighbor_failed}`). Semantic neighbors come from the store (`k` rows), not a process-local full scan. HTTP and MCP share this rank. Per-Source list `q` is not this ranking.

Process-wide overload: `PLATFORM_CAPACITY_EXCEEDED` (`503` + `Retry-After`) when in-flight HTTP work is at the cap, the platform pool is exhausted, or the platform database refuses a new connection (ADR 0040). A platform short read canceled by `statement_timeout` is `PLATFORM_TIMEOUT` (`504`, no `Retry-After`), not `QUERY_TIMEOUT` and not a lexical page when vector Search was on.

### `GET /objects/{id}/semantics-changes`

Permission: `metadata:read` on the object's Source. No level is `404` `CATALOG_OBJECT_NOT_FOUND`. A level without the key is `403` `AUTH_FORBIDDEN`. **Offset Page** of **Semantics Change** events for that Catalog Object (object-level and column-level patches), newest first: `{ "items", "total", "limit", "offset" }`. `limit` default **50**, max **200**. Optional query filters: `scope` (`object` | `column`), `column_id`, `field_name`, `semantic_source` (`mcp` | `user_input`).

Item: `{ "id", "object_id", "column_id", "column_name", "field_name", "old_value", "new_value", "semantic_source", "actor_user_id", "actor_display_name", "created_at" }`. `column_id` and `column_name` are null for object-level fields (`column_name` is also null if the column was later removed). `actor_display_name` resolves the actor's display name or account when available without requiring `users:read`. Last write still wins; this list does not restore.

## 7. Controlled Query (D)

### `POST /sources/{id}/query`

Permission: `query:run` on that Source. No level is `404` `SOURCE_NOT_FOUND`. A level without `query:run` is `403` `AUTH_FORBIDDEN`.

Request:

```json
{
  "sql": "SELECT order_id FROM orders LIMIT 10",
  "max_rows": 100
}
```

Response `200`:

```json
{
  "columns": ["order_id"],
  "rows": [["1001"]],
  "truncated": false,
  "duration_ms": 12
}
```

Errors:

| code | When |
| --- | --- |
| `QUERY_NOT_READONLY` | DDL/DML/unclassified, parse failure, row locking, blocked functions |
| `QUERY_MULTI_STATEMENT` | More than one statement |
| `QUERY_TIMEOUT` | Exceeded timeout |
| `ADMISSION_CAPACITY_EXCEEDED` | Admission pool is full (`503` + `Retry-After`) |
| `ADMISSION_ACTOR_LIMIT_EXCEEDED` | This actor already holds the admission share (`429` + `Retry-After`) |
| `PLATFORM_CAPACITY_EXCEEDED` | Platform in-flight cap, pool checkout timeout, or platform database refused a connection (`503` + `Retry-After`) |
| `PLATFORM_TIMEOUT` | Platform short read or short write canceled by `statement_timeout` (`504`) |
| `QUERY_ROW_LIMIT` | Rejected before run if max_rows above platform cap |

Every attempt writes a management audit event (statement summary or hash, never Source secret).

Envelope notes: request `max_rows` defaults to **100** when omitted; values above the `query_max_rows` **System Parameter** (seed **1000**, range 100–10000) are rejected with `QUERY_ROW_LIMIT` before connect. Platform timeout is `query_timeout_sec` (seed **30**, range 5–3600), enforced both at the application boundary and via engine statement/command timeout. L4 SQL guards parse a single statement with a dialect-aware AST (sqlglot) for the Source engine and fail closed on write nodes, `INTO`, row locks, blocked functions, or unparseable SQL. Prefer a read-only database account on the Source as defense in depth; platform SQL guards remain mandatory.

#### MySQL result cells

For MySQL Sources, binary cells in `rows` use a Base64 object. For example, the bytes `FF 00` are `{"encoding":"base64","data":"/wA="}`. The decoded cell type supplied by the driver determines which cells are binary. `data` uses the standard Base64 alphabet with padding where required (RFC 4648 §4). An empty binary cell is `{"encoding":"base64","data":""}`. SQL `NULL` is JSON `null`.

MySQL text and JSON documents returned by the driver are JSON strings. `DECIMAL` values are exact decimal strings. Temporal values follow the declared temporal representation.

## 8. Catalog Sample

### `POST /objects/{id}/sample`

Permission: `catalog:sample` on the object's Source. No level is `404` `CATALOG_OBJECT_NOT_FOUND`. A level without `catalog:sample` is `403` `AUTH_FORBIDDEN`.

Request:

```json
{
  "columns": ["order_id", "status"],
  "filters": [
    { "column": "status", "op": "eq", "value": "open" }
  ],
  "order_by": [{ "column": "order_id", "direction": "asc" }],
  "offset": 0,
  "limit": 50,
  "include_sql": false
}
```

| Field | Notes |
| --- | --- |
| `columns` | Optional column subset; omit or null → `SELECT *`; empty list → `SAMPLE_FILTER_INVALID` |
| `match` | Optional `all` (AND) or `any` (OR) combinator across `filters`. Default `all` |
| `filters` | Optional list of `{ column, op, value }`. Ops: `eq`, `ne` (legacy `neq` alias accepted at ingress), `gt`, `gte`, `lt`, `lte`, `between`, `in`, `not_in`, `contains`, `not_contains`, `starts_with`, `ends_with`, `is_null`, `is_not_null`. `value` is a string for scalar/pattern ops, `[low, high]` for `between`, a non-empty string list (max 100) for `in`/`not_in`, and omitted/null for `is_null`/`is_not_null`. Numeric columns validate and emit typed numeric SQL literals. Entries without `column` are ignored |
| `order_by` | Optional; without it, pagination order is unstable (especially `offset > 0`) |
| `offset` | Default **0**; must be ≥ 0 |
| `limit` | Default **50**; must be ≥ 1 |
| `include_sql` | Default **false**; when true, response includes compiled `sql` |

Hard cap: `offset + limit` must be ≤ `query_max_rows` (seed **1000**); otherwise `QUERY_ROW_LIMIT` before connect. Platform timeout matches Controlled Query (`query_timeout_sec`). Admission matches Controlled Query (`ADMISSION_CAPACITY_EXCEEDED` / `ADMISSION_ACTOR_LIMIT_EXCEEDED`).

Response `200`:

```json
{
  "columns": ["order_id", "status"],
  "rows": [["1001", "open"]],
  "truncated": false,
  "duration_ms": 12,
  "offset": 0,
  "limit": 50,
  "has_more": false,
  "sql": null
}
```

`has_more` is heuristic: true when the page returned exactly `limit` rows (not a `COUNT(*)`). `sql` is present only when `include_sql` is true.

MySQL `rows` use the Controlled Query cell encoding, including tagged Base64 for binary values and JSON `null` for SQL `NULL`. See [MySQL result cells](#mysql-result-cells).

Errors: same Controlled Query codes when execution/guards fail (`QUERY_NOT_READONLY`, `QUERY_TIMEOUT`, `QUERY_ROW_LIMIT`, …), plus:

| code | When |
| --- | --- |
| `CATALOG_OBJECT_NOT_FOUND` | Unknown object id |
| `SAMPLE_OBJECT_TYPE_UNSUPPORTED` | Catalog Sample on `procedure` or `function` |
| `SAMPLE_COLUMN_UNKNOWN` | `columns` / filter / `order_by` references a column not on the object |
| `SAMPLE_FILTER_INVALID` | Unknown filter op, empty `columns` list, or invalid filter payload |

Audit: every attempt writes `action=catalog.sample` on `resource_type=catalog_object` (statement summary/hash, never Source secret).

**Mid-term (versioned, not v1):** may add single-table ops `gt` / `gte` / `lt` / `lte` / `in` / `is_not_null` and richer order UX. Never joins, aggregates, arbitrary SQL fragments, default `total_count`, or MCP sample tool.

**Not this endpoint:** caller-submitted SQL remains `POST /sources/{id}/query` (`query:run`).

## 8a. Metadata External Service Health (`GET /metadata/service-health`)

Purpose: return Metadata external service health (Metadata MCP + Metadata external HTTP routes) over `window` (`1h` | `24h` | `7d`), 7-day SLO attainment and error budget, capability/target breakdown, top error codes, caller usage, and dependency health (MCP liveness, vector index, embedding service, admission concurrency).

- Requires: authenticated User and `metadata:read` or `host:read`. Caller identities (`user_id`, `user_label`, `pat_id`) are revealed only when the caller holds `host:read`; otherwise redacted.
- Response `200`: `{ "window": "1h" | "24h" | "7d", "status": "healthy" | "attention" | "unhealthy", "reasons": string[], "total_calls", "service_errors", "caller_rejects", "service_error_rate", "caller_reject_rate", "p95_ms": number | null, "slo": { "availability_target", "latency_target_ms", "attainment", "error_budget_remaining", "budget_exhausted", "latency_compliant" }, "series": [{ "ts", "calls", "service_errors", "caller_rejects" }], "capabilities": [{ "capability", "calls", "service_errors", "caller_rejects", "service_error_rate", "caller_reject_rate", "p95_ms", "targets": [...] }], "top_codes": [{ "code", "count", "classification" }], "clients": [...], "dependencies": { "mcp_probe_status", "mcp_probe_target", "mcp_prom_up", "mcp_inconsistent", "mcp_loop_lag_seconds", "prom_available", "index", "embedding_service", "admission" } }`.

## 9. Non-Goals

- Access below one Catalog Object, column, or row
- Filtering **Type Mapping** by Source
- A Source Mirror read on this surface
