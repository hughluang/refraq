# refraq API Contracts: Entity Data

## 1. Purpose

This document defines the **Entity Data API** (Data API), the versioned HTTP surface for consuming published **Business Entity** data. Callers discover Business Domains and readable Entities, inspect the schema of a serving head, and read or write its rows. The public base path is `/api/data/v1`; the API process serves `/data/v1`.

It does not define Business Entity authoring, publish, deprecate, or table-drop Jobs (`docs/api-contracts-entity.md`). It is not a **Data Channel** and not ISC `/v1/serving`. The Metadata MCP does not expose this surface. Entity MCP `get_row` and `query_rows` call this service; their arguments and Entity SQL are `docs/api-contracts-entity-mcp.md`. Every verb is subject to **Entity Access Control**: what a caller sees and may write is compiled from its **Access Grant**s (`docs/business-entity-access.md`); the access-specific shapes, codes, and narrowing are `docs/api-contracts-entity-access.md` §5.

Related boundaries:

- Business Entity definition and lifecycle: `docs/business-entity.md`, `docs/api-contracts-entity.md`
- Problem Details and Problem Codes: `docs/conventions-errors.md`
- **Offset Page** and keyset admission: `docs/conventions-pagination.md`
- **Instant** wire form: `docs/conventions-time.md`
- Permissions: `docs/business-login-auth.md` §8
- Entity Access Control: `docs/business-entity-access.md`, `docs/api-contracts-entity-access.md`
- User PAT: `docs/business-user-tokens.md`
- OAuth delegation and resource discovery: `docs/business-oauth-delegation.md`, `docs/api-contracts-oauth.md`
- Entity database connection and pool: `docs/env.md`
- Entity MCP tools that call this service, and Entity SQL: `docs/api-contracts-entity-mcp.md`
- System Parameter policy: `docs/business-system-parameters.md` §5
- Terminology: `docs/glossary.md`

## 2. Positioning And Scale

### 2.1 What This Surface Is

- An online synchronous data plane around a self-owned Business Entity: schema discovery plus head-table row create, read, update, delete, query, conditional write, and upsert.
- External integrators and the Console's Entity data page act as a User. The API does not require `console:access` and introduces neither a separate consumption workspace nor a machine **Client**.
- Transport is synchronous HTTP. Work does not run as a **Job** or **Scheduled Task**.

### 2.2 What This Surface Is Not

1. Not the Console definition / authoring API (that surface addresses by opaque Entity `id`).
2. Not a **Data Channel**. Channel responsibility is not narrowed. Dual-write of the same head table is allowed. The stored row is not tagged with provenance. An equal update does not write. The entity **Change Log**, not the row, carries the source. Unique constraints arbitrate.
3. Not an ISC serving drop-in: no opaque `cursor` / `next_cursor`, no `rows:by-keys`, no message queue. Walks use explicit `after_row_id`. Errors use 422 Problem Details, not serving's 400.
4. Not the Metadata MCP tool surface. That host does not expose definition, schema, or row verbs and does not open an entity pool. Entity MCP `get_row` and `query_rows` call this service and read through the same Profile Views (`docs/api-contracts-entity-mcp.md`).
5. Not an authoring surface. The Console data page calls this API to browse rows; Console authoring does not call this API's schema verb.
6. Not a definition authoring directory. `POST /data/v1/domains` lists Business Domains with counts of readable serving Entities. `POST /data/v1/entities` lists those Entities. Browsing definitions (including unpublished or ungranted definitions where permitted) uses `GET /entities` under `entity:read`.

### 2.3 Scale Layering

A single Entity Table may reach on the order of 10 million rows. This API is the online synchronous plane: point get, selective Offset pages, `after_row_id` keyset walks, and writes of at most 1000 rows per request. First-load of tens of millions of rows, full refresh, and cross-source assembly belong to a **Data Channel**. Looping `create-many` to load millions is legal and not recommended.

### 2.4 Visibility And Lifecycle

- Only the metadata **head** (latest published version that still has a table) is visible. After a successor publish, schema and row verbs move to the new table. It starts empty by default. A successful `preserve_rows` publish retains row IDs and the values of retained columns (`docs/api-contracts-entity.md` §5.5).
- Path `{table_name}` is the Entity stem. The service resolves head metadata and the caller's compiled shape. Reads select from the caller's **Profile View** of the head; writes address the head physical table. Neither goes through the stem view.
- Platform `row_id` is server-issued. Clients must not submit it on create. An **Entity Reference** stores the target **Business Key** value without existence checks, foreign keys, or cascades. Encoding follows the reference snapshot frozen at publish.
- Dictionary codes: writable = head snapshot ∩ Dictionary active set; filterable = full snapshot codes. Schema exposes `codes[].writable`.
- Deprecated Entity → `422 ENTITY_DEPRECATED`. No head table, or a head whose reference attributes lack a reference snapshot, → `422 ENTITY_NOT_SERVING`. While any version is `publishing`, schema and reads succeed with `entity.writable=false`; writes → `422 ENTITY_PUBLISHING`.

