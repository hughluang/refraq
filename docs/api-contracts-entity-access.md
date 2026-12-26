# refraq API Contracts: Entity Access

## 1. Purpose

This document defines the HTTP contract for managing **Entity Access Control** on a **Business Entity** — presentation ladders, **Access Profile**s, **Access Grant**s, **Access Restriction**s, profile copy, and preview as a subject — and the behavior that access control adds to the **Entity Data API** and to Business Entity definition reads: shapes compiled from policy, hidden-column errors, visibility answers, conflicts, the `__withheld` marker, narrowing, and new Problem Codes.

User Groups and Subject Attributes are managed through `docs/api-contracts-users.md`. Business rules live in `docs/business-entity-access.md`.

Related boundaries:

- Access rules: `docs/business-entity-access.md`
- Definition API: `docs/api-contracts-entity.md`
- Entity Data API: `docs/api-contracts-entity-data.md`
- User Groups and Subject Attributes: `docs/api-contracts-users.md`
- Problem Details: `docs/conventions-errors.md`
- **Instant** wire form: `docs/conventions-time.md`
- Terminology: `docs/glossary.md`

## 2. Cross-Cutting Rules

### 2.1 Transport And Permission

Transport, authentication, Problem Details, and `X-Request-ID` follow `docs/api-contracts-entity.md` §2.1. Every endpoint in §4 requires access-policy management on that Entity (`docs/business-entity.md` §6.1): site-wide `entity:access_manage`, or `entity:access_manage_assigned` together with membership capability `access_policy`. A caller who holds neither switch receives `403 AUTH_FORBIDDEN` before the Entity id is resolved. Unknown or invisible Entity id is `404 ENTITY_NOT_FOUND`. A visible Entity without that management capability is `403 AUTH_FORBIDDEN`. Profile copy also requires access-policy management on the source Entity.

### 2.2 Addressing

Management paths address the Entity by opaque `id` under `/entities/{id}/access`. This is a definition subresource, not part of the Entity Data API under `/data/v1` (`docs/api-contracts-entity-data.md` §3.2).

### 2.3 Identifiers

| Resource | Example | Rule |
| --- | --- | --- |
| Attribute | `att_01HZX` | `attribute_id`, stable across versions while the attribute keeps its name |
| Access Profile | `eap_01HZX` | Opaque server-issued id |
| Access Grant | `eag_01HZX` | Opaque server-issued id |
| Access Restriction | `ear_01HZX` | Opaque server-issued id |

### 2.4 Revision

Every successful write in §4 increments the Entity's `policy_revision` in the same transaction and, for a serving Entity, records or joins the view regeneration **Job** (`docs/business-jobs.md`). Responses carry the new `policy_revision`. Data requests requiring regeneration answer `503 ENTITY_ACCESS_PENDING` until the required view is ready.

### 2.5 Audit

Every successful write in §4 writes one **Management Audit Event** naming the Entity, the resource, and the action. Reads and preview without rows write none.

## 3. Resource Shapes

### 3.1 Subject

```json
{ "type": "role", "id": "role_01HZX", "display_name": "Sales rep", "missing": false }
```

`type` is `user`, `role`, or `group`. Writers send `type` and `id` only. `display_name` and `missing` are read-only; `missing` is true when the subject no longer exists. `type: "user"` names a User id, `type: "role"` a Role id, and `type: "group"` a User Group id. An unknown id on write is `422 ENTITY_ACCESS_INVALID`.

The summary, list, detail and write responses use the same Subject shape for a grant's `subject` and each restriction's `applies_to.subjects` entry. The server resolves current names on each read. A missing subject keeps its original id and has `display_name: null`. For an existing User, the response also includes the read-only `account` field only when the caller has effective `users:read`. The Console displays the name and a distinct authorized account as `Name (account)`. Mode `all` returns an empty subject list.

### 3.2 Presentation Ladder

```json
{
  "attribute_id": "att_01HZX",
  "attribute_name": "id_card_no",
  "attribute_display_name": "ID card number",
  "type": "string",
  "value_type": "string",
  "business_key": false,
  "codes": [],
  "accepted_masks": ["partial", "email", "hash", "redact", "null"],
  "operators": ["eq", "ne", "in", "is_null", "contains"],
  "compatible_subject_attributes": [
    { "key": "regions", "name": "Regions", "value_type": "string", "multi_value": true }
  ],
  "levels": [
    { "key": "clear", "mode": "clear" },
    { "key": "last4", "mode": { "type": "partial", "keep_first": 0, "keep_last": 4 } },
    { "key": "none", "mode": { "type": "null" } }
  ]
}
```

