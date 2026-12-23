# refraq API Contracts: Entity

## 1. Purpose

This document defines the HTTP contract for the **Business Entity** definition surface: request and response shapes, list envelopes, Problem Codes, publish, deprecate, and the enqueue of table-create and table-drop **Job**s. Paths address by opaque Entity `id`.

Head-table schema discovery and row read/write belong to the **Entity Data API** (`docs/api-contracts-entity-data.md`), addressed by `table_name`. Mapping, transform, lineage, and channel write admission belong to a **Data Channel**.

Related boundaries:

- Business rules: `docs/business-entity.md`
- Entity Data API (head schema and rows): `docs/api-contracts-entity-data.md`
- Problem Details and Problem Codes: `docs/conventions-errors.md`
- **Offset Page** lists: `docs/conventions-pagination.md`
- **Instant** wire form: `docs/conventions-time.md`
- Platform Job observe (get / logs / cancel): `docs/api-contracts-jobs.md`
- Job kinds `entity_reconcile` and `entity_table_drop`: `docs/business-jobs.md`
- Permissions: `docs/business-login-auth.md` §8
- Entity database connection and pool: `docs/env.md`
- Terminology: `docs/glossary.md`

## 2. Cross-Cutting Rules

### 2.1 Transport

Success responses use `application/json`. Every HTTP failure uses RFC 9457 Problem Details (`application/problem+json`). `type` is derived as `urn:refraq:problem:{CODE}`. First-party clients branch on `code` and never on `type` or `detail`.

Authentication is a Session cookie, a **User PAT**, or a **Delegated Access Token** for `api` (`docs/api-contracts-oauth.md`). The `data_api` resource does not cover definitions. Unauthenticated requests return `401`. Authenticated callers lacking the required **Permission** return `403`.

Every response echoes `X-Request-ID`. Success bodies do not include `request_id`.

Instants on the wire are UTC with a `Z` suffix.

### 2.2 Offset Page

Every Entity collection list uses the **Offset Page** envelope `{ "items", "total", "limit", "offset" }`, except `GET /entities/{id}/change-log`, which uses a **Change Log Sequence Page** (§4.9). Newest-first lists order by `created_at DESC`, `id DESC`. Version lists order by `version DESC`, `id DESC`. Name-ordered lists include an `id` tiebreaker.

Each list endpoint declares its default and max `limit`. HTTP rejects out-of-range `limit` or `offset` with `422 REQUEST_INVALID`. An `offset` past the end of the filtered set is `200` with empty `items` and the same `total`.

### 2.3 Identifiers

| Resource | Example | Rule |
| --- | --- | --- |
| Business Entity | `ent_01HZX` | Opaque server-issued id |
| Entity Version | `0123456789abcdef` | 16 lowercase hexadecimal digits, no prefix |
| Job | `job_01HZX` | Platform Job id (`docs/api-contracts-jobs.md`) |

`table_name` is the immutable business identity. On the definition surface `/entities` (public `/api/entities`) it is not an HTTP path substitute for `id`. Access management lives under the definition subresource `/entities/{id}/access` (`docs/api-contracts-entity-access.md`). The **Entity Data API** uses `/data/v1/entities/{table_name}/{verb}` (public `/api/data/v1/entities/{table_name}/{verb}`) and never falls back to `id` (`docs/api-contracts-entity-data.md`).

## 3. Resource Shapes

### 3.1 Attribute

```json
{
  "name": "sku",
  "display_name": "SKU",
  "type": "string",
  "required": true,
  "unique": true,
  "indexed": false,
  "access_patterns": [],
  "business_key": true,
  "description": "SKU code",
  "config": { "max_length": 32 }
}
```

```json
{
  "name": "status",
  "display_name": "Status",
  "type": "dictionary",
  "required": true,
  "unique": false,
  "indexed": false,
  "business_key": false,
  "description": null,
  "config": { "dictionary_id": "dct_01HZX" },
  "dictionary": {
    "id": "dct_01HZX",
    "name": "order_status",
    "display_name": "Order status",
    "deprecated": false
  },
  "behind": false
}
```

```json
{
  "name": "supplier",
  "display_name": "Supplier",
  "type": "reference",
  "required": false,
  "unique": false,
  "indexed": false,
  "business_key": false,
  "description": "Supplying party",
  "config": { "target_entity_id": "ent_01HZX" },
  "target": {
    "entity_id": "ent_01HZX",
    "name": "Supplier",
    "table_name": "supplier",
    "business_key": "code",
    "title_attribute": "supplier_name"
  }
}
```

`type` is required and is one **Attribute Type**: `string`, `text`, `integer`, `decimal`, `number`, `boolean`, `date`, `timestamp`, `time`, `json`, `dictionary`, `reference`, or `user`. Any other type, including `many2one`, `one2many`, and `array`, is `ENTITY_ATTRIBUTE_INVALID`. `inverse_attribute` is not a field. `kind` is not a field.

`access_patterns` accepts an array of `exact`, `range`, `prefix` and `contains`. Only `string` and `text` accept `prefix` or `contains`. Declaring `exact` or `range` sets `indexed` to true. With no patterns, `indexed: true` normalizes to `["exact"]`. Definition reads return this normalized declaration, including an empty array when no pattern is declared. Preserve it when editing other fields. Clients that need effective lookup capabilities including Business Key defaults should use the Entity Data API schema (`docs/api-contracts-entity-data.md` §5).

A version read adds read-only `attribute_id` on every attribute: the id of the same-named attribute in the latest published version, a new id assigned at publish, or `null` for an attribute name that no published version has carried yet. `attribute_id` is rejected on write as an extra field.

`config` is a required object. `string` requires `max_length`, an integer from 1 through 65535, and no other key. `text`, `integer`, `number`, `boolean`, `date`, `timestamp`, `time`, `json`, and `user` require `{}`. `user` stores a User id in a `VARCHAR(64)` column and may not carry `business_key`. `json` is a JSON document, including a JSON array, with no schema, path, or format key. The published column is `JSONB`. `decimal` requires `precision` (1–1000) and `scale` (0–`precision`) and no other key. `dictionary` requires `dictionary_id`, the id of an existing **Dictionary**, and no other key (§3.5). `entries` is rejected. A version read that includes attributes adds `dictionary` and `behind` on a `dictionary` attribute only. `dictionary` is `{ "id", "name", "display_name", "deprecated" }` when the id names a Dictionary, otherwise `null`. `behind` is a boolean (§3.5). Other attribute types omit both. Neither is stored on the attribute or accepted on write. `reference` requires `target_entity_id` and no other key. On write, `target_entity_id` is `self` or the id of an existing Business Entity that is not deprecated. `self` means the entity of this request. Create allocates that id and replaces `self` before the entity is stored. Save and classify replace `self` with the entity id in the path. The stored value is always that entity's id. A read never returns `self`. The target may be unpublished, and it may be this entity. A version read that includes attributes adds `target` on a `reference` attribute only: `{ "entity_id", "name", "table_name", "business_key" }` when the id names an entity, otherwise `null`. `business_key` is the name of the target current version's Business Key attribute, or `null` when that version has none. A version read also adds read-only `reference_snapshot` on a `reference` attribute: `{ "attribute", "type", "max_length" }` copied from that version's reference snapshot, or `null` when the version has none for the attribute. `max_length` is present only when `type` is `string`. `attribute` is the target Business Key name frozen at publish. `reference_snapshot` is not stored on the attribute and is rejected on write as an extra field. Other attribute types omit `target` and `reference_snapshot`. `target` is not stored and is rejected on write as an extra field. The example above is a read. Writers omit `target` and may send `"target_entity_id": "self"`. The published column stores the target **Business Key** value. Its type is `VARCHAR(max_length)` when that key is `string` and `BIGINT` when it is `integer`, taken from the reference snapshot frozen at publish (`docs/business-entity.md` §2.6). The contract does not create a foreign key. A stored value may not resolve. Save does not require the target to declare a Business Key. Publish does.

A config key that belongs to another type, an unknown config key, or a top-level `kind`, `normalized_type`, `precision`, `scale`, `target_table_name`, `enumeration`, or `entries` is `ENTITY_ATTRIBUTE_INVALID`.

`required`, `unique`, `indexed`, and `business_key` default to `false` when omitted. `unique` is a single-column UNIQUE constraint. A UNIQUE constraint supplies the ordinary btree for `exact` and `range`. A string Business Key still gets its prefix index. On a reference, `unique` means at most one row points at a given target business-key value. A `number` attribute may be unique or indexed; it is a poor business key because the value is approximate and may be NaN.