### 2.5 Explicit Non-Goals (Surface)

No soft delete, aggregates, partial success / 207, top-level array bodies, composite unique keys, serving opaque cursor / by-keys / MQ, a separate `query-capabilities` verb, kebab `table_name` aliases, Job-backed load or full export, row-level **Management Audit Event**, ETag, Idempotency-Key, or a single batch larger than 1000. Calls on this API (including via PAT) do not produce Management Audit Events; each call that reaches the access decision appends one Entity Access Log record (`docs/business-entity-access.md` §16). Point get by the head **Business Key** is in scope (§6).

## 3. Cross-Cutting Rules

### 3.1 Transport

Every verb is `POST` with `Content-Type: application/json` and a JSON object body. Success responses use `application/json` except `204` delete. Every HTTP failure uses RFC 9457 Problem Details (`application/problem+json`). `type` is `urn:refraq:problem:{CODE}`. First-party clients branch on `code`.

All operations, including discovery, accept a Session cookie or `Authorization: Bearer` with a **User PAT** or a **Delegated Access Token** for `data_api`. Request the OAuth resource `{origin}/api/data` without `v1`. A token for `api`, `metadata_mcp`, or `entity_mcp` cannot authenticate a Data API request, even with the same scopes. Without a valid Session, a missing, invalid or wrong-resource Bearer returns `401`; missing **Permission** after authentication returns `403 AUTH_FORBIDDEN`.

Every response echoes `X-Request-ID`. Success bodies do not include `request_id`. Instants on the wire follow `docs/conventions-time.md`.

Missing body, non-JSON, non-object body, or unknown top-level keys (including `cursor` and `keys`) → `422 REQUEST_INVALID`. `schema`, `get`, and `query` also accept top-level `narrow` (`docs/api-contracts-entity-access.md` §5.6); write verbs reject it. The service validates in the order in §10 so the framework does not reject before authentication.

### 3.2 Addressing And Definition Boundary

The site strips only the leading `/api` before forwarding to the API process. Unless marked public, paths in this contract are process paths.

| Operation | API process | Public path |
| --- | --- | --- |
| Discover Business Domains | `POST /data/v1/domains` | `POST /api/data/v1/domains` |
| Discover Entities | `POST /data/v1/entities` | `POST /api/data/v1/entities` |
| Inspect schema or dictionary codes, read or write rows | `POST /data/v1/entities/{table_name}/{verb}` | `POST /api/data/v1/entities/{table_name}/{verb}` |

Discovery takes no `table_name`. Pass a returned domain `id` as `domain_id` to filter the Entity list. Use a returned `table_name` for the per-Entity verbs in §4, never an Entity id or a physical table name. An unregistered name and an Entity with no effective grant for the action both return `404 ENTITY_NOT_FOUND` with the same `detail`. An unknown verb returns `404 HTTP_NOT_FOUND` before authentication. A non-`POST` method on a known route returns `405 HTTP_METHOD_NOT_ALLOWED`.

Definition and lifecycle operations stay under `/entities` (public `/api/entities`) and address individual definitions by opaque `id`. For example, `DELETE /entities/{id}` deletes a never-published definition; `POST /data/v1/entities/{table_name}/delete` deletes one row. There are no compatibility routes, redirects, or identifier fallbacks for consumption.

### 3.3 Permissions

| Permission | Covers |
| --- | --- |
| `entity:data_read` | `domains`, `entities`, `schema`, `dictionary-codes`, `get`, `query` |
| `entity:data_write` | Write verbs additionally require this key |

Write verbs require both `entity:data_read` and `entity:data_write`. Neither is implied by `entity:read` / `entity:write` / `entity:drop_table` / `entity:access_manage`, and the reverse is also false. There is no any-of combination across definition and data keys. Only `super_admin` holds the data keys by default; they are **not** seeded onto `operator`. Other Roles receive them by explicit grant.

The data keys are master switches. Beyond them, a read needs an effective **Access Grant** with `read`, and a write needs one effective grant with `write` that attributes the whole request (`docs/business-entity-access.md` §9–§10). Holding every key, including `super_admin`, does not bypass grants.