`levels` is ordered most revealing first. The first level is always `{ "key": "clear", "mode": "clear" }`. Level `key` is `[a-z][a-z0-9_]*`, at most 63 characters, unique within the ladder. `mode` is `"clear"` or a mask object `{ "type", …params }` with types and parameters from `docs/business-entity-access.md` §4. A mask the attribute's type does not accept, unknown parameters, or out-of-range parameters are `422 ENTITY_ACCESS_INVALID`. Every head attribute has a ladder; an attribute without authored masks reads as `[clear]`. `attribute_name`, `attribute_display_name`, `value_type`, `business_key`, `codes`, `accepted_masks`, `operators`, and `compatible_subject_attributes` are read-only authoring projections derived from the head attribute and platform Subject Attributes.

### 3.3 Access Profile

```json
{
  "id": "eap_01HZX",
  "entity_id": "ent_01HZX",
  "key": "finance",
  "name": "Finance",
  "description": null,
  "columns": [
    { "attribute_id": "att_01HZA", "attribute_name": "name", "attribute_display_name": "Name", "level": "clear" },
    { "attribute_id": "att_01HZB", "attribute_name": "id_card_no", "attribute_display_name": "ID card number", "level": "last4" }
  ],
  "broken": false,
  "broken_reasons": [],
  "created_at": "2026-10-07T00:00:00Z",
  "updated_at": "2026-10-07T00:00:00Z"
}
```

`key` follows the level key rule and is unique within the Entity. `columns` lists head attributes; `attribute_name` and `attribute_display_name` are read-only. An `attribute_id` that is not in the head, a duplicate `attribute_id`, or a `level` not in that attribute's ladder is `422 ENTITY_ACCESS_INVALID`. `row_id` is implicit and is not listed. `broken` and `broken_reasons` are derived (`docs/business-entity-access.md` §9.9).

### 3.4 Row Rule

A row rule is the JSON tree in `docs/business-entity-access.md` §8, or `null` for every row. Leaves name attributes by `attribute_id`.

```json
{ "and": [
  { "in": { "attr": "att_01HZC", "subject_attr": "regions" } },
  { "gte": { "attr": "att_01HZD", "value": 50000 } }
] }
```

A rule that fails type checking, names an unknown attribute or Subject Attribute, or exceeds 20 leaves or depth 8 is `422 ENTITY_ACCESS_INVALID`; `detail` names the leaf path and rule.

### 3.5 Access Grant

```json
{
  "id": "eag_01HZX",
  "entity_id": "ent_01HZX",
  "subject": { "type": "role", "id": "role_01HZX", "display_name": "Sales rep", "missing": false },
  "profile_id": "eap_01HZX",
  "row_rule": { "in": { "attr": "att_01HZC", "subject_attr": "regions" } },
  "actions": ["read", "write"],
  "status": "active",
  "valid_until": null,
  "broken": false,
  "broken_reasons": [],
  "warnings": [],
  "created_at": "2026-10-07T00:00:00Z",
  "updated_at": "2026-10-07T00:00:00Z"
}
```

`actions` is a non-empty subset of `read`, `write`, `export`, `mcp_query`; duplicates are one value; `write` without `read` is `422 ENTITY_ACCESS_INVALID`. `status` is `active` or `disabled`. `valid_until` is an **Instant** or `null`. `warnings` is read-only and lists rule leaves that name an attribute outside the grant's profile. `broken`, `broken_reasons`, and `warnings` are not accepted on write.

### 3.6 Access Restriction

```json
{
  "id": "ear_01HZX",
  "entity_id": "ent_01HZX",
  "applies_to": { "mode": "all", "subjects": [] },
  "row_rule": { "ne": { "attr": "att_01HZC", "value": "TEST" } },
  "deny_columns": ["att_01HZE"],
  "ceilings": [{ "attribute_id": "att_01HZB", "level": "last4" }],
  "actions": ["read", "write", "export", "mcp_query"],
  "broken": false,
  "broken_reasons": [],
  "created_at": "2026-10-07T00:00:00Z",
  "updated_at": "2026-10-07T00:00:00Z"
}
```

`applies_to.mode` is `all` (`subjects` empty), `only`, or `except` (`subjects` non-empty, each a §3.1 subject). At least one of `row_rule`, `deny_columns`, or `ceilings` is non-empty. A ceiling level must exist in that attribute's ladder.