`business_key: true` marks the version's **Business Key**. At most one attribute in the version may set it. That attribute's `type` must be `string` or `integer`, and the body must set `unique: true` and `required: true`. The service does not imply those flags. A second business key, a business key of another type, or a business key that is not unique or not required is `ENTITY_ATTRIBUTE_INVALID`. A save or publish that removes the Business Key, moves it to another attribute, or changes its type or `string` `max_length` is `409 ENTITY_REFERENCED` while a current version (including this entity's own) has an **Entity Reference** aimed at this entity, or another entity's serving head freezes a reference to this entity. This entity's own serving head does not count. A version that is no longer serving does not count. Problem `detail` names each binding as `table_name.attribute`.

`name` uses the same character set as `table_name` (lowercase ASCII letters, digits, and underscores; starts with a letter) and is at most 63 characters so it can be a physical column name. A name outside those constraints, the reserved name `row_id`, or a duplicate within the version is `ENTITY_ATTRIBUTE_INVALID` (Problem `detail` names the concrete rule). Names are unique within one **Entity Version**. The Entity Table always carries a platform `row_id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY` that is not an attribute. An **Inbound Reference** is not an attribute and is not accepted inside `attributes`.

`display_name` is an optional single-language short display name (`string | null`, default `null`). Leading and trailing whitespace is trimmed; blank strings normalize to `null`. A non-empty `display_name` is at most 256 characters (`ENTITY_ATTRIBUTE_INVALID` otherwise).

### 3.2 Entity Version

```json
{
  "id": "0123456789abcdef",
  "entity_id": "ent_01HZX",
  "version": 1,
  "publish_status": "unpublished",
  "attributes": [
    {
      "name": "sku",
      "type": "string",
      "required": true,
      "unique": true,
      "indexed": false,
      "access_patterns": [],
      "business_key": true,
      "description": "SKU code",
      "config": { "max_length": 32 }
    }
  ],
  "table_name": null,
  "alignment": {
    "table_present": false,
    "latest_job_id": null,
    "latest_job_status": null,
    "change_log_policy_pending": false,
    "retry_action": null,
    "is_serving_head": false,
    "can_drop_table": false
  },
  "change_log_enabled": false,
  "change_log_retention_days": null,
  "created_at": "2026-09-10T04:00:00Z",
  "updated_at": "2026-09-10T04:00:00Z"
}
```

`version` is a positive integer. The first version is `1`. Each newly opened version is the previous current version plus one.

`publish_status` is one of `unpublished`, `publishing` and `published`. Create and open-version start `unpublished`. Publish records the active Job and enters `publishing`. A confirmed rollback restores `unpublished`. A committed or uncertain activation awaiting metadata completion remains `publishing` for recovery (§5.5).

`change_log_enabled` is a boolean. It defaults to `false`. `change_log_retention_days` is `null` for never-expire, otherwise a whole number of days of at least 1. Both are the version's draft. The stored `change_log_policy` string is not a response field. Alignment exposes whether that step is still pending.

`table_name` on a version is the physical table of that version, derived and never stored: `null` when `table_present` is false; otherwise the composed physical name. That name is the Entity stem, `__v`, the version number with no zero-padding, `__`, and the version id (16 lowercase hexadecimal digits, no prefix). Example: `material__v1__0123456789abcdef`. The application keeps the name within 63 characters by shortening the stem from the right when the suffix would not fit, and the suffix stays whole. When the stem is shortened, publish writes `COMMENT ON TABLE` set to the full stem. When the stem fits, publish writes no comment. An `encv_` prefix is not a version id and is not a physical table name. The Entity `table_name` is a view of the latest published version that still has a table. Publish creates the physical table, replaces that view, then stores `published`. The view may already select the new table before `published` is stored. A superseded version is not a product write target.

`alignment` is derived from the stored attribute-set snapshot and the latest create Job:

| Field | Meaning |
| --- | --- |
| `table_present` | The snapshot is non-empty (the table exists) |
| `latest_job_id` | Latest `entity_reconcile` Job for this version, or `null` |
| `latest_job_status` | That Job's `status`, or `null` |
| `change_log_policy_pending` | The version is `published` and its change-log policy step is still `pending` |
| `retry_action` | `retry_change_log_policy` when that step can be retried with publish; `publish` when the current draft's latest Job `failed`; otherwise `null` |
| `is_serving_head` | This version is the latest published version that still has a table, and the Entity is not deprecated |
| `can_drop_table` | A physical table exists and it is not the live head of a non-deprecated Entity |

`publish_status` is the product lifecycle. `table_present` is a derived fact used for drop. A version list item may omit `attributes` and send `attribute_count` instead. Version detail always includes `attributes`. List items and detail both include `change_log_enabled` and `change_log_retention_days`.

### 3.3 Business Entity

```json
{
  "id": "ent_01HZX",
  "table_name": "material",
  "name": "Material",
  "description": "A stock-keeping material at SKU grain.",
  "title_attribute": null,
  "deprecated_at": null,
  "ever_published": false,
  "current_version": {
    "id": "0123456789abcdef",
    "version": 1,
    "publish_status": "unpublished",
    "table_name": null,
    "alignment": {
      "table_present": false,
      "latest_job_id": null,
      "latest_job_status": null,
      "change_log_policy_pending": false,
      "retry_action": null,
      "is_serving_head": false,
      "can_drop_table": false
    }
  },
  "created_at": "2026-09-10T04:00:00Z",
  "updated_at": "2026-09-10T04:00:00Z",
  "domain_id": null,
  "domain": null,
  "tags": [],
  "tag_revision": 1,
  "channel_links": {
    "writer_count": 0,
    "reader_count": 0,
    "writes": [],
    "reads": []
  },
  "management_capabilities": {
    "definition": true,
    "access_policy": false,
    "view_memberships": true,
    "manage_memberships": false
  }
}
```

`deprecated_at` is an **Instant** after Deprecate, otherwise `null`. `ever_published` is `true` when any version is or has been `published`, or when `deprecated_at` is set.

`tags` is `{ "id", "name" }[]`, ordered by comparison form, then id. `tag_revision` starts at 1 and increases by 1 only when the set changes. List items, detail, and the create response include both. Comparison form is not a response field.

`channel_links` is present on list items, detail, and every response that returns an Entity. It is `{ "writer_count", "reader_count", "writes", "reads" }`. `writes` and `reads` list Data Channels whose effective graph writes or reads this Entity. The effective graph is the published version when one exists, otherwise the draft. Each item is `{ "channel_id", "name", "inaccessible" }`. A channel id appears at most once in each list, in first-seen order. `writer_count` is the length of `writes`. `reader_count` is the length of `reads`. When the caller holds `channel:read` and the Channel still exists, `name` is the Channel name and `inaccessible` is false. Otherwise `name` is null and `inaccessible` is true. The field is not accepted on create or patch.

List items use this shape. Entity detail (`GET /entities/{id}`) adds `inbound_references`, `change_log_recording`, and, only while the current version is `unpublished`, `effective_change_log`. `change_log_recording` is the effective recording switch. It is present when the current version is published and when it is unpublished. `effective_change_log` is `{ "enabled", "retention_days" }`. `retention_days` is `null` for never-expire, otherwise a whole number of days of at least 1. The field is omitted when the current version is not `unpublished`. The nested `current_version` does not include `change_log_enabled` or `change_log_retention_days`; those fields are on the version resource (§3.2). Callers load versions and attributes from the nested endpoints. List items omit `inbound_references`, `change_log_recording`, and `effective_change_log`.

`inbound_references` is a read-only array, ordered by `table_name` then `attribute_name`. Each item is `{ "entity_id", "table_name", "attribute_name" }` for a Business Entity whose **current** version has an **Entity Reference** with `target_entity_id` equal to this entity's id. This entity's own current version counts. An unpublished current version counts. A historical version does not. The field is not accepted on create or patch; a present `inbound_references` is `422 REQUEST_INVALID`.

### 3.4 Classification Result

```json
{
  "class": "non_breaking",
  "changes": [
    {
      "field": "attributes.sku.unique",
      "old_value": false,
      "new_value": true,
      "class": "non_breaking"
    }
  ]
}
```

`class` is the roll-up of `changes`: `breaking` if any change is breaking, else `non_breaking` if any change is non-breaking, else `unchanged`. An empty `changes` array is `unchanged`.

The classifier is a pure function of two resolved attribute sets. Dictionary codes are resolved first: a published snapshot supplies the baseline when one exists, and the named **Dictionary** supplies the active codes. It is a read tool. It does not gate save or publish. **Inbound Reference**s are not an input.

Compared as today: adding an attribute is `non_breaking` when the added attribute is not required and `breaking` when it is; removing an attribute is `breaking`; changing `required` from false to true is `breaking` and from true to false is `non_breaking`; `unique` and `indexed` changes are `non_breaking`; a `display_name` or `description` change is `unchanged`. An **Attribute Type** change is `breaking`, including `string` to `text`, `integer` to `number`, and `integer` to `decimal`. There is no `unknown` promotion. A change of `business_key` on an attribute is `breaking`, including moving the mark to another attribute and clearing it. Changing the type or `string` `max_length` of the attribute that carries `business_key` is `breaking` by the type and `max_length` rules as well.

Widening `config.max_length` on `string` is `non_breaking`. Narrowing it is `breaking`. Those classes are not an `ALTER` of a published column. A change of `precision` or `scale` is `breaking`. For a dictionary, the baseline is the last published snapshot's codes when one exists for that attribute, otherwise the active codes of the Dictionary named by the saved attribute. The proposal is the active codes of the Dictionary named by the proposed attribute. Additions only are `non_breaking`. A code that leaves the active set is `breaking`. An equal set is `unchanged`, including a label-only change and a switch to another Dictionary with the same codes. With `dictionary:read`, the dictionary change's `new_value` carries `added` and `removed` code arrays. Those classes are not an `ALTER` of a published CHECK. A change of `target_entity_id` is `breaking`. A change of `business_key` is `breaking`.

### 3.5 Dictionary

```json
{
  "id": "dct_01HZX",
  "name": "order_status",
  "display_name": "Order status",
  "description": null,
  "revision": 1,
  "deprecated_at": null,
  "entry_count": 1,
  "entries": [
    { "code": "open", "label": "Open", "active": true }
  ],
  "usages": [],
  "created_at": "2026-09-29T00:00:00Z",
  "updated_at": "2026-09-29T00:00:00Z"
}
```

`name` is required on create, immutable, unique, and uses the `table_name` character set at a length of at most 63. `display_name` is required and at most 256 characters. `description` is optional. `revision` starts at 1 and increases only when the set of active codes changes. `deprecated_at` is an **Instant** after deprecate, otherwise `null`.

`entries` is required on create and is a non-empty array. Each entry has a required `code`, an optional `label`, and `active` (default `true`). A code is a non-empty string of at most 64 characters and is case-sensitive. A label is at most 200 characters. Codes are unique on the list. A code cannot be renamed. Omitting a code that has appeared in any publish snapshot is `DICTIONARY_INVALID`. Omitting a code that has never been snapshotted removes it. `active: false` deactivates a code and does not remove it. Replacing labels, `display_name`, `description`, or order leaves `revision` unchanged.

List items omit `entries` and `usages`. A single-resource read includes both. A usage is `{ "entity_id", "entity_name", "table_name", "attribute_name", "attribute_display_name", "version_id", "version", "publish_status", "behind" }`, ordered by `table_name`, then `version`, then `attribute_name`. `behind` is true when that version's snapshot for the attribute names this Dictionary and the snapshot `revision` is less than the current `revision`.

A dictionary attribute read adds `dictionary` and `behind` as in §3.1. `behind` uses the snapshot on the version being read when that snapshot names the attribute's Dictionary. When the version has no snapshot, it uses the latest published version's snapshot for the same attribute and Dictionary.

Publish acceptance freezes the active codes and whether the Dictionary is already deprecated. Execution copies those frozen codes into the version snapshot and into the CHECK. The snapshot `revision` is the Dictionary's revision at execution. A Dictionary with no active code, or an unknown `dictionary_id`, makes acceptance `ENTITY_ATTRIBUTE_INVALID` and does not enqueue. A different active code set at execution, or a Dictionary deprecated after acceptance, fails the Job with `ENTITY_ATTRIBUTE_INVALID`. Choosing a deprecated Dictionary for a new dictionary attribute, or changing an attribute's `dictionary_id` to a deprecated Dictionary, is `DICTIONARY_DEPRECATED`. Saving an attribute that already names that Dictionary is allowed. An unknown `dictionary_id` on an attribute is `ENTITY_ATTRIBUTE_INVALID`.

## 4. Business Entity Endpoints

| Method | Path | Permission | Purpose |
| --- | --- | --- | --- |
| `GET` | `/entities` | `entity:read` | List Business Entities (**Offset Page**) |
| `POST` | `/entities` | `can_create` (`docs/business-entity.md` §6.1) | Create a Business Entity and unpublished version `1` |
| `GET` | `/entities/{id}` | `entity:read` | Get one Business Entity |
| `PATCH` | `/entities/{id}` | definition management on that Entity | Patch identity and, optionally, current unpublished attributes |
| `POST` | `/entities/tags/add` | definition management on every named Entity | Add Tags to the named Entities |
| `POST` | `/entities/tags/remove` | definition management on every named Entity | Remove Tags from the named Entities |
| `DELETE` | `/entities/{id}` | definition management on that Entity | Delete a never-published Business Entity |
| `POST` | `/entities/{id}/classify` | `entity:read` | Classify a proposed shape against the current version |
| `POST` | `/entities/{id}/deprecate` | definition management on that Entity | Deprecate the Entity |
| `GET` | `/entities/{id}/memberships` | `can_view_memberships` on that Entity | List **Entity Membership**s |
| `POST` | `/entities/{id}/memberships` | `entity:membership_manage` | Create one membership (`201`) |
| `PATCH` | `/entities/{id}/memberships/{membership_id}` | `entity:membership_manage` | Change capabilities |
| `DELETE` | `/entities/{id}/memberships/{membership_id}` | `entity:membership_manage` | Delete (`204`) |
| `GET` | `/dictionary-options` | Entity definition management or `users:write` for the corresponding purpose | Identity-only Offset Page |
| `GET` | `/dictionaries` | `dictionary:read` | List Dictionaries (**Offset Page**) |
| `POST` | `/dictionaries` | `dictionary:write` | Create a Dictionary |
| `GET` | `/dictionaries/{id}` | `dictionary:read` | Get one Dictionary, including entries and usages |
| `PATCH` | `/dictionaries/{id}` | `dictionary:write` | Update display fields, deprecate, or replace entries |
| `DELETE` | `/dictionaries/{id}` | `dictionary:write` | Delete a Dictionary that is not referenced |

Use `purpose=entity` with `entity_id` for an editable Entity, or omit the id when authorized to create. Use `purpose=subject` for Subject Attribute administration. Search with `q` lists available options only. Resolve an existing id with `dictionary_id`, including a deprecated binding. Options expose only `id`, `name`, `display_name` and `deprecated_at`. New bindings must be available.

Detail exposes `in_use` independently of filtered `usages`. Deletion checks every reference including snapshots and Subject Attributes. Hidden references are never named. Without `dictionary:read`, POST and PATCH return only `{"dictionary":{"id":"..."}}` and Entity classification omits dictionary codes.

Creating a Business Entity has no cross-database side effect. Version `1` is `unpublished` and readable immediately. Its **Entity Table** does not exist until publish succeeds.

Every read endpoint in §4 and §5 applies definition visibility (`docs/api-contracts-entity-access.md` §6): a caller without site-wide definition or site-wide policy management sees only Entities and attributes allowed by `docs/business-entity-access.md` §12, invisible Entity ids are `404 ENTITY_NOT_FOUND`, version `table_name` is `null` unless the caller has definition management on that Entity, and `inbound_references` lists only visible referring Entities. **Dictionary** reads are not filtered. Role-permission checks run before Entity id resolution. Visibility is decided before business status and internal record detail. A visible Entity on which the caller lacks the required management capability is `403 AUTH_FORBIDDEN`. List, detail, and summary responses include `management_capabilities` for the current request on that Entity: `{ "definition", "access_policy", "view_memberships", "manage_memberships" }`. Lifecycle state still decides whether an operation is legal.

### 4.1 `GET /entities`

**Offset Page** (`created_at DESC`, `id DESC`). Query params: `q` (literal substring of `table_name` or `name`), `status` (repeatable), `tag_id` (repeatable), `domain_id` (optional domain id), `include_subdomains` (boolean, default `true`), `uncategorized` (boolean, optional), `limit` (default **50**, max **200**), `offset` (default **0**).

`GET /entities/facets` (`entity:read`) returns `{ total, by_status, by_publish_status, by_domain, uncategorized_count, untagged_count, top_tags }` computed with SQL aggregation.

`status` is `not_serving`, `serving`, or `deprecated`. Omit it to apply no entity-status predicate, so deprecated entities stay in the page. Repeat it to keep entities whose derived entity status is any listed value. Derived status is **deprecated** when `deprecated_at` is set; otherwise **serving** when any version is `published`; otherwise **not_serving**. All three values match the omitted predicate. Duplicate values are one value. Any other value is `422 REQUEST_INVALID`. When `q` is also present, an entity must match both.

Repeat `tag_id` to keep entities that carry any listed Tag. The condition combines with `q` and `status`: an entity must match every condition that is present. Omit `tag_id` to apply no Tag predicate. An id that is not a live Tag matches no entity and does not fail the list; other ids in the same query still match. The predicate is applied with `q` and `status` before paging. `total` counts that filtered set. Definition visibility still limits the set to Entities the caller can see, and `total` then counts that visible set.

Response: `{ "items": […], "total": N, "limit": L, "offset": O }`. Items use the Business Entity shape.

### 4.1a Entity summary

`GET /entities/summaries` and `GET /entities/{id}/summary` share one shape: `{ "id", "name", "table_name", "status", "change_log_enabled", "management_capabilities" }`. Either endpoint admits `entity:read`, `entity:write`, `entity:data_read`, `entity:access_manage`, `entity:access_manage_assigned`, or `entity:membership_manage`. `limit` follows the entity list page (default 50, max 200). A value outside `1..200` is `422 REQUEST_INVALID`. Optional `q` is a name or `table_name` substring. Optional `purpose` is `browse`, `membership`, `management`, or `access_policy`.

| `purpose` | Range |
| --- | --- |
| omitted | Compatibility range: the previous summary set, plus Entities the caller manages through membership |
| `browse` | Entities ordinarily visible to the caller |
| `membership` | Every Entity, for a holder of `entity:membership_manage` |
| `management` | Entities on which the request has definition management, access-policy management, or both |
| `access_policy` | Entities on which the caller has effective access-policy management |

`purpose=membership` requires `entity:membership_manage`. `purpose=access_policy` accepts site-wide or assigned policy-management switches and filters to the actual managed range. A management purpose returns identity, name, logical table name, status, and `management_capabilities`. It does not return the complete definition, versions, attributes, or data. Filters run before paging. The single-entity summary uses the same purpose and permission decision, so a membership tab or a profile-copy source can open directly.

`GET /entities/{id}/summary` reads that entity by primary key. A caller who holds `entity:write` or `entity:access_manage` receives it for the default, `browse`, and `management` ranges. A holder of `entity:membership_manage` with `purpose=membership` receives it. Any other admitted caller receives it only when that one entity is in the requested purpose range, and otherwise `404 ENTITY_NOT_FOUND`. The check does not scan other entities.

`GET /entities/summaries` is an offset page ordered by name. A caller who holds `entity:write` or `entity:access_manage` pages every entity in one query when `purpose` is omitted or `browse`. A caller who holds `entity:read` and neither of those keys pages the entities they can see as definitions, including assigned-management Entities. A caller who holds only `entity:data_read` receives serving entities they can read. That path resolves data-read membership once for the serving set and does not load read-shape names.

### 4.2 `POST /entities`

```json
{
  "table_name": "material",
  "name": "Material",
  "description": "A stock-keeping material.",
  "attributes": [
    {
      "name": "sku",
      "type": "string",
      "required": true,
      "unique": true,
      "indexed": false,
      "description": "SKU code",
      "config": { "max_length": 32 }
    }
  ]
}
```

Required: `table_name`, `name`, `description`, `attributes`. Optional: `title_attribute` (`string | null`, default `null`, must name an attribute of type `string` or `text` in `attributes`), `domain_id` (`string | null`, default `null`), `tags`, an object `{ "tag_ids": [], "names": [] }`. Both arrays default to empty. Optional `change_log_enabled` defaults to `false`. Optional `change_log_retention_days` defaults to `null` (never-expire). A retention that is not `null` or a whole number of days of at least 1 is `422 REQUEST_INVALID`. Any other field is `422 REQUEST_INVALID`. `change_log_enabled` and `change_log_retention_days` are accepted fields. They write the new version's draft only. They do not write the effective record, and they are not fields of the entity response.

An omitted `tags`, or both arrays empty, leaves the new Entity with no Tags and `tag_revision` 1. `tag_ids` names existing Tags. `names` creates Tags in the same request. A rejected name or a set of more than ten leaves neither the Entity nor a new Tag. A name that folds onto an existing Tag attaches it and does not return `TAG_NAME_CONFLICT`. Two overlapping creates of one new name yield one Tag. The losing caller attaches that Tag. Neither response is `500`.

`table_name` is `[a-z][a-z0-9_]*`, at most **63** characters, and must not match a physical table name (one or more characters, `__v`, digits, `__`, and 16 lowercase hexadecimal digits). That pattern is reserved for a version's physical table. A `table_name` outside those constraints is `ENTITY_TABLE_NAME_INVALID`. A `table_name` already registered is `ENTITY_TABLE_NAME_DUP`. `table_name` cannot change after create.

`attributes` may be empty. An attribute named `row_id` is `ENTITY_ATTRIBUTE_INVALID`.

Success `201`: `{ "entity": { … } }`.

### 4.3 `GET /entities/{id}`

Success `200`: `{ "entity": { … } }`. Missing id is `404 ENTITY_NOT_FOUND`.

### 4.4 `PATCH /entities/{id}`

Accepted fields: `name`, `description`, `title_attribute`, `attributes`, `change_log_enabled`, `change_log_retention_days`. Omitted fields stay unchanged. `title_attribute`, when present, must be `null` or name an attribute of type `string` or `text` in the resulting version shape (`422 ENTITY_ATTRIBUTE_INVALID` otherwise). An omitted `change_log_retention_days` keeps the stored number. A present `null` sets never-expire. A retention that is not `null` or a whole number of days of at least 1 is `422 REQUEST_INVALID`. `table_name`, `code`, `domain_id`, and `tags` are rejected if present (`422 REQUEST_INVALID`). A rejected `tags` field leaves the Tag set and `tag_revision` unchanged.

`attributes`, when present, is the full replacement set for the current unpublished version. Storage stays on that version; this is not an Entity-level shape field. Version-scoped clients may still `PATCH` §5.4. That version PATCH does not accept the change-log fields.

Saving `change_log_enabled` or `change_log_retention_days` writes the unpublished draft and does not write the effective record.

Refused when the Entity is deprecated (`ENTITY_DEPRECATED`), when any version is `publishing` (`ENTITY_PUBLISHING`), or when the current version is not `unpublished` (`ENTITY_NOT_UNPUBLISHED`).

An applied change writes one definition-save **Management Audit Event**. Identity-only changes record class `unchanged`. A shape change records the classifier class. A patch that changes only `change_log_enabled` or `change_log_retention_days` still writes one event with class `unchanged` and does not list those fields. A patch that changes nothing, including one that only repeats the stored change-log values, is a no-op and writes no event.

Success `200`: `{ "entity": { … } }`.

### 4.4a `PUT /entities/{id}/tags`

Purpose: replace the Entity's Tags. This is not a definition save.

- Permission: definition management on that Entity. A caller without the matching Role switch receives `403 AUTH_FORBIDDEN` before the id is resolved. A visible Entity without that management capability is also `403 AUTH_FORBIDDEN`. `tag:write` is not required, including when `names` creates a Tag.

```json
{ "base_revision": 1, "tag_ids": [], "names": [] }
```

`tag_ids` and `names` default to empty. Both empty clears the set. The cap counts the resulting set: an id already held, or a repeated id, counts once. More than ten is `422 TAG_LIMIT_EXCEEDED` and writes nothing. The extension `subjects` is `[{ "kind": "entity", "id": "<entity id>" }]`.

`base_revision` must equal the stored revision. A stale revision is `409 TAG_ASSIGNMENT_CONFLICT` and leaves the newer set. The same set at the current revision is `200` and does not increment the revision.

Success `200`: `{ "tags": [{ "id", "name" }], "tag_revision": N }`. Tags are ordered by comparison form, then id.

Error order: unknown or invisible Entity `404 ENTITY_NOT_FOUND`; deprecated `422 ENTITY_DEPRECATED`; stale revision `409 TAG_ASSIGNMENT_CONFLICT`; an unknown `tag_ids` entry `404 TAG_NOT_FOUND`; an invalid name `422 TAG_NAME_INVALID`; more than ten `422 TAG_LIMIT_EXCEEDED`. A folded name attaches the existing Tag and does not change its stored display name.

The call does not change the Entity or version `updated_at`. A committed set change writes one audit event, resource type `entity`, action `tags.replace`, detail `{ "tag_ids": [ ... ] }` in response order. Each inline create also writes a Tag create event. An unchanged set writes neither.

### 4.4c `PUT /entities/{id}/title-attribute`

Purpose: set or clear the Entity's `title_attribute` without opening a new version or regenerating access views.

- Permission: definition management on that Entity. Unknown or invisible Entity → `404 ENTITY_NOT_FOUND`. Deprecated Entity → `422 ENTITY_DEPRECATED`.
- Body: `{ "title_attribute": string | null }`. Validated against the serving head's attributes when ever published, or the current version's attributes when never published; must name an attribute of type `string` or `text` (`422 ENTITY_ATTRIBUTE_INVALID` otherwise).
- Success `200`: `{ "entity": { … } }`. Writes one Management Audit Event (`entity.title_attribute_set`) when changed.

### 4.4d `PUT /entities/{id}/domain` and `POST /entities/domain`

Purpose: assign or clear `domain_id` (`null` moves to **Uncategorized**). Permission: definition management on every target Entity. A bulk request that includes an Entity the caller cannot manage is refused as a whole and writes nothing.

- `PUT /entities/{id}/domain`: body `{ "domain_id": string | null }`. Unknown or invisible Entity → `404 ENTITY_NOT_FOUND`; deprecated Entity → `422 ENTITY_DEPRECATED`; unknown `domain_id` → `404 DOMAIN_NOT_FOUND`. Returns `200 { "entity": { … } }`.
- `POST /entities/domain`: bulk assignment body `{ "entity_ids": string[], "domain_id": string | null }`.
- Changing `domain_id` does not change `updated_at` or `draft_revision`, does not enqueue `entity_embed`, and writes audit action `entity.domain_assign`.

### 4.4b `POST /entities/tags/add` and `POST /entities/tags/remove`

Purpose: add Tags to many Entities, or remove Tags from them. Add only inserts. Remove only deletes. Neither replaces the set, takes `base_revision`, nor creates a Tag.

- Permission: `entity:write`. A caller without it receives `403 AUTH_FORBIDDEN` before any id is resolved. `tag:write` is not required.

```json
{ "entity_ids": ["ent_01HZX"], "tag_ids": ["tag_01HZX"] }
```

`entity_ids` and `tag_ids` are required arrays. Duplicates collapse, keeping the first occurrence. After that collapse, zero ids, more than 200 subject ids, zero Tag ids, or more than 10 Tag ids is `422 REQUEST_INVALID` and writes nothing. Any other field is `422 REQUEST_INVALID`.

The request is one transaction. Each subject's assignment is locked, and the add or remove applies to the set found under that lock.

Error order after the shape check: any unknown or invisible Entity is `404 ENTITY_NOT_FOUND` and `subjects` is `[{ "kind": "entity", "id" }]` for each such id, in request order after collapse; else any deprecated Entity is `422 ENTITY_DEPRECATED` and `subjects` lists those ids the same way; else, on add, an unknown Tag id is `404 TAG_NOT_FOUND`; else `422 TAG_LIMIT_EXCEEDED` and `subjects` lists every Entity whose resulting set would exceed ten. One response, one code. A failure writes nothing of that request and writes no audit event. A Tag the subject already holds counts once toward the cap.

Remove ignores a Tag id the Entity does not carry, including an id that is not a live Tag.

Success `200`:

```json
{ "subjects": [ { "id": "ent_01HZX", "tags": [{ "id": "tag_01HZX", "name": "Ledger" }], "tag_revision": 2 } ] }
```

Every requested Entity is present once, in request order after collapse, including an Entity whose set did not change. Tags are ordered by comparison form, then id. `tag_revision` increases by 1 only when that Entity's set changes.

The call does not change the Entity or version `updated_at`. A subject whose set changed writes one audit event, resource type `entity`, action `tags.add` or `tags.remove`, detail `{ "tag_ids": [ ... ] }` in response order. A subject whose set did not change writes no event.

### 4.5 `DELETE /entities/{id}`

Deleting a definition removes definition rows only. It never drops an Entity Table.

Delete is refused while any version is `publishing` (`422 ENTITY_PUBLISHING`), including when an older version is already `published`. It is refused when the Entity has ever been published and no version is `publishing` (`409 ENTITY_ALREADY_PUBLISHED`). It is also refused when a current version, including this entity's own, has an **Entity Reference** whose target is this entity (`409 ENTITY_REFERENCED`). A historical version does not count. A never-published Entity has no table.

Success `204` with an empty body. That successful delete also removes the Entity's Tag assignments and **Entity Membership**s. A refused delete does not.

### 4.6 `POST /entities/{id}/classify`

Classifies a proposed shape against the current version without writing.

```json
{
  "attributes": []
}
```

Omitted shape fields are taken from the current version, so a partial body classifies only the supplied delta. `attributes`, when present, is the full proposed set.

Success `200`: the Classification Result shape. This call does not persist, does not enqueue a Job, and does not write an audit event. Missing entity is `404 ENTITY_NOT_FOUND`.

### 4.7 `POST /entities/{id}/deprecate`

Marks the Entity deprecated. Body is empty.

Refused when the Entity has never been published (`422 ENTITY_NEVER_PUBLISHED`), is already deprecated (`422 ENTITY_ALREADY_DEPRECATED`), any version is `publishing` (`422 ENTITY_PUBLISHING`), or a current version, including this entity's own, has an **Entity Reference** whose target is this entity (`409 ENTITY_REFERENCED`). A historical version does not count. Publishing a new version of a referenced entity is not refused by that reference unless the publish changes the **Business Key** (§3.1).

Success `200`: `{ "entity": { … } }` with `deprecated_at` set.

### 4.8 Dictionary Endpoints

`GET /dictionaries` is an **Offset Page** (`created_at DESC`, `id DESC`). Query params: `q` (literal substring of `name` or `display_name`), `status` (repeatable), `limit` (default **50**, max **200**), `offset` (default **0**).

`status` is `available` or `deprecated`. Omit it to apply no dictionary-status predicate, so deprecated dictionaries stay in the page. Repeat it to keep dictionaries whose status is any listed value. Status is **deprecated** when `deprecated_at` is set; otherwise **available**. Both values match the omitted predicate. Duplicate values are one value. Any other value is `422 REQUEST_INVALID`. When `q` is also present, a dictionary must match both.

`POST /dictionaries` body is `{ "name", "display_name", "description"?, "entries" }`. The response is `201` `{ "dictionary": { … } }` including entries and usages. `name` already registered is `409 DICTIONARY_NAME_DUP`. A body that includes `name` on `PATCH` is `422 REQUEST_INVALID` because `name` is not a patch field.

`PATCH /dictionaries/{id}` accepts any subset of `display_name`, `description`, `deprecated`, and `entries`. `deprecated: true` sets `deprecated_at` when it is null. `deprecated: false` clears it. Omitting `entries` leaves the codes unchanged and does not write entry rows. Concurrent patches of one Dictionary are serialized; a patch that includes `entries` replaces the whole set, and a concurrent patch does not return `INTERNAL_ERROR`. The response is `{ "dictionary": { … } }`.

`DELETE /dictionaries/{id}` is `204` with an empty body. A Dictionary named by any version attribute or any publish snapshot is `409 DICTIONARY_IN_USE`; Problem `detail` names the referring `table_name.attribute_name` pairs.

### 4.9 `GET /entities/{id}/change-log`

Permission: `entity:data_read`. A caller without it receives `403 AUTH_FORBIDDEN` before the id is resolved. `entity:write` and `entity:access_manage` do not make the Entity or an event readable.

The caller also needs a current effective `read` grant. No effective `read` grant and an unknown Entity are the same `404 ENTITY_NOT_FOUND`. Pending regeneration of this Entity's access views is `503 ENTITY_ACCESS_PENDING` with `Retry-After`. Another Entity still answers. A shape over the combination cap is `409 ENTITY_ACCESS_COMBINATION_LIMIT`.

List and detail use one eligibility decision. The response projects the caller's current policy onto the stored snapshots, including a deleted row and a superseded version whose physical table is gone. It does not contain `physical_table`, a raw stored image, or an identity taken from an unavailable side.

The list is a **Change Log Sequence Page** (`docs/conventions-pagination.md` §4.3):

```json
{
  "items": [
    {
      "sequence": 12,
      "occurred_at": "2026-10-02T00:00:00Z",
      "operation": "insert",
      "version_id": "ver_0123456789abcdef",
      "version_number": 1,
      "source": "user",
      "subject": "user_ada",
      "subject_label": "Ada",
      "before": { "state": "absent" },
      "after": {
        "state": "visible",
        "values": { "row_id": 7, "sku": "LEFT", "secret": null, "__withheld": ["secret"] }
      }
    }
  ],
  "limit": 50,
  "next_cursor": null
}
```

`limit` is always 50. The request does not send `limit`, `offset`, or `total`. Items are the newest eligible events by sequence, at most 50. An event is eligible when at least one existing side is authorized. An update whose two visible projections are equal, including withheld markers, is omitted. An update with only one visible side is returned. A presentation-suppressed event is absent from `items`; it is not a separate error on the list.

Each event carries `version_id` and `version_number`, the logical **Entity Version**, not a physical table name. `before` and `after` are sides:

| `state` | Meaning | Payload |
| --- | --- | --- |
| `absent` | Not part of the operation. An insert has no before side. A delete has no after side | No `values` |
| `visible` | Projected with the caller's cell rules | `values`, including a withheld marker |
| `unavailable` | Not safely readable | No `values`. The response does not say whether the side failed a row rule or a historical schema check |

A visible side's `values` use the projected attribute names. A withheld cell is null and its name is listed in `__withheld`. The clear value is not present. Identity stays on the side that produced it. The envelope has no `row_id` and no `business_key`.

`next_cursor` is an integrity-protected opaque continuation. It is bound to the caller, the Entity, the query, and an expiry of 60 seconds, the same lifetime as a signed access context. The query binding includes `row_identity`, `version_id`, and `row_id`. It is a position, not a copy of the grant decision: every request authorizes again. The position is the last candidate fully evaluated for that page, including a candidate omitted from `items`. A page with fewer than 50 visible events still returns `next_cursor` when further candidates remain, including when `items` is empty. `next_cursor` null means the requested range is exhausted. The next request sends that cursor as `cursor` and repeats the same query. A missing, tampered, expired, or rebound cursor (a different caller, Entity, or query, including a cursor that omits `row_identity`, `version_id`, or `row_id`, or a request that changes one of them) is `422 REQUEST_INVALID`. That error does not include a scan position and does not say whether any event exists.

A database error, including the platform statement timeout, is an error response. It is not `next_cursor` null and not an empty `200` page. Sparse visibility can run until that timeout. This list does not add an index, a scan budget, or a time window, and it does not promise noninterference or a measured limit. Residual disclosures remain: how long the read takes, gaps in the visible sequence, and the fact that a continuation exists.

Query parameters, all optional, combine. An omitted parameter does not constrain that side. Omitting both time bounds does not add a window.

| Param | Rule |
| --- | --- |
| `cursor` | Opaque continuation from `next_cursor`. Omit it for the newest page. A blank, tampered, expired, or rebound value is `422 REQUEST_INVALID` |
| `operation` | `insert`, `update`, or `delete`. A filter does not return an ineligible event |
| `source` | `user`, `channel_run`, or `unattributed`. `unattributed` matches a null source |
| `subject` | Exact stored subject id. A display name does not match |
| `row_identity` | Business-key text. A hit is a visible side whose projected Business Key is present, clear, and equal to this text. A masked cell, a withheld cell, a cell outside the caller's shape, and a value on an unavailable side do not match. When that key cannot appear as a clear cell for this caller, the response is `422 ENTITY_CHANGE_LOG_QUERY_UNSUPPORTED`, not an empty exhausted page. A row-varying mask still answers: a masked row does not match and does not reject the list. A blank value is the same as omitting it |
| `version_id` | Logical **Entity Version** id. It is sent together with `row_id` and names that version's row. The same integer `row_id` on another version does not match. A blank value is the same as omitting it |
| `row_id` | Integer row id inside that version. It is sent together with `version_id`. A blank value is the same as omitting it. A value that is not an integer is `422 REQUEST_INVALID` |
| `occurred_from` | Inclusive **Instant**. Omit it to leave the start open. The bound is that exact Instant, with or without a fractional second |
| `occurred_to` | Inclusive **Instant**. Omit it to leave the end open. A value with no fractional seconds includes that whole second. A value with a fractional second is that exact Instant |

Any other `operation` or `source`, or an `occurred_from` / `occurred_to` that is not an **Instant**, is `422 REQUEST_INVALID`. The outbound `occurred_at` is a second-precision **Instant**. Using that text as `occurred_to` includes the entry, because a fraction-less upper bound covers the second.

`row_id` without `version_id`, `version_id` without `row_id`, or `row_identity` together with that pair is `422 ENTITY_CHANGE_LOG_QUERY_UNSUPPORTED`. `detail` is `This change-log query is not supported.` It does not include a scan position and does not say whether a row or value exists. A candidate predicate may narrow the stored page. The hit is still the exact comparison on the authorized side. A candidate that fails that comparison is not returned. This list does not add an identity index, does not claim a production indexed access path, and does not add a measured scan budget.

A dropped physical table leaves its entries in place. The list still returns an eligible one, identified by `version_id` and `version_number`. The read does not select from the dropped relation.

`source` is `user`, `channel_run`, or null. The entry stores the subject id. `subject_label` is resolved on read. A user subject uses the user's name when the user exists, and the stored id when it does not. A missing user does not drop the entry. A channel-run subject uses the stored run id. The response has no channel link. An unattributed entry has `source`, `subject`, and `subject_label` null.

This list orders by sequence descending. It is not the checkpoint read. A Data Channel `read.changes` node reads forward by `commit_seq` up to the greatest commit sequence captured when the run opened that stream (`docs/business-data-channel.md` §6.1). `commit_seq` is assigned when the writing transaction commits. The list response does not include `commit_seq`.

Retention cleanup and a delete of an entity's entries record the greatest deleted `(commit_seq, seq)` as that entity's purge mark, in the same statement as the delete. A later delete that removes nothing does not lower the mark. The list does not return the mark. A stored checkpoint strictly behind it fails `read.changes` with `CHANNEL_CHECKPOINT_INVALID`.

The Console change-log tab is shown to a caller who already holds `entity:data_read` while recording is on. It lists projected rows, the logical version, and per-side identity taken only from visible sides. It asks for a business key and, separately, a version id plus a row id. It does not show a physical-table column. Switching Entity clears the continuation and keeps the filters. Older is available when `next_cursor` is present, including when `items` is empty. The empty-history sentence is only the first page of a range that is already exhausted. An empty page that still has a continuation, and a later page that is exhausted and empty, do not use that sentence. A rejected cursor shows the problem message and does not start another request by itself.

### 4.10 `GET /entities/{id}/change-log/{sequence}`

Permission: `entity:data_read`. The same `403 AUTH_FORBIDDEN` applies before the id is resolved. `entity:write` and `entity:access_manage` do not make the event readable. No effective `read` grant, an unknown Entity, an ineligible event, and a presentation-suppressed event are the same `404 ENTITY_NOT_FOUND`. The detail uses the list's eligibility decision and does not apply the list's business-key or version-row lookup. An authorized event stays readable by sequence when it would not match that lookup. An event the list would omit because it is ineligible, including one that matches a lookup only through a raw hidden value, is not found. Pending regeneration and the combination cap use the same `503 ENTITY_ACCESS_PENDING` and `409 ENTITY_ACCESS_COMBINATION_LIMIT` as the list. `sequence` below 1 is `422 REQUEST_INVALID`.

Success `200` is one list item. It does not add a raw image:

```json
{
  "sequence": 12,
  "occurred_at": "2026-10-02T00:00:00Z",
  "operation": "update",
  "version_id": "ver_0123456789abcdef",
  "version_number": 1,
  "source": "user",
  "subject": "user_ada",
  "subject_label": "Ada",
  "before": { "state": "unavailable" },
  "after": {
    "state": "visible",
    "values": { "row_id": 7, "sku": "LEFT", "secret": "new" }
  }
}
```

`before` and `after` follow the side rules in §4.9. The body does not contain `physical_table`. A dropped physical table leaves an eligible entry in place, projected from the stored snapshot and named by its logical version. The read does not select from the relation. The not-found body does not include a scan position and does not say whether a stored row exists.

### 4.11 `GET /entities/{entity_id}/change-log/field-counts`

Requires `entity:data_read` and the same current read grant as §4.9. This endpoint reads the first, newest page of up to 50 projected history events with no filters or cursor. It counts an update only when both sides are visible and at least one shared projected field differs. Each such update contributes once to `sampled_updates` and once per differing field to `fields`, excluding `row_id`. Results are ordered by descending count. These are counts for the caller's visible sample, with no raw values or estimate of full-table activity.

```json
{
  "sampled_updates": 4,
  "fields": [{ "name": "status", "count": 4 }, { "name": "price", "count": 1 }]
}
```

## 5. Entity Version And Attribute Endpoints

| Method | Path | Permission | Purpose |
| --- | --- | --- | --- |
| `GET` | `/entities/{id}/versions` | `entity:read` | List versions (**Offset Page**) |
| `POST` | `/entities/{id}/versions` | definition management on that Entity | Open the next unpublished version |
| `GET` | `/entities/{id}/versions/{version_id}` | `entity:read` | Get one version with attributes |
| `PATCH` | `/entities/{id}/versions/{version_id}` | definition management on that Entity | Save an unpublished current version's shape |
| `POST` | `/entities/{id}/versions/{version_id}/publish` | definition management on that Entity | Publish: enqueue table create (`entity_reconcile`) |
| `POST` | `/entities/{id}/versions/{version_id}/publish/preview` | definition management on that Entity | List Data Channel write nodes the new head would make incompatible, and the `all_clear` field effect |

### 5.1 `GET /entities/{id}/versions`

**Offset Page** (`version DESC`, `id DESC`). Query params: `limit` (default **50**, max **200**), `offset` (default **0**).

Response items are version summaries (`attributes` omitted; `attribute_count` present). Missing entity is `404 ENTITY_NOT_FOUND`.

### 5.2 `POST /entities/{id}/versions`

Opens the next version under this Entity. The current version must be `published` and the Entity must not be deprecated. Otherwise `ENTITY_NOT_PUBLISHED` or `ENTITY_DEPRECATED`. A `publishing` Entity is `ENTITY_PUBLISHING`.

The new version starts as a copy of the current version's saved shape; the body overlays that copy. The new version's change-log draft is the effective record, not the previous version's draft columns. `live_change_log` supplies that pair: a missing effective row is recording off and never-expire. The body does not accept `change_log_enabled` or `change_log_retention_days`. A present field is `422 REQUEST_INVALID`.

```json
{
  "attributes": [
    {
      "name": "lot_id",
      "type": "string",
      "required": true,
      "unique": true,
      "indexed": false,
      "description": "Lot identifier",
      "config": { "max_length": 32 }
    }
  ]
}
```

The field is optional. An omitted field stays as copied. A body that does not change the shape is still a new unpublished version.

The server classifies the overlay against the current published shape before write validation. An `unchanged` classification, including an omitted `attributes` field and a body that repeats the stored attributes, stores a copy of the published shape and does not re-apply attribute write rules. A body that changes the shape must satisfy those rules. Failure is `422 ENTITY_ATTRIBUTE_INVALID`.

Opening a version reads the effective record and does not change it. The new version is `unpublished` and readable immediately. Its table does not exist until publish succeeds. The prior version becomes superseded. The prior version's table and rows are untouched.

Success `201`: `{ "version": { … } }`.

### 5.3 `GET /entities/{id}/versions/{version_id}`

Success `200`: `{ "version": { … } }` with full `attributes`. Missing entity or version is `404 ENTITY_NOT_FOUND` or `404 ENTITY_VERSION_NOT_FOUND`. A version id that does not belong to the entity is `404 ENTITY_VERSION_NOT_FOUND`.

### 5.4 `PATCH /entities/{id}/versions/{version_id}`

Saves a shape on the current `unpublished` version. A superseded target is `422 ENTITY_VERSION_SUPERSEDED`. A published or publishing target is `422 ENTITY_NOT_UNPUBLISHED` or `422 ENTITY_PUBLISHING`. A deprecated Entity is `422 ENTITY_DEPRECATED`.

Accepted fields: `attributes`. Omitted fields stay unchanged. `attributes`, when present, is the full replacement set. Any valid shape is accepted, including changes the classifier would call `breaking`. `change_log_enabled` and `change_log_retention_days` are not accepted. A present field is `422 REQUEST_INVALID`. The draft switch and retention are saved by `PATCH /entities/{id}` (§4.4).

Success `200`: `{ "version": { … } }`.

#### Restoring a Business Key declaration in a draft

If a draft saved effective lookup patterns as explicit declarations, a removal-only publish can report `shape_changed`. An intentional edit can produce the same difference. Review it before restoring the declaration.

1. List versions (§5.1) and find the version with `alignment.is_serving_head` set to true. Read its attributes and those of the current unpublished draft (§5.3).
2. Confirm that the same attribute is still the Business Key and that its index settings should match the serving version. Copy only `indexed` and `access_patterns` from that key into the draft.
3. PATCH the draft version (§5.4) with the complete draft attribute list in its existing order, keeping other edits. Include only writable fields (§3.1). Omit `attribute_id`, `dictionary`, `behind`, `target` and `reference_snapshot`.
4. Preview the saved version (§5.6). Request `preserve_rows: true` only if the preview confirms eligibility.

### 5.5 `POST /entities/{id}/versions/{version_id}/publish`

Publishes the current `unpublished` version: set `publishing` and enqueue `entity_reconcile` to CREATE the version's physical table, replace the stem view so it selects that table, then store `published`. A later retry of a `published` version whose `change_log_policy` is `pending` does not set `publishing`. The previous physical table is not renamed. Acceptance freezes each dictionary attribute's active codes and deprecation into that Job's `dictionary_bindings`. It also freezes each reference attribute's target **Business Key** (attribute name, type, and `max_length` when `string`) into `reference_bindings`. Between acceptance and execution, a changed active code set, a Dictionary deprecated after acceptance, or a target Business Key that no longer matches the freeze fails the Job with `ENTITY_ATTRIBUTE_INVALID` and creates no table. The CHECK uses the frozen codes. The reference column uses the frozen key.

Send `Content-Type: application/json` when supplying a body. The optional body accepts only `preserve_rows`, a boolean defaulting to `false`. Omitting the entire body starts an ordinary empty-table publish for an unpublished version. On a retry of a `publishing` version, omission inherits the active attempt's mode. Sending `{}` or `{"preserve_rows": false}` selects the empty-table mode explicitly.

Setting `preserve_rows` to `true` requires definition management and access-policy management on that same Entity. A successful copy retains row IDs and the values of retained columns before the new table serves. It creates no Change Log entries. The Job input and successful result include `preserve_rows: true` for this mode. Publish, retry, and recovery require definition management on that Entity. An already accepted Job continues after a membership is revoked. A later submit, retry, or recovery is authorized again.

Review the copy eligibility and dependencies in §5.6 before requesting `preserve_rows`.

Copying requires a serving predecessor and a pure removal of attributes. The Business Key, retained definitions and ordering, reference bindings, active dictionary codes and effective Change Log policy must stay unchanged. Resolve any pending policy and custom access dependencies first. The shared all-clear profile may only narrow. Eligibility is checked at enqueue and during execution. An ineligible request returns `422 ENTITY_PRESERVE_ROWS_INELIGIBLE`. Reusing a running publish with a different copy mode returns `422 ENTITY_PUBLISHING`.

- Empty `attributes` is `422 ENTITY_PUBLISH_EMPTY`.
- A non-current target is `422 ENTITY_VERSION_SUPERSEDED` except for policy recovery on the latest published version. A newer unpublished draft is allowed. A later published version prevents that recovery.
- `422 ENTITY_NOT_UNPUBLISHED` applies to a published version with no pending policy. A current `publishing` version accepts an idempotent request or recovery of its original attempt.
- Deprecated Entity is `422 ENTITY_DEPRECATED`.
- The first publish of an Entity, and a publish whose shape is not `unchanged` relative to the latest published shape, apply the attribute write rules. Failure is `422 ENTITY_ATTRIBUTE_INVALID` and does not enqueue. A reference whose target current version has no Business Key is that failure. An `unchanged` successor of an already published shape is enqueued as stored and still freezes reference keys from the targets' current versions. Publish does not rewrite that shape. A publish that changes this entity's Business Key while an **Inbound Reference** exists is `409 ENTITY_REFERENCED`.

Enqueue is idempotent:

- An in-flight create or drop Job for this version is returned as `200` with that Job. A second Job is not minted.
- Otherwise the response is `201` `{ "job": { … } }`.

The current Job ID identifies the active attempt. Preparation stores stable attribute IDs while the version remains `publishing`. Under the exclusive per-Entity write lock, one PostgreSQL transaction creates the physical table, optionally copies retained fields and row IDs, applies the effective Change Log policy and triggers, swaps the stem, regenerates Profile Views and verifies activation. On success, metadata stores the bindings and version snapshots, marks the policy `applied` and the version `published`. A recording table port without an entity database stores a null policy.

A confirmed rollback leaves the previous table serving and returns the version to `unpublished`. After an entity-database commit, or while its outcome remains uncertain, unfinished metadata keeps the version `publishing`. Retry this endpoint with the same `preserve_rows` setting. The new Job reuses the frozen input and attribute IDs. If the stem already selects the target, the Job verifies the policy and triggers and completes metadata without repeating the copy.

A `published` version carrying a legacy `pending` policy can retry policy alone. The stem must still select its table. This retry keeps `published` and leaves earlier unrecorded writes outside the log. When a serving version has recording enabled and the policy is pending, API and Channel row writes fail with `ENTITY_PUBLISHING` until recovery.

Success envelope on the Job (`result` only when `succeeded`):

```json
{
  "schema": "entity_reconcile.v1",
  "entity_version_id": "0123456789abcdef",
  "table_name": "material__v1__0123456789abcdef",
  "action": "created",
  "columns_added": 1,
  "nullability_relaxed": 0,
  "types_widened": 0,
  "unique_added": 1,
  "unique_dropped": 0,
  "indexes_added": 1,
  "indexes_dropped": 0
}
```

`indexes_added` counts attributes requiring an additional index beyond their unique constraint. A string Business Key contributes one for prefix lookup. An integer Business Key relies on its unique constraint and contributes zero.

`action` is `created` when the run creates the table, including when that same run also applies policy. A retry that runs only the policy step returns `action` `change_log_policy` and does not include the column-count fields:

```json
{
  "schema": "entity_reconcile.v1",
  "entity_version_id": "0123456789abcdef",
  "table_name": "material__v1__0123456789abcdef",
  "action": "change_log_policy"
}
```

A publish-enqueue audit event is written only when a Job is minted.

### 5.6 `POST /entities/{id}/versions/{version_id}/publish/preview`

Empty body. Computes, and does not store, the Data Channel write nodes whose mapping would be incompatible with this version as the Entity head (`docs/business-data-channel.md` §5.3). Publish is not refused when the list is non-empty.

`200`:

```json
{
  "incompatible_write_nodes": [
    {
      "channel_id": "chn_01HZX",
      "channel_name": "Material master",
      "node_id": "nd_write",
      "node_name": "Write materials",
      "on_incompatible_head": "fail",
      "reasons": ["attribute_missing"]
    }
  ],
  "change_log_effect": "none",
  "preserve_rows": {
    "eligible": true,
    "blockers": [],
    "removed_attributes": ["synced_at"],
    "affected_channels": [
      { "channel_id": "chn_01HZX", "name": "Material master", "role": "write", "sql_only": false }
    ],
    "affected_policies": { "profiles": [], "grants": [], "restrictions": [] }
  },
  "all_clear_effect": {
    "added_attributes": ["unit_cost", "supplier_price"],
    "removed_attributes": [],
    "expands_access": true
  }
}
```

`reasons` is a non-empty list drawn from `attribute_missing`, `match_key_not_unique`, and `business_key_missing`. Only write nodes in each channel's current published version are listed. A version that cannot be published for another reason still returns this list. Missing entity or version is `404`.

`preserve_rows` describes copy eligibility. `blockers` lists applicable reasons from `no_successor`, `shape_changed`, `policy_pending`, `policy_changed`, `bindings_changed`, `access_dependencies` and `permission_required`. For attribute removals, `affected_channels` lists linked readers and writers with `sql_only`. Restricted names and IDs are null. Review implicit source keys and SQL separately because the explicit mapping check cannot verify every column reference. Callers with access-policy management on that Entity see affected profile, grant and restriction IDs. Other callers receive an empty `affected_policies` object.

`all_clear_effect` compares the current `all_clear` profile with the candidate published shape. `added_attributes` and `removed_attributes` are attribute names. `expands_access` is true when at least one added attribute would become `clear` on `all_clear`. A caller without access-policy management on that Entity sees this field change and the risk statement, and does not see grant subjects, groups, grant records, or other policy content. A first publish also states that the User who completes that publish receives the default personal data grant.

`change_log_effect` is always present. It compares the effective record with that version's `change_log_enabled` and `change_log_retention_days`. `none` adds no deletion. `delete_all` is when effective recording is on and the draft turns it off. `delete_expired` is when recording stays on and the draft window is shorter. A never-expire draft is not shorter. A finite draft is shorter than never-expire. When both are finite, shorter means the draft's number of days is less than the effective number of days. This preview does not store the effect.

## 5a. Entity Membership

Business rule: `docs/business-entity.md` §6.1. Capabilities are `definition` and `access_policy`.

| Method | Path | Authorization | Purpose |
| --- | --- | --- | --- |
| `GET` | `/entities/{id}/memberships` | `can_view_memberships` | List memberships on this Entity |
| `POST` | `/entities/{id}/memberships` | `entity:membership_manage` | Create one membership (`201`) |
| `PATCH` | `/entities/{id}/memberships/{membership_id}` | `entity:membership_manage` | Change capabilities |
| `DELETE` | `/entities/{id}/memberships/{membership_id}` | `entity:membership_manage` | Delete (`204`) |

Create body:

```json
{
  "subject": { "type": "group", "id": "grp_01HZX" },
  "capabilities": ["definition", "access_policy"]
}
```

`subject.type` is `user`, `role`, or `group`. The subject cannot change after create. Update body is `{ "capabilities": ["definition"] }`. An empty capability set is `422 ENTITY_MEMBERSHIP_INVALID`. Revoking every capability uses `DELETE`.

List and write responses use `{ "items": [ Membership ] }` or `{ "membership": Membership }`. A membership is `{ "id", "entity_id", "subject", "capabilities", "created_at", "updated_at" }`. `subject` is `{ "type", "id", "display_name", "missing" }`. A subject that no longer exists has `missing: true` and `display_name: null`, and grants nothing. `subject.account` is present for an existing User only when the caller has effective `users:read`. User and group pickers use `users:read`. Role pickers use `roles:read`.

A membership id that is missing, or that belongs to another Entity, is `404 ENTITY_MEMBERSHIP_NOT_FOUND`. Unknown or invisible Entity is `404 ENTITY_NOT_FOUND`. A caller who can see the Entity but cannot view memberships is `403 AUTH_FORBIDDEN`.

| Code | Status | When |
| --- | --- | --- |
| `ENTITY_MEMBERSHIP_DUPLICATE` | 409 | That subject already has a membership on this Entity |
| `ENTITY_MEMBERSHIP_INVALID` | 422 | Unknown subject, empty capability set, or a capability outside the closed set |
| `ENTITY_MEMBERSHIP_NOT_FOUND` | 404 | No row for this id on this Entity |
| `ENTITY_NOT_FOUND` | 404 | Unknown or invisible Entity |
| `AUTH_FORBIDDEN` | 403 | Missing Role switch, or a visible Entity without the required management capability |

A successful create, change, or delete writes a **Management Audit Event**: resource type `entity_membership`, resource id the membership id, action `entity_membership.create`, `entity_membership.update`, or `entity_membership.delete`. Detail is `{ "entity_id", "subject": { "type", "id" }, "old_capabilities", "new_capabilities", "source" }`. `old_capabilities` is null on create. `new_capabilities` is null on delete. Creator auto-assignment uses `source` `creator`. An administrator assigning self uses `source` `self`. Other writes use `source` `assignment`. A failed write writes no success audit. A membership change does not increase `policy_revision`.

## 6. Table Drop

| Method | Path | Permission | Purpose |
| --- | --- | --- | --- |
| `POST` | `/entities/{id}/versions/{version_id}/drop-table` | `entity:drop_table` | Enqueue table drop (`entity_table_drop`) |

The body is an empty object. Without `jobs:read`, a returned Job contains only its id. With `jobs:read`, the response is a platform Job in `{ "job": { … } }` using the Job shape in `docs/api-contracts-jobs.md`. Observe, logs, and cancel stay on `/jobs/{id}`. Domain enqueue does not require `jobs:run`.

`input` is `{ "entity_version_id": "0123456789abcdef" }`. `trigger_kind` is `user`; `trigger_ref` and `created_by` are the acting User.

Publish create and drop share one execution lock keyed per Entity (`entity_table:{entity_id}`), not per kind and not per version. A runner that cannot take the lock ends that Job `failed` with `JOB_ALREADY_ACTIVE`. The lock is the race backstop; it is not an HTTP 409.

Failures leave Job `result` null and carry `error_code` / `error_message`. Success writes the kind envelope and only then.

The worker opens the entity owner pool for publish, drop, and view regeneration Jobs. Persistent API also opens process-local owner and reader pools for the **Entity Data API** (`docs/api-contracts-entity-data.md`). The Metadata MCP process does not open an entity pool. The Entity MCP process opens the reader pool and a signer pool, and does not open the owner pool (`docs/api-contracts-entity-mcp.md`).

### 6.1 `POST /entities/{id}/versions/{version_id}/drop-table`

Permitted on a published version that is not the metadata head, or on the head after the Entity is deprecated. Dropping the head, in one entity-database transaction, drops every view in `entity_exposure` and `entity_access` that currently depends on that physical table, then the stem view, then the table. Each view is dropped by name, without `CASCADE`. A companion that the current shape did not create is not required. After that transaction commits, the Entity's profile-view bindings are cleared. Dropping the table still in service — the metadata head while the Entity is not deprecated — is `422 ENTITY_TABLE_IN_SERVICE`. Dropping that head while a Data Channel references the Entity is `409 ENTITY_IN_USE`. An empty superseded table stays droppable. Deleting a never-published Entity that a Data Channel references is also `409 ENTITY_IN_USE`. Opening a newer unpublished version does not take that table out of service.

Enqueue is idempotent with the same in-flight rule as publish (`200` returns the in-flight Job). A version whose snapshot is already empty is `200` `{ "job": null, "version": { … } }`.

Emptiness is checked in the same transaction as the drop. A non-empty table fails the Job with `ENTITY_TABLE_NOT_EMPTY`. The HTTP enqueue does not treat a pre-check as a guarantee.

The drop removes the relation and the triggers on it. On the head it also removes the `entity_exposure` and `entity_access` views that currently depend on that table, by name and without `CASCADE`, in that same transaction, then clears that Entity's profile-view bindings. Change-log entries that name the table remain until retention removes them or a publish turns recording off. The list and the entry read still return those entries (§4.9, §4.10).

Success envelope:

```json
{
  "schema": "entity_table_drop.v1",
  "entity_version_id": "0123456789abcdef",
  "table_name": "material__v1__0123456789abcdef"
}
```

A table-drop-enqueue audit event is written only when a Job is minted. Visibility of this action in the Console is limited to callers holding `entity:drop_table`.

## 7. Problem Codes

Kernel codes (`REQUEST_INVALID`, `AUTH_UNAUTHENTICATED`, and the other codes in `docs/conventions-errors.md`) apply as usual. Entity-owned codes:

| Problem Code | HTTP status | When |
| --- | --- | --- |
| `ENTITY_NOT_FOUND` | 404 | Unknown or invisible Business Entity id. A bulk Tag add or remove lists every such id in `subjects` as `{ "kind": "entity", "id" }` |
| `ENTITY_CHANGE_LOG_QUERY_UNSUPPORTED` | 422 | The change-log list lookup cannot be answered on an authorized clear cell. The business key cannot appear as a clear cell, `row_id` is sent without `version_id`, `version_id` is sent without `row_id`, or `row_identity` is sent with that pair. `detail` is `This change-log query is not supported.` It does not name a scan position or say whether a row or value exists. A non-integer `row_id` stays `REQUEST_INVALID` |
| `ENTITY_VERSION_NOT_FOUND` | 404 | Unknown version id, or the version is not under the given entity |
| `ENTITY_TABLE_NAME_INVALID` | 422 | `table_name` charset, length, or reserved physical table name (stem, `__v`, digits, `__`, 16 lowercase hexadecimal digits) is outside the rule |
| `ENTITY_TABLE_NAME_DUP` | 409 | `table_name` already registered |
| `ENTITY_ATTRIBUTE_INVALID` | 422 | Attribute `name` charset, length, reserved (`row_id`), or duplicate within the version; `display_name` exceeding 256 characters; `type` missing or outside the **Attribute Type** closed set; `config` missing, carrying another type's key, or an unknown key; `string` `max_length` outside 1–65535; `decimal` precision or scale outside the rule; dictionary `dictionary_id` missing or unknown, or the Dictionary has no active code at publish; `entries` on an attribute; `target_entity_id` missing, unknown, or naming a deprecated entity; `business_key` on a type other than `string` or `integer`, without `unique` and `required`, or on more than one attribute; a `reference` whose target current version has no Business Key at publish; or a retired top-level field (`kind`, `normalized_type`, `precision`, `scale`, `target_table_name`, `enumeration`). `detail` names the concrete rule (and the value when safe to show) |
| `DICTIONARY_NOT_FOUND` | 404 | Unknown Dictionary id |
| `DICTIONARY_NAME_DUP` | 409 | Dictionary `name` already registered |
| `DICTIONARY_INVALID` | 422 | Dictionary `name`, `display_name`, or entry shape outside the rule; duplicate code; or removal of a code that a publish snapshot contains. `detail` names the concrete rule |
| `DICTIONARY_IN_USE` | 409 | Delete while any Entity Version attribute or publish snapshot names the Dictionary. `detail` names referring `table_name.attribute_name` pairs |
| `DICTIONARY_DEPRECATED` | 422 | A dictionary attribute newly selects, or changes `dictionary_id` to, a deprecated Dictionary |
| `ENTITY_NOT_UNPUBLISHED` | 422 | Save or publish targeted a version that is not `unpublished` |
| `ENTITY_NOT_PUBLISHED` | 422 | Open version while the current version is not `published` |
| `ENTITY_PUBLISHING` | 422 | Writes during publication or while required recording is pending, or a retry with a different copy mode |
| `ENTITY_PRESERVE_ROWS_INELIGIBLE` | 422 | The requested row copy fails the conditions in §5.5 |
| `ENTITY_PUBLISH_EMPTY` | 422 | Publish with an empty attribute list |
| `ENTITY_DEPRECATED` | 422 | A deprecated Business Entity is closed. A bulk Tag add or remove lists every deprecated id in `subjects` as `{ "kind": "entity", "id" }` |
| `ENTITY_NEVER_PUBLISHED` | 422 | Deprecate while the Entity has never been published |
| `ENTITY_ALREADY_DEPRECATED` | 422 | Deprecate when already deprecated |
| `ENTITY_ALREADY_PUBLISHED` | 409 | Delete after the Entity has been published, while no version is `publishing` |
| `ENTITY_REFERENCED` | 409 | Deprecate, delete of a never-published definition, or a save or publish that changes the **Business Key** (removed, moved, type, or `string` `max_length`), while a current version (including this entity's own) has an **Entity Reference** aimed at this entity |
| `ENTITY_VERSION_SUPERSEDED` | 422 | Save or publish targeted a superseded version |
| `ENTITY_TABLE_IN_SERVICE` | 422 | Table drop targeted the table still in service: the metadata head of an Entity that is not deprecated. Opening a newer unpublished version does not take that table out of service |
| `ENTITY_IN_USE` | 409 | A Data Channel references the Entity. Applies to deleting a never-published Entity and to dropping its live head |
| `ENTITY_MEMBERSHIP_NOT_FOUND` | 404 | Unknown membership id, or the membership is not on the given Entity |
| `ENTITY_MEMBERSHIP_DUPLICATE` | 409 | That subject already has a membership on this Entity |
| `ENTITY_MEMBERSHIP_INVALID` | 422 | Unknown subject, empty capability set, or a capability outside `definition` and `access_policy` |

Job-terminal codes (successful GET of a failed Job; not Problem Details on the enqueue when the Job was minted):

| Problem Code | When |
| --- | --- |
| `ENTITY_ATTRIBUTE_INVALID` | Publish execution found an active code set different from acceptance, a Dictionary deprecated after acceptance, or a target Business Key that no longer matches the frozen reference binding. The version returns to `unpublished` and no physical table is created |
| `ENTITY_TABLE_NAME_CONFLICT` | Publish found the physical table name or the stem view's name already present in schema `entity_data` |
| `ENTITY_TABLE_NOT_EMPTY` | Drop found rows in the same transaction |
| `JOB_ALREADY_ACTIVE` | Runner could not take `entity_table:{entity_id}` |
| `JOB_WORKER_LOST` | Occupancy stale (`docs/api-contracts-jobs.md`) |
| `JOB_RUNNING_TIMEOUT` | Running-time snapshot exceeded |
| `JOB_EXECUTION_FAILED` | Runner aborted unexpectedly |

## 8. Management Audit

Persist a **Management Audit Event** for: Business Entity create, definition save, version open, publish enqueue, deprecate, definition delete, and table-drop enqueue; for Dictionary create, update, and delete; and for Entity Membership create, update, and delete (§5a). Tag replacement is §4.4a. Bulk add and remove are §4.4b. Opening a version, publishing, deprecating, and dropping a table do not change Tags or `tag_revision`. Each event records actor, Instant, resource, action, and result.

## 8a. Entity Monitoring (`GET /entities/monitoring*`)

The Console opens Entity monitoring at `/console/monitoring/entities` in Monitoring & jobs (`operations`), separately from the Entity record. Its HTTP endpoints are `GET /entities/monitoring`, `GET /entities/monitoring/{entity_id}`, `GET /entities/monitoring/mcp`, and `GET /entities/access-logs*`. See `docs/api-contracts-entity-monitoring.md`.

## 9. Non-Goals

1. Any **Data Channel** contract: mapping, transform, lineage, channel load cadence, or channel write admission.
2. The **Entity Data API** (head schema and row verbs): `docs/api-contracts-entity-data.md`.
3. Serving delivery targets and Serving-layer delivery contracts.
4. Composite unique constraints, composite indexes, ALTER of a published table, and per-Entity evolution policy switches.
5. Registering the entity database as a **Source**, or collecting Entity Tables as **Catalog Object**s.
6. Access management shapes and data-plane access behavior: `docs/api-contracts-entity-access.md`.
7. Hierarchy or inheritance between Business Entities. An **Inbound Reference** is derived and is not a saved attribute. A many-to-many is not a link table, a relationship-entity subtype, or an extra attribute type. Semantic Type, a unit on `decimal`, a cardinality on `reference`, and a dictionary constraint on `string` or `integer` are not part of this contract.
8. A Grant × scope control plane for Permissions.
9. A global `POST /jobs` create path.
10. Metadata MCP tools for Business Entity or Dictionary. Entity data reads and Entity SQL are the Entity MCP endpoint (`docs/api-contracts-entity-mcp.md`).

## 10. References

- `docs/business-entity.md`
- `docs/api-contracts-entity-data.md`
- `docs/api-contracts-entity-mcp.md`
- `docs/business-entity-access.md`
- `docs/api-contracts-entity-access.md`
- `docs/business-jobs.md`
- `docs/business-login-auth.md`
- `docs/api-contracts-jobs.md`
- `docs/api-contracts-metadata-mcp.md`
- `docs/conventions-errors.md`
- `docs/conventions-pagination.md`
- `docs/conventions-time.md`
- `docs/env.md`
- `docs/glossary.md`