Withdrawn names that must not appear as product Permission keys: `entity:consume`, `entity:consume_write`, `entity:read_rows`, `entity:write_rows`, `entity:access`, `entity:access_write`.

### 3.4 Entity Database

Persistent API opens process-local entity owner and reader pools separate from the metadata pool (`docs/env.md`). Reads run on the reader connection against the caller's **Profile View** with the signed access context set for the transaction; writes run on the owner connection in one transaction with the attribution check. The Metadata MCP process and Beat do not open those pools. The Entity MCP process opens the reader pool for its row tools and for Entity SQL, and a separate signer pool to sign the context. It does not open the owner pool. `schema` uses only the metadata engine and the compiled policy. Memory store mode: `schema` succeeds; row verbs that need the entity database return `503 PLATFORM_CAPACITY_EXCEEDED`. Missing `ENTITY_DATABASE_URL` or `ENTITY_READER_DATABASE_URL` on persistent API fails fast at startup. A persistent API or worker also fails fast when `entity_data`, `entity_access`, `acl`, or `channel_dataset` is absent on the entity database. Startup does not create those schemas. `/readyz` does not probe the entity database.

The application validates the public page-size policy; `entity_access.profile_page_sql` and the `SECURITY DEFINER` execution wrapper `entity_access.profile_page` do not duplicate a business row cap or read System Parameters. They retain type, non-null, positive-limit, offset/after, sort-column and direction, schema, owner, `session_user` SELECT privilege, column, and filter checks, controlled SQL construction, and the fixed security context and `search_path`. Removing the duplicate cap is not a security enhancement or a complete resource quota. Existing installations must update these functions through Entity bootstrap before running the application (`docs/development.md`).

## 4. Verb Table

Core logic lives under `backend/entity/data/` (capabilities, head, schema, values, filters, paging, sql, service). HTTP adapters are `backend/entity/routers/data.py`; request shapes are `backend/entity/schemas/data.py` — same `routers/` / `schemas/` layer as definition, with published surface still `backend.entity.routers.*`. There is no REST `/rows` collection. Reads use `POST` (single-method data plane; no GET cache contract).

| Verb | API process path | Request body | Success | Permission | Entity DB |
| --- | --- | --- | --- | --- | --- |
| domains | `POST /data/v1/domains` | `{}` | `200 { "items": […], "uncategorized_entity_count": N }` | `entity:data_read` | no |
| entities | `POST /data/v1/entities` | `{ domain_id?, include_subdomains?, uncategorized?, query_text?, limit?, offset? }` | `200` Offset Page of readable serving Entities | `entity:data_read` | no |
| schema | `POST /data/v1/entities/{table_name}/schema` | `{}` | `200` schema document | `entity:data_read` | no |
| dictionary-codes | `POST /data/v1/entities/{table_name}/dictionary-codes` | `{ "attribute": "…", query_text?, limit?, offset? }` | `200` Offset Page of `{ "code", "label", "writable" }` | `entity:data_read` | no |
| create | `POST /data/v1/entities/{table_name}/create` | `{ "values": {…} }` | `201 { "row": {…} }` | `entity:data_read` + `entity:data_write` | yes |
| create-many | `POST /data/v1/entities/{table_name}/create-many` | `{ "items": [ { "values": {…} }, … ] }` length 1–1000 | `201 { "rows": […] }` same order as `items` | `entity:data_read` + `entity:data_write` | yes |
| get | `POST /data/v1/entities/{table_name}/get` | `{ "row_id": N }` or `{ "business_key": v }` | `200 { "row": {…} }` | `entity:data_read` | yes |
| update | `POST /data/v1/entities/{table_name}/update` | `{ "row_id": N, "values": {…} }` or `{ "business_key": v, "values": {…} }` | `200 { "row": {…} }` | `entity:data_read` + `entity:data_write` | yes |
| delete | `POST /data/v1/entities/{table_name}/delete` | `{ "row_id": N }` or `{ "business_key": v }` | `204` empty body | `entity:data_read` + `entity:data_write` | yes |
| query | `POST /data/v1/entities/{table_name}/query` | Offset or keyset (§7) | `200` Offset Page or Entity Data Keyset Page | `entity:data_read` | yes |
| update-where | `POST /data/v1/entities/{table_name}/update-where` | `{ "filters": …, "set": {…} }` | `200 { "affected": N }` | `entity:data_read` + `entity:data_write` | yes |
| delete-where | `POST /data/v1/entities/{table_name}/delete-where` | `{ "filters": … }` | `200 { "affected": N }` | `entity:data_read` + `entity:data_write` | yes |
| upsert | `POST /data/v1/entities/{table_name}/upsert` | `{ "key"?: "…", "values": {…} }` | insert `201` / update `200` `{ "row": {…} }` | `entity:data_read` + `entity:data_write` | yes |