### 3.7 Access Summary

```json
{
  "entity_id": "ent_01HZX",
  "head_version_id": "0123456789abcdef",
  "policy_revision": 42,
  "views": {
    "state": "ready",
    "revision": 42,
    "single_profile_views": 3,
    "combinations": 2,
    "combination_limit": 64,
    "subjects_over_limit": 0,
    "latest_job_id": "job_01HZX"
  },
  "ladders": [],
  "profiles": [],
  "grants": [],
  "restrictions": []
}
```

`views.state` is `ready` when all required bindings cover the serving head, policy revision and current compiler format. It is `pending` while regeneration is outstanding or required shapes are missing, and `failed` when coverage is incomplete and the latest Job failed. `head_version_id` is `null` and the lists may still be edited when the Entity has no serving head; ladders and profiles then reference the attributes of the latest published version. When `head_version_id` is null, `ready` means there is no serving table to compile. It does not mean profile views exist.

## 4. Management Endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/entities/{id}/access` | Access Summary |
| `GET` | `/entities/{id}/access/subjects` | Search available User, User Group, or Role targets |
| `GET` | `/entities/{id}/access/ladders` | List ladders, head attribute order |
| `PUT` | `/entities/{id}/access/ladders/{attribute_id}` | Replace one ladder |
| `GET` | `/entities/{id}/access/profiles` | List profiles (`key ASC`, `id ASC`) |
| `POST` | `/entities/{id}/access/profiles` | Create a profile |
| `PATCH` | `/entities/{id}/access/profiles` | Apply profile matrix cell changes atomically |
| `POST` | `/entities/{id}/access/profiles/copy` | Copy a profile from another Entity |
| `GET` | `/entities/{id}/access/profiles/{profile_id}` | Get one profile |
| `PATCH` | `/entities/{id}/access/profiles/{profile_id}` | Update `name`, `description`, `columns` |
| `DELETE` | `/entities/{id}/access/profiles/{profile_id}` | Delete an unreferenced profile |
| `GET` | `/entities/{id}/access/grants` | List grants (`created_at DESC`, `id DESC`; **Offset Page**) |
| `POST` | `/entities/{id}/access/grants` | Create a grant |
| `GET` / `PATCH` / `DELETE` | `/entities/{id}/access/grants/{grant_id}` | Read, update, delete a grant |
| `GET` | `/entities/{id}/access/restrictions` | List restrictions (`created_at DESC`, `id DESC`) |
| `POST` | `/entities/{id}/access/restrictions` | Create a restriction |
| `GET` / `PATCH` / `DELETE` | `/entities/{id}/access/restrictions/{restriction_id}` | Read, update, delete a restriction |
| `POST` | `/entities/{id}/access/preview` | Preview the shape (and optionally rows) a subject would get |

`GET /entities/{id}/access/subjects` requires `type=user`, `type=group`, or `type=role`. Optional `q` filters before pagination. The Offset Page uses `limit` 1 to 200 (default 20) and nonnegative `offset` (default 0). Items contain `type`, the internal `id`, and `display_name`. Users are active, non-system accounts across the site. User search matches display names. With effective `users:read`, it also matches accounts and email addresses and returns `account`. Groups and Roles use their existing directory searches. Submit only `type` and `id` in a grant or restriction.

Grant create, update and delete audit details include `subject` (`type`, `id`) and `includes_actor`. The flag identifies a target matching the actor directly, through the actor's Role, or through current group membership, independently of the grant's actions or status. The audit event's `actor_token_id` links delegated operations to the token exchange and Client.

Wrapped single-resource responses use the resource name as key (`{ "ladder": … }`, `{ "profile": … }`, `{ "grant": … }`, `{ "restriction": … }`) plus `policy_revision` on writes. Unknown sub-resource ids, or an id that belongs to another Entity, are `404` with the matching `*_NOT_FOUND` code. Unknown body fields are `422 REQUEST_INVALID`.

### 4.1 Ladders

`PUT /entities/{id}/access/ladders/{attribute_id}` body is `{ "levels": [ … ] }`. Removing a level that a profile column or a restriction ceiling names is `409 ENTITY_ACCESS_IN_USE`; `detail` names the referrers. Success `200` `{ "ladder": …, "policy_revision": N }`.

### 4.2 Profiles

`POST` body: `{ "key", "name", "description"?, "columns" }`. `key` already used on this Entity is `409 ENTITY_ACCESS_KEY_DUP`. `key` cannot change. Success `201`.