Verb names are lowercase kebab. Qualifiers use a base verb plus a suffix (`-where`, `-many`). Keep `create-many` (not `batch-create` / `bulk-create`): same style as `*-where`, and it does not imply Job or ETL.

Body key mutual exclusion → `422 REQUEST_INVALID`: `update` with `filters`; `create` with `items`; `create-many` with top-level `values`.

## 5. Outbound Schema

`POST /data/v1/entities/{table_name}/schema` requires body `{}`. For the Entity in §5.1, the public request is:

```http
POST /api/data/v1/entities/material/schema HTTP/1.1
Host: console.example.com
Authorization: Bearer <data_api_access_token>
Content-Type: application/json

{}
```

The attribute set is the caller's shape on the head: only attributes in the caller's compiled shape, never the full head when access control removes columns. It omits draft shapes, a publishing successor, superseded versions, and authoring fields (alignment, Job, physical table name, `behind`, and similar). Access additions (`attribute_id`, `presentation`, `writable`, `withheld_field`, `access`) are `docs/api-contracts-entity-access.md` §5.2. Top-level `inbound_references` lists `[{ "entity_id", "table_name", "entity_name", "attribute", "attribute_display_name" }]` from serving heads whose Entity and referencing attribute are both in the caller's `read` shape.

Lifecycle matches reads: schema `200` if and only if get/query are available; deprecated or missing head → `422`; publishing → `200` with `entity.writable=false`.

Schema is read-only metadata plus Dictionary; it does not open an entity-database connection. Shape cache identity is `head.version_id` plus `access.policy_revision` and the caller's effective grant set. `operators`, `upsert_key`, and fixed `limits` share the rules used by the filter compiler, pagination, and upsert. `limits.page_limit_max` is read from the effective `entity_page_limit_max` on each schema request, not frozen with the shape cache.

### 5.1 Response Shape

```json
{
  "entity": {
    "id": "ent_01HZX",
    "table_name": "material",
    "name": "Material",
    "description": "…",
    "writable": true
  },
  "head": {
    "version_id": "0123456789abcdef",
    "version": 1
  },
  "row_id": {
    "type": "integer",
    "operators": ["eq", "ne", "in", "gt", "gte", "lt", "lte", "is_null"]
  },
  "business_key": "sku",
  "title_attribute": "sku",
  "attributes": [
    {
      "name": "sku",
      "display_name": "SKU",
      "type": "string",
      "required": true,
      "unique": true,
      "indexed": false,
      "access_patterns": ["exact", "prefix"],
      "business_key": true,
      "description": "SKU code",
      "config": { "max_length": 32 },
      "operators": ["eq", "ne", "in", "contains", "is_null"],
      "upsert_key": true
    }
  ],
  "limits": {
    "page_limit_default": 50,
    "page_limit_max": 200,
    "filter_leaves_max": 20,
    "filter_depth_max": 8,
    "filter_in_values_max": 1000,
    "row_write_max": 1000
  }
}
```

Rules:

- `entity.id` is for correlation, not the routing entry. Path addressing stays `table_name`.
- `head` does not expose the physical table name.
- `row_id` is separate from `attributes`.
- Top-level `business_key` is the head attribute name marked `business_key`, or `null` when the head has none.
- Top-level `title_attribute` is the Entity's `title_attribute` when that attribute is present in the caller's compiled `attributes` shape and has type `string` or `text`, otherwise `null` (so hidden column names never leak).
- Attribute objects keep the definition attribute keys (`docs/api-contracts-entity.md` §3.1): `name`, `display_name`, `type`, `required`, `unique`, `indexed`, `business_key`, `description`, `config`.
- `access_patterns` lists effective lookup patterns. It includes `exact` for every Business Key and `prefix` for string keys, even when `indexed` is false. Use the definition API to read editable declarations.
- Additional keys: `operators`; `upsert_key` (true when `unique` and type is not `number` or `json`, **including** `boolean`); for `dictionary`, `dictionary`, `codes` (at most 50 entries in snapshot order as `[{ "code", "label", "writable" }]`), and `codes_truncated` (`true` when the snapshot has more than 50 codes, otherwise `false`; callers page or search full codes via `POST /data/v1/entities/{table_name}/dictionary-codes`); for `reference`, `target` as on definition reads (`{ entity_id, name, table_name, business_key, title_attribute }`) except that `target.business_key` is the attribute name stored in the head reference snapshot and `target.title_attribute` is filtered to the caller's readable target shape, `target` is `null` when the caller has no effective `read` grant on the target Entity under the request `narrow`, and `operators` are the operators of the snapshotted target Business Key type (`string` or `integer`). `entity:write` and `entity:access_manage` do not make a target visible. A self-reference is visible, because the caller is already reading that Entity.
- `limits.page_limit_default` stays 50. `limits.page_limit_max` is the effective System Parameter value at read time; 200 in the example is the seed, not a fixed ceiling. Clients must still handle a later parameter change before their query.
- `limits.row_write_max` is 1000 and is shared by `create-many` and conditional writes.

## 6. Row Write And Read Bodies

- `values` / `set` keys are attribute names in the caller's shape. Present `row_id`, `__withheld`, or a name outside the shape (unknown or hidden alike) → `422 ENTITY_ROW_INVALID`. `update` with `values: {}` or empty `set` → `422`.
- An equal update does not write. `update`, an upsert that finds the row, and `update-where` skip a row whose assigned values already equal the stored values. `update` and that upsert still return the current row. `update-where` counts only rows that changed. The stored row is not tagged with provenance. The entity **Change Log** carries the source of a write that does change a row.
- `get` / `update` / `delete` address one row by exactly one of `row_id` or `business_key`. Both, or neither, → `422 REQUEST_INVALID`. `business_key` when the head has no Business Key, a value that does not match the Business Key type, or a blank or whitespace-only string, → `422 REQUEST_INVALID`. Malformed `row_id` → `422 REQUEST_INVALID`. Missing row, or a row the caller cannot see → `404 ENTITY_ROW_NOT_FOUND`.
- `update` and `update-where` must not change the Business Key attribute. A present key for that attribute, including a value equal to the current one, → `422 ENTITY_ROW_INVALID`.
- Every write is attributed to one **Access Grant** and may write only columns that grant presents in `clear`; otherwise `403 ENTITY_ACCESS_WRITE_DENIED` (`docs/api-contracts-entity-access.md` §5.4).
- `fields` is query-only and may include `row_id`. Empty `fields` → `422`. Write responses and get return the full row of the caller's shape. Query items return the requested `fields`, or that full row when `fields` is omitted. When the shape's `withheld_field` is `"__withheld"`, get, query, and write rows include `"__withheld": [names]` (an empty array when no cell on that row is withheld), including a query whose `fields` list does not name it. A shape that does not withhold omits the key. Withheld cells are `null`.
- Write responses do not carry `head.version_id`. Callers that need drift detection call schema again.
- HTTP `get` and `query` (offset and keyset) accept `include_clear_user_fields` (boolean, default `false`, other types return `422 REQUEST_INVALID`). When true, the response adds a top-level `clear_user_fields` array of projected User attribute names. The policy used for this read must specify at least one level and every level must be clear. Mixed levels exclude the whole column. Clients must still skip null and withheld cells. The response preserves scalar ids and supplies no directory labels. With the flag omitted or false the array is absent.
- `get` and `query` accept an optional boolean `resolve_references` (default `false`; non-boolean → `422 REQUEST_INVALID`). When `true`, `row` / `items` keep their exact scalar values and the response adds top-level `"references"`, keyed by readable target `table_name`, each entry `{ "entity_id", "name", "table_name", "business_key", "title_attribute", "available", "resolved": [{ "business_key", "row_id", "label" }] }`. Resolution is strictly 1-hop (`depth = 1`), skips masked or withheld source cells, deduplicates keys across rows and columns per target Entity, and reads through the caller's target **Profile View** with the same `narrow` on self-references and on cross-entity targets. A target the narrowed identity cannot read is omitted: schema `target` is `null`, and resolution adds no label. `available: false` (never failing the outer read) when a target Entity is pending, over combination limit, or not serving. The access log verb `resolve` records that `narrow`.

### 6.1 create-many

- Body `{ "items": [ { "values": {…} }, … ] }`. Length 1–1000. Each element matches single-row create.
- Success `201 { "rows": […] }` with `rows[i]` corresponding to `items[i]`, full rows. Contiguous `row_id` values are not promised.
- One transaction: all succeed or none. Structural errors may list multiple `details`. Semantic failures pick the lowest index. Duplicate unique values inside the batch → `409 ENTITY_ROW_CONFLICT` before SQL when both indices are known; conflict with an existing row → `409` naming the attribute and never the other row's `row_id` or values.
- Empty `items` or length above 1000 → `422 REQUEST_INVALID` (not `ENTITY_ROW_LIMIT_EXCEEDED`).

### 6.2 update And delete By Locator