`PATCH …/profiles` applies a non-empty list of cell changes to the latest stored profiles under the Entity lock. Other cells and profile properties keep their stored values.

```json
{
  "changes": [
    { "profile_id": "eap_sales", "attribute_id": "att_email", "level": "masked" },
    { "profile_id": "eap_support", "attribute_id": "att_email", "level": null }
  ]
}
```

Each cell requires a level key or explicit `null` to remove the column. A repeated profile and attribute pair, unknown head attribute or invalid level returns `422 ENTITY_ACCESS_INVALID`. A missing profile or one from another Entity returns `404 ENTITY_ACCESS_PROFILE_NOT_FOUND`. Any error rejects the entire batch.

Success returns `200` with `{ "policy_revision": N }`. A changed batch is one policy write under sections 2.4 and 2.5. Its `entity_access_matrix` audit event identifies the Entity and lists changed `profile_ids`. A batch matching stored values performs no write and returns the current revision without an audit event or regeneration request.

`POST …/profiles/copy` body: `{ "source_entity_id", "source_profile_id", "key", "name" }`. Columns are matched by attribute name, compatible **Attribute Type**, and level key (`docs/business-entity-access.md` §5). Success `201` `{ "profile": …, "dropped_columns": [{ "attribute_name", "reason" }], "policy_revision": N }`. Unknown source Entity or profile is `404`.

`DELETE` of a profile that a grant references is `409 ENTITY_ACCESS_IN_USE`. Success `204`.

### 4.3 Grants And Restrictions

`POST` bodies carry every writable field of §3.5 or §3.6; `status` defaults to `active`, `valid_until` to `null`, restriction `actions` to all four. `PATCH` accepts any subset of writable fields except `subject` on a grant, which is immutable. Success `201` / `200` with the resource and `policy_revision`; `DELETE` is `204`.

The grants list keeps the management-list bounds: omitted `limit` is 50, accepted integers are 1–200, and excess is `422 REQUEST_INVALID`. `entity_page_limit_max` does not change these bounds.

### 4.4 Preview

`POST /entities/{id}/access/preview` body:

```json
{ "subject": { "type": "user", "id": "user_01HZX" }, "narrow": null, "include_rows": false, "resolve_references": false, "filters": null, "limit": 50, "offset": 0 }
```

`subject.type` must be `user`. `narrow` follows the Entity Data API narrowing shape (§5.6) and must name an identity of that User. Response:

```json
{
  "policy_revision": 42,
  "identities": [
    { "type": "user", "id": null, "display_name": "Ada Lovelace" },
    { "type": "role", "id": "role_01HZX", "display_name": "Sales rep" }
  ],
  "effective_grants": ["eag_01HZX"],
  "schema": { "attributes": [], "withheld_field": "__withheld" },
  "rows": null
}
```

`identities` lists the previewed User's narrowing identities (the direct `user` entry with `id: null`, each Role the User currently holds, and each `group` the User belongs to). `schema` follows §5.2 for the subject, except a reference `target` is still named when that subject has no effective `read` grant on the target Entity. Entity Data API schema and Entity MCP `describe_entity` return `target: null` in that case. `include_rows: true` additionally requires `entity:data_read` and returns `rows` as an **Offset Page** of that subject's rows, each row adding `__sources`: per column, the grant ids that contributed the presented level. When the shape withholds, those rows include `__withheld`. A preview with rows appends an Entity Access Log record naming the caller and the subject. Filters and limits follow the Entity Data API query rules.

Optional boolean `resolve_references` defaults to `false` and has no effect without rows. When enabled, each row can include `__references`, keyed by reference attribute name. The scalar Business Key and `__sources` stay unchanged. Only nonempty, clear cells certified by the contributing grants qualify. A masked or withheld cell has no entry, even when its presented value equals a clear key elsewhere on the page.

| Entry | Meaning |
| --- | --- |
| `{"status":"resolved","label":"Research"}` | Both read scopes can see this target record and the same title |
| `{"status":"resolved"}` | The record is readable but no shared display title is available. Display the source key |
| `{"status":"inaccessible"}` | No target record can be shown under both scopes |
| `{"status":"unavailable"}` | Resolution is temporarily unavailable. The source page remains usable |

Resolution covers one hop. The server batches the page's distinct keys by target and reads the previewed User's target Profile View with the same `narrow`, including for self references. The operator's own target Profile View also limits display (section 13 of `docs/business-entity-access.md`). No target row locator is returned. Target reads are logged as `resolve` on the Console surface with the operator, preview subject, request id and the scope of that read.