- `update`: omitted attribute keys keep prior values; explicit JSON `null` clears to SQL NULL. The Business Key attribute cannot appear in `values`. Unique conflict → `409 ENTITY_ROW_CONFLICT`.
- `delete`: `204` with empty body.

### 6.3 upsert

- `key`, when present, must name an attribute with `upsert_key: true` on schema. When omitted, `key` is the head Business Key. Omitted `key` when the head has no Business Key → `422 REQUEST_INVALID`. `values[key]` is required and non-null. The key column is not changeable on update: `values` must not repeat it except as the match value already required by `values[key]`. Concurrent same-key upserts settle to one insert and the rest updates; same-key concurrency does not produce `409`. Upsert matches only rows visible to the caller; a key held by an invisible row, and other-column unique conflicts, → `409 ENTITY_ROW_CONFLICT`.
- Implementation uses row lock plus `INSERT … ON CONFLICT DO NOTHING` then `SELECT`, not `ON CONFLICT DO UPDATE`.

### 6.4 Conditional Writes

- `update-where` / `delete-where`: empty filters, `[]`, or a tree with no leaf → `422 ENTITY_ROW_INVALID`. `set` must not name the Business Key attribute (`422 ENTITY_ROW_INVALID`).
- Filters match rows of the caller's shape on presented values. Match with `SELECT … LIMIT 1001 FOR UPDATE`. Hitting 1001 → `409 ENTITY_ROW_LIMIT_EXCEEDED`. Otherwise mutate by the locked id list. Share `ROW_WRITE_LIMIT = 1000` with `create-many`. Batch update/delete/upsert of arbitrary id lists is out of scope.

## 7. Query

Default order is `row_id ASC`. Mode is decided by whether the body contains the top-level key `after_row_id` (including JSON `null`). `after_row_id` together with `offset`, `sort`, or a `total_mode` other than `none` → `422 REQUEST_INVALID`. `include_total` is ignored. Top-level `cursor` → `422 REQUEST_INVALID`.

| Mode | Request | Response |
| --- | --- | --- |
| Offset (no `after_row_id` key) | `filters?`, `fields?`, `sort?`, `limit?`, `offset?`, `total_mode?` | **Offset Page** `{ "items", "total", "has_more", "limit", "offset" }`. `total_mode` is `none` (default; `total` is null and one extra row decides `has_more`), `estimated` (adds `estimated_total` from the planner), or `exact` (`total` is a count). `include_total` is ignored |
| Keyset (key `after_row_id` present) | `filters?`, `fields?`, `limit?`, `after_row_id` (`null` = first page; integer = exclusive lower bound) | **Entity Data Keyset Page** `{ "items", "limit", "next_after_row_id" }`. Implementation fetches `limit + 1` to probe |

Clients that depend on a numeric total must send `"total_mode": "exact"`, including clients migrating from `include_total: true`. For previews and sequential reads, use `items` and `has_more`. A null `total` means the exact count was not requested. Do not use the number of preview rows as a total. In `estimated` mode, `total` remains null and the service omits `estimated_total` if the planner cannot provide an estimate.

An offset query accepts one sort, for example `"sort": {"field": "price", "direction": "desc"}`. The object requires exactly `field` and `direction`. Direction is `asc` or `desc`. Malformed sorts return `422 REQUEST_INVALID`. The field may be `row_id` or a visible attribute with a scalar type, including a reference. A JSON attribute, a hidden or unknown field, or `__withheld` returns `422 ENTITY_ROW_INVALID`. The sort field may be omitted from `fields`.

The database orders the filtered result by the presented value before offset and limit. Null values, including withheld cells, sort last in both directions. Equal values use `row_id ASC` as the tiebreaker. A sort on `row_id` alone uses the requested direction.

Both modes share `entity_page_limit_max` with Entity MCP `query_rows` and access preview: owner/group `entity`, seed 200, configurable 50–10000. Omitted `limit` stays 50. Explicit `limit` must be an integer from 1 through the effective maximum; 50 is the administrator's configuration minimum, not a request minimum. Booleans and non-integers are invalid. Excess is rejected, not clamped: `422 REQUEST_INVALID` with `detail` `limit must be <= {effective_max}`.

Pagination validation reads the effective maximum once per query. A parameter change applies to subsequent requests without restart or another Entity bootstrap and does not cancel in-flight requests. Schema advertises the value at read time (§5). Management lists (including access grants, default 50 / maximum 200), Entity MCP `run_sql` (`entity_query_max_rows`), write limits, and internal Data Channel read limits are independent of this parameter.

Page data uses one query, without artificial batching to work around a database page cap. Keyset reads `limit + 1` once, drops the probe row, and sets `next_after_row_id` from the last returned row when another page exists. A projection that omits `row_id` still receives this continuation and keeps `row_id` out of the items. Both `none` and `estimated` read one extra row. `total_mode: exact` runs a separate count. One page-data query does not mean one SQL statement for the entire request.

`offset` is an integer >= 0 and has no maximum. Empty `filters` is allowed. Larger pages increase database work, memory use, and response size; the configurable range is not a capacity guarantee. Wide filters with exact `total`, or `contains`, may hit `504 PLATFORM_TIMEOUT` on large tables. A large `offset` or a sort across many rows may also hit that timeout. Entity Data Keyset Page is not the platform **Cursor Page** and not a serving opaque cursor (`docs/conventions-pagination.md`).

## 8. Filters

Top-level `filters` with leaf triples `field` / `op` / `value` (optional for unary operators `is_null` and `is_not_null`), groups `all` / `any` (non-empty arrays), and unary group negation `not` (one valid filter object). `field` is `row_id` or an attribute in the caller's shape; a hidden attribute answers exactly as an unknown one. Leaves compare presented values: masked cells by their masked value, withheld cells as NULL. This contract is self-contained: it does not wrap Action `query.filters` and does not reuse Catalog Sample.

Operators: `eq`, `ne`, `ieq`, `gt`, `gte`, `lt`, `lte`, `between`, `in`, `not_in`, `contains`, `not_contains`, `starts_with`, `ends_with`, `is_null`, `is_not_null`, `json_contains`, `has_key`, `has_any_keys`, `has_all_keys`. Caps: 20 leaves (`between` counts as 1 leaf), depth 8, total set-valued items (`in`, `not_in`, `has_any_keys`, `has_all_keys`) 1000 (same as schema `filter_*` limits).

Type whitelist (`operators` is the sole source of truth):

| Types | Operators |
| --- | --- |
| string, text | eq, ne, ieq, gt, gte, lt, lte, between, in, not_in, contains, not_contains, starts_with, ends_with, is_null, is_not_null |
| integer, number, decimal, date, timestamp, time, row_id | eq, ne, gt, gte, lt, lte, between, in, not_in, is_null, is_not_null |
| reference | operators of the snapshotted target Business Key type (`string` or `integer`) |
| boolean | eq, ne, is_null, is_not_null |
| dictionary, user | eq, ne, in, not_in, is_null, is_not_null |
| json | eq, ne, json_contains, has_key, has_any_keys, has_all_keys, is_null, is_not_null |

Null-safe negation and operator rules: `ne` is SQL `IS DISTINCT FROM`. `not` compiles to `NOT COALESCE(child, false)`. `not_in` is `col IS NULL OR col NOT IN (...)`. `not_contains` is `col IS NULL OR col NOT ILIKE ... ESCAPE '\'`. `between` expects a 2-element array `[low, high]` and compiles to `col >= low AND col <= high`. `ieq` is `LOWER(col) = LOWER(value)`. `contains` / `starts_with` / `ends_with` use `ILIKE` after escaping `\`, `%`, and `_` with explicit `ESCAPE '\'`. `json_contains` is `@>`, `has_key` is `?`, `has_any_keys` is `?|`, and `has_all_keys` is `?&`. Empty `in` / `not_in` / `has_any_keys` / `has_all_keys`, empty pattern strings, non-2-element `between`, or values on `is_null` / `is_not_null` → `422`. Non-leakproof operators (`ieq`, `contains`, `not_contains`, `starts_with`, `ends_with`, JSONB operators, and comparisons on `decimal`/`json`) execute against the `security_barrier` view directly when a row-dependent access policy applies.

## 9. Value Encoding

| Attribute Type | Inbound | Outbound |
| --- | --- | --- |
| string | string ≤ `max_length` | string |
| text | string | string |
| integer | JSON integer (reject bool, fractional, out of BIGINT) | number |
| reference | the snapshotted target Business Key type: `string` rules or `integer` rules | same as that type |
| row_id | filter and single-row bodies; integer ≥ 1 | number |
| business_key | single-row bodies and the default upsert key; encoded as the head Business Key attribute. A string value must not be blank or whitespace-only | not a column; the attribute value is returned under that attribute's name |
| decimal | number or decimal string; trailing fractional zeros are ignored; integer digits above `precision - scale`, or a non-zero fractional digit above `scale`, → 422 | decimal string |
| number | JSON number (reject bool, NaN, Inf) | number; NaN/Inf on read → null |
| boolean | only `true` / `false` | boolean |
| date | `YYYY-MM-DD` | same |
| timestamp | RFC 3339 with offset | UTC `Z` |
| time | `HH:MM[:SS[.ffffff]]` without offset | `HH:MM:SS[.ffffff]` |
| json | any non-null JSON | same JSON |
| dictionary | writable code string | string |
| user | id of an existing User (string, at most 64 characters) | string |