Preview shares `entity_page_limit_max` with HTTP Entity Data offset/keyset queries and Entity MCP `query_rows` (`docs/business-system-parameters.md` §5): seed 200, configurable 50–10000. Omitted `limit` stays 50; an explicit integer from 1 through the effective maximum is accepted, including 1–49. The effective maximum is read once at pagination validation for each preview; changes apply to subsequent requests without a restart or another Entity bootstrap, and do not cancel in-flight requests. Excess is rejected, not clamped: `422 REQUEST_INVALID` with `detail` `limit must be <= {effective_max}`. This validation also applies when `include_rows` is false or no effective rows are available. Preview offset bounds and access semantics are unchanged. Larger pages increase database work, memory use, and response size; the configurable range is not a capacity guarantee.

## 5. Entity Data API Behavior Under Access Control

### 5.1 Visibility

After authentication and the master-switch Permission check, a `table_name` whose Entity gives the caller no effective grant for the verb's action answers `404 ENTITY_NOT_FOUND`, identical to an unregistered `table_name`, including `detail`. A row the caller cannot see answers `404 ENTITY_ROW_NOT_FOUND`, identical to a missing row, whether addressed by `row_id` or by `business_key`.

### 5.2 Schema

`attributes` lists only shape columns, in head attribute order. Each attribute adds:

```json
{
  "attribute_id": "att_01HZB",
  "presentation": {
    "row_varying": true,
    "levels": [
      { "key": "clear", "mode": "clear" },
      { "key": "last4", "mode": { "type": "partial", "keep_first": 0, "keep_last": 4 } }
    ],
    "may_be_withheld": true
  },
  "writable": false
}
```

`presentation.levels` are the levels that may appear in this column for the caller, most revealing first; one level when `row_varying` is false. `may_be_withheld` is true when some rows may withhold the column. `writable` is true when some effective `write` grant can attribute a write of this column (`docs/business-entity-access.md` §10.1). `upsert_key` is true only when it would otherwise be true and `writable` is true.

The top level adds `"withheld_field": "__withheld"` when the shape carries the withheld marker, otherwise `null`, and `"access": { "policy_revision": N, "narrowed": false }`.

For a `reference` attribute, `target` is `null` when the caller has no effective `read` grant on the target Entity. `entity:write` and `entity:access_manage` do not make a target visible. A self-reference is visible. `operators` still follow the snapshotted key type. Access preview does not apply this null; see §4.4.

### 5.3 Rows, Fields, And Filters

- Rows carry only shape columns. When the shape's `withheld_field` is `"__withheld"`, every row on get, query, and write responses carries `"__withheld": [names]`, an empty array when no cell on that row is withheld. A shape that does not withhold omits the key. `__withheld` cannot appear in `fields`, `filters`, `values`, or `set`.
- Masked cells carry the masked value under the attribute's wire type; withheld cells carry `null`.
- `fields`, filter `field`, sort `field`, `values`, and `set` naming a column outside the shape answer exactly as for an unknown attribute name: the same Problem Code and the same `detail` form.
- Filters evaluate on presented values (`docs/business-entity-access.md` §9.7).

### 5.4 Writes

- Writes are attributed to one grant (`docs/business-entity-access.md` §10.1). When the target rows are visible but no single `write` grant attributes the request, the answer is `403 ENTITY_ACCESS_WRITE_DENIED`; `detail` does not list other subjects' grants. Nothing is written.
- `values` or `set` naming a shape column that is not clear in the attributing grant is the same refusal.
- Write responses and get return the row through the caller's read shape.
- A unique conflict is `409 ENTITY_ROW_CONFLICT`. `detail` may name the attribute the caller supplied and never names the other row's `row_id` or values. Upsert matches only visible rows; a key held by an invisible row is that conflict.
- Narrowing is not accepted on write verbs (`422 REQUEST_INVALID`).

### 5.5 Configuration States

| Situation | HTTP | Code |
| --- | --- | --- |
| The required view is missing, incompatible or awaiting regeneration | 503 + `Retry-After` | `ENTITY_ACCESS_PENDING` |
| The caller's combination exceeds `max_profile_combinations` | 409 | `ENTITY_ACCESS_COMBINATION_LIMIT` |

Both are reported only to callers that have an effective grant on the Entity; other callers receive `404 ENTITY_NOT_FOUND`.

### 5.6 Narrowing