JSON `null` is SQL NULL. A masked cell keeps its attribute's outbound wire type; a withheld cell is `null`. `\u0000` is refused. Database `23502` / `23514` / `22xxx` map to `ENTITY_ROW_INVALID`.

## 10. Evaluation Order And Problem Codes

All routes check authentication and Permission before parsing the body. Discovery validates its filters and returns caller-scoped counts or list items without resolving a path `table_name`.

Per-Entity order: route (unknown verb / method) → authentication → permission → `table_name` resolution and access visibility → access configuration state → deprecated → publishing write refusal → serving head table → request structure → semantics (including shape membership) → in-batch uniqueness (`create-many`) → row existence (visible rows only) → write attribution → conflict. Missing permission must not reveal whether `table_name` is registered, and missing access must not reveal it either. Schema stops after request structure.

| Situation | HTTP | Code |
| --- | --- | --- |
| No valid Session and a missing or invalid Bearer (including a delegated token for another resource) | 401 | `AUTH_UNAUTHENTICATED` / `AUTH_PAT_INVALID` |
| Missing Permission | 403 | `AUTH_FORBIDDEN` |
| `table_name` not registered, or no effective grant for the action | 404 | `ENTITY_NOT_FOUND` |
| Views do not match the serving head, policy revision or compiler format, or the caller's combination view is being generated | 503 + `Retry-After` | `ENTITY_ACCESS_PENDING` |
| The caller's profile combination exceeds the cap | 409 | `ENTITY_ACCESS_COMBINATION_LIMIT` |
| No single `write` grant attributes the write | 403 | `ENTITY_ACCESS_WRITE_DENIED` |
| Unknown route or verb | 404 | `HTTP_NOT_FOUND` |
| Non-POST | 405 | `HTTP_METHOD_NOT_ALLOWED` |
| Deprecated / publishing write / no head table / missing reference snapshot | 422 | `ENTITY_DEPRECATED` / `ENTITY_PUBLISHING` / `ENTITY_NOT_SERVING` |
| Body structure / bounds / mutually exclusive keys / unknown top-level keys / blank `business_key` locator / `narrow` shape or an identity the caller does not hold | 422 | `REQUEST_INVALID` |
| Attribute / filter / code / blank Business Key value / empty conditional filters | 422 | `ENTITY_ROW_INVALID` |
| Unknown or invisible `row_id` or `business_key` | 404 | `ENTITY_ROW_NOT_FOUND` |
| Unique conflict (including in-batch) | 409 | `ENTITY_ROW_CONFLICT` |
| Conditional write matched more than 1000 rows | 409 | `ENTITY_ROW_LIMIT_EXCEEDED` |
| Entity pool checkout timeout / memory-mode row verb | 503 + `Retry-After` | `PLATFORM_CAPACITY_EXCEEDED` |
| `statement_timeout` | 504 | `PLATFORM_TIMEOUT` |

During execution, missing relation `42P01` → `ENTITY_NOT_SERVING`. `23505` → `ENTITY_ROW_CONFLICT`. Do not add `ENTITY_ROW_HEAD_CHANGED`. Do not reuse `ENTITY_NOT_PUBLISHED`. These verbs do not pass platform admission.

## 11. Non-Goals

1. Replacing or narrowing **Data Channel** responsibility.
2. ISC serving wire compatibility (opaque cursor, by-keys, MQ, 400 error style, x-api-key).
3. Metadata MCP tools, or a Metadata MCP entity pool, for this surface. Entity MCP row tools call this service; Entity SQL is `docs/api-contracts-entity-mcp.md`.
4. Console authoring calling this schema.
5. A directory of unpublished definitions or kebab `table_name` aliases.
6. Soft delete, aggregates, partial success, multi-column client sort, composite uniqueness.
7. Row-level Management Audit Events, ETag, Idempotency-Key.
8. Job-backed bulk load, full export, or batches larger than 1000.

## 12. References

- `docs/business-entity.md`
- `docs/api-contracts-entity.md`
- `docs/business-entity-access.md`
- `docs/api-contracts-entity-access.md`
- `docs/api-contracts-entity-mcp.md`
- `docs/business-login-auth.md`
- `docs/business-user-tokens.md`
- `docs/conventions-errors.md`
- `docs/conventions-pagination.md`
- `docs/conventions-time.md`
- `docs/env.md`
- `docs/glossary.md`