`schema`, `get`, and `query` accept an optional top-level `narrow`:

```json
{ "narrow": { "type": "role", "id": "role_01HZX" } }
```

`type` is `user` (no `id`; the caller's direct grants), `role` (any Role id the caller currently holds), or `group` (a User Group id the caller belongs to). Narrowing keeps only grants from that identity. Access Restrictions still evaluate the caller's complete identity set. An identity the caller does not hold is `422 REQUEST_INVALID`. An identity that contributes no grant on the Entity answers `404 ENTITY_NOT_FOUND`. `narrow: null` is the same as omitting it.

### 5.7 Evaluation Order

Route → authentication → master-switch Permission → `table_name` resolution and visibility (both `404 ENTITY_NOT_FOUND`) → configuration state (§5.5) → deprecated → publishing write refusal → serving head → request structure, including `narrow` → semantics, including shape membership → in-batch uniqueness → row existence among visible rows → write attribution → conflict. `docs/api-contracts-entity-data.md` §10 carries the same order.

## 6. Definition Reads Under Access Control

`GET /entities`, `GET /entities/{id}`, `GET /entities/{id}/versions`, and `GET /entities/{id}/versions/{version_id}` apply `docs/business-entity-access.md` §12:

- A caller without site-wide definition management or site-wide access-policy management lists only Entities that are definition-visible under that section; `total` counts only those. Other Entity ids answer `404 ENTITY_NOT_FOUND`. Version `attributes` list only the attributes that caller may see; `attribute_count` counts them.
- Version `table_name` is `null` unless the caller has definition management on that Entity.
- `inbound_references` lists only referring Entities visible to the caller.
- `POST /entities/{id}/classify` stays under `entity:read` and classifies only against attributes visible to the caller.

The first successful publish of an Entity that has no published version creates one Access Grant for the User who initiated the Job that completed that first publish: subject type `user`, null row rule, profile `all_clear` (every head attribute at `clear`), actions `read`, `export`, and `write`. The grant is returned by the grant APIs and can be revoked. No grant is created for `super_admin` or for every `entity:write` holder. The creating User does not receive it merely by creating the Entity.

## 7. Problem Codes

| Problem Code | HTTP status | When |
| --- | --- | --- |
| `REQUEST_INVALID` | 422 | Preview pagination or body structure is invalid; a limit above the effective maximum has `detail` `limit must be <= {effective_max}`. A `narrow` identity the subject does not hold is the same code (§5.6), on preview and on the data plane |
| `ENTITY_ACCESS_INVALID` | 422 | Ladder, profile, grant, restriction, rule, subject, or preview body breaks a rule; `detail` names it. This is not the code for an unheld `narrow` identity |
| `ENTITY_ACCESS_PROFILE_NOT_FOUND` | 404 | Unknown profile id on this Entity, or unknown copy source |
| `ENTITY_ACCESS_GRANT_NOT_FOUND` | 404 | Unknown grant id on this Entity |
| `ENTITY_ACCESS_RESTRICTION_NOT_FOUND` | 404 | Unknown restriction id on this Entity |
| `ENTITY_ACCESS_KEY_DUP` | 409 | Profile `key` already used on this Entity |
| `ENTITY_ACCESS_IN_USE` | 409 | Delete a profile a grant references, or remove a ladder level a profile or ceiling names |
| `ENTITY_ACCESS_PENDING` | 503 + `Retry-After` | Data request requires a missing, incompatible or outdated view |
| `ENTITY_ACCESS_COMBINATION_LIMIT` | 409 | Data request whose combination exceeds the cap |
| `ENTITY_ACCESS_WRITE_DENIED` | 403 | No single `write` grant attributes the write |

## 8. Non-Goals

1. Entity MCP tool arguments, the SQL gate, and `run_sql` encodings. Those are `docs/api-contracts-entity-mcp.md`. The data-plane rules in §5 are what those tools read through.
2. Bulk import or export of policy documents.
3. Optimistic-concurrency tokens on policy writes; concurrent writes serialize per Entity and each bumps `policy_revision`.
4. Previewing a Role or User Group as a subject.

## 9. References

- `docs/business-entity-access.md`
- `docs/api-contracts-entity.md`
- `docs/api-contracts-entity-data.md`
- `docs/api-contracts-entity-mcp.md`
- `docs/api-contracts-users.md`
- `docs/business-jobs.md`
- `docs/conventions-errors.md`
- `docs/conventions-time.md`
- `docs/glossary.md`
