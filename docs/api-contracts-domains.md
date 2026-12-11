# refraq API Contracts: Business Domains

## 1. Purpose

This document defines the HTTP endpoints for **Business Domain**s, the domain tree with caller-scoped counts, **Domain Transfer**, **Domain Relations**, cross-domain couplings, **Domain Landscape**, and domain assignment on **Business Entity** and **Data Channel** records.

Related boundaries:

- Business rules: `docs/business-domains.md`
- Entities HTTP: `docs/api-contracts-entity.md`
- Data Channels HTTP: `docs/api-contracts-data-channel.md`
- Problem Details and Problem Codes: `docs/conventions-errors.md`
- Terminology: `docs/glossary.md`

## 2. Cross-Cutting Rules

- Success responses use `application/json`; failures use RFC 9457 Problem Details (`application/problem+json`).
- Authentication is a Session cookie or a **User PAT** Bearer token (`401 AUTH_UNAUTHENTICATED` when missing/invalid, `403 AUTH_FORBIDDEN` when lacking required permission).
- Request bodies reject unknown fields (`extra="forbid"` → `422 REQUEST_INVALID`).
- Read endpoints (`GET /domains/tree`, `GET /domains/{domain_id}`, `GET /domains/{domain_id}/relations`, `GET /domains/couplings`, `GET /domains/landscape`, `GET /domains/landscape/activity`) accept any of `domain:read`, `entity:read`, or `channel:read`. Entity counts, nodes, and Entity-side edges require `entity:read` and follow definition visibility (`docs/business-entity-access.md` §12). Channel counts, nodes, and Channel-side edges require `channel:read`.

## 3. Endpoints

### 3.1 `GET /domains/tree`

Permissions: any of `domain:read`, `entity:read`, `channel:read`.

Returns `{ domains, uncategorized_entity_count, uncategorized_channel_count }`, where each node includes `id`, `name`, `description`, `parent_id`, `sort_order`, `depth`, `path` (`[{ id, name }]`), `direct_entity_count`, `direct_channel_count`, `entity_count` (subtree), `channel_count` (subtree), and `children`. Siblings are ordered by `(sort_order, name_key, id)`. Counts are computed via SQL aggregation without full-row or draft-graph loads.

### 3.2 `POST /domains`, `GET /domains/{domain_id}`, `PATCH /domains/{domain_id}`, `DELETE /domains/{domain_id}`

- `POST /domains` (`domain:write`): body `{ name, description?, parent_id? }`. Appends the new domain after its last sibling. Returns `201 { domain }`.
- `GET /domains/{domain_id}` (any of `domain:read`, `entity:read`, `channel:read`): returns `200 { domain }`.
- `PATCH /domains/{domain_id}` (`domain:write`): body `{ name?, description?, parent_id? }`. Validates cycles (`DOMAIN_CYCLE_INVALID`) and engineering depth guard (`DOMAIN_DEPTH_EXCEEDED`). A reparented domain is appended after its last sibling. Returns `200 { domain }`.
- `DELETE /domains/{domain_id}` (`domain:write`): returns `204` when unused, or `409 DOMAIN_IN_USE` when child domains or assigned records exist.

### 3.3 `POST /domains/reorder`

Permission: `domain:write`.

Body: `{ parent_id: string | null, ordered_ids: string[] }`.

`ordered_ids` must contain exactly the current direct children of `parent_id`; otherwise returns `422 DOMAIN_ORDER_INVALID`. Rewrites `sort_order` to match the given order. Returns `200 { domains }` (the siblings in order).

### 3.4 `POST /domains/{domain_id}/transfer`

Permission: `domain:write`.

Body:

```json
{
  "target_domain_id": "dom_0123456789ab",
  "move_subdomains": true,
  "move_entities": true,
  "move_channels": true,
  "delete_source": false
}
```

- `target_domain_id: null` means **Uncategorized** for assets and root level (`parent_id: null`) for moved subdomains.
- Executes in one transaction: moves only direct child domains (keeping their own subtrees and assets), direct Entities, and direct Channels.
- If a moved child domain's `name_key` collides with an existing child of the target, rejects the entire request with `409 DOMAIN_NAME_CONFLICT` and extension member `conflicting_names`.
- If `target_domain_id` equals the source or is inside the source's subtree while `move_subdomains` is true, fails with `422 DOMAIN_CYCLE_INVALID`. The engineering depth guard (`422 DOMAIN_DEPTH_EXCEEDED`) applies.
- If `move_subdomains`, `move_entities`, `move_channels`, and `delete_source` are all `false`, fails with `422 DOMAIN_TRANSFER_INVALID`.
- If `delete_source` is `true` and any child domain or asset remains in the source after the moves, fails with `409 DOMAIN_IN_USE`.

Response `200`:

```json
{
  "moved_subdomain_count": 1,
  "moved_entity_count": 3,
  "moved_channel_count": 2,
  "deleted": false
}
```

### 3.5 `GET /domains/{domain_id}/relations`

Permissions: any of `domain:read`, `entity:read`, `channel:read`.

Query parameters: `include_subdomains` (boolean, default `true`), `include_isolated` (boolean, default `false`).

Scope is the requested domain, plus its descendants when `include_subdomains` is `true`.

Returns `{ domain, path, entities, channels, edges, entity_references, channel_calls, isolated_entity_count, isolated_channel_count }`:

- `domain`: the requested `DomainOut`.
- `path`: ordered `{ id, name }` breadcrumbs from root to the requested domain.
- `entity_references[]`: `{ entity_id, attribute_name, attribute_display_name, target_entity_id }` from current-version `reference` attributes.
- `edges[]`: `{ channel_id, entity_id, role: "read" | "write" }` from explicit channel nodes and from entity-database SQL relation names bound to entities that exist now.
- `channel_calls[]`: `{ channel_id, target_channel_id }` from `channel_call_refs`.
- `entities[]` and `channels[]`: every in-scope node that has at least one returned edge (or every in-scope node when `include_isolated=true`), plus every out-of-scope end of a returned edge. Each item carries `in_domain` and `domain: { id, name } | null`, along with its summary item fields.
- `isolated_entity_count` and `isolated_channel_count`: always returned, counting visible in-scope nodes with no returned edge.

Rules:

- An edge is returned only when at least one end is in scope and both ends are visible to the caller (`entity:read` with definition visibility for Entities; `channel:read` for Channels).
- Effective scope for channel projections: published rows when the channel has a published version, otherwise draft rows.
- No row limit and no silent truncation.

### 3.6 `GET /domains/couplings`

Permissions: any of `domain:read`, `entity:read`, `channel:read`.

Returns:

```json
{
  "couplings": [
    {
      "source_domain_id": "dom_0123456789ab",
      "target_domain_id": "dom_fedcba987654",
      "entity_reference_count": 2,
      "channel_read_count": 1,
      "channel_write_count": 3,
      "channel_call_count": 0
    }
  ]
}
```

- One row per ordered pair of distinct owning domains (`source_domain_id != target_domain_id`, using each asset's own `domain_id`). Uncategorized ends are excluded.
- Direction: referencing Entity → referenced Entity; Channel → Entity read or written; calling Channel → called Channel.
- Applies the same visibility cut and effective-scope rule as §3.5.

### 3.7 Entity & Channel Facets, Filters, and Domain Assignment

- `GET /entities` supports `domain_id`, `include_subdomains` (default `true`), and `uncategorized` (`docs/api-contracts-entity.md` §4.1).
- `GET /entities/facets` (`entity:read`) returns `{ total, by_status, by_publish_status, by_domain, uncategorized_count, untagged_count, top_tags }` using SQL aggregation.
- `PUT /entities/{entity_id}/domain` and `POST /entities/domain` (`entity:write`) assign or clear `domain_id` (`docs/api-contracts-entity.md`).
- `GET /channels` supports `domain_id`, `include_subdomains` (default `true`), and `uncategorized` (`docs/api-contracts-data-channel.md` §5.3).
- `GET /channels/facets` (`channel:read`) returns `{ total, by_state, by_trigger, by_domain, uncategorized_count, untagged_count, top_tags }` using SQL aggregation.
- `PUT /channels/{channel_id}/domain` and `POST /channels/domain` (`channel:write`) assign or clear `domain_id` (`docs/api-contracts-data-channel.md`).

### 3.8 `GET /domains/landscape`

Returns `200 { domains, assets, edges }` under the read permissions in §2.

| Array | Item fields |
| --- | --- |
| `domains` | `{ id, name, parent_id }` with `parent_id: null` for root domains |
| `assets` | `{ id, name, description, kind, domain_id, status }` with `kind: "entity" \| "channel"`, nullable `description`, and `domain_id: null` for unassigned assets |
| `edges` | `{ source, target, kind, attributes }` with `source` and `target` identifying returned assets, `kind: "reference" \| "read" \| "write" \| "call"`, and `attributes: string[]` |

- The response includes the full domain hierarchy and every eligible visible asset, including isolated and unassigned assets. Eligible Entities have list status `not_serving` or `serving`. Every visible Channel is eligible, including draft and inactive Channels.
- `status` is `serving` or `not_serving` for an Entity (`serving` when a non-deprecated serving head exists) and `active`, `inactive`, or `draft` for a Channel (`draft` when `published_version_number` is null, `inactive` when a published version exists and the Channel is not active).
- Both ends of every edge must be visible and eligible. References use visible attributes of the source Entity's current version. Channel dependencies use the published projection when the source Channel has a published version and the draft projection otherwise.
- There is one edge per ordered `(source, target, kind)`. For `reference`, the referencing Entity is the source and `attributes` contains its contributing fields' display names, using a field's name when its display name is absent. For `read` and `write`, the Channel is the source and the Entity is the target. For `call`, the calling Channel is the source. These three kinds return an empty `attributes` array. Activity fields do not change which edges are returned.

### 3.9 `GET /domains/landscape/activity`

Returns `200 { assets }` under the read permissions in §2, where each item is `{ id, calls_7d, row_estimate, runs_7d, rows_written_7d }` for the exact same eligible visible asset set as §3.8.

- `calls_7d` is the Entity access-log call count on an hour-aligned seven-day window: it sums completed hourly buckets in `entity_access_hourly` whose hour starts at or after the seven-day cutoff (`ceil_hour(now - 7d)`) up to the rollup watermark, plus unrolled rows in `entity_access_logs` at or after `max(watermark, now - 7d)`. It is `0` for a Channel and for an Entity with no such calls.
- `row_estimate` is the latest `entity_volume_daily.row_estimate` whose day is within the last 30 days, or `null` when that Entity has no such snapshot. It is `null` for a Channel. `0` is a real estimate.
- `runs_7d` counts succeeded and failed published Channel runs finished within the last seven days, including `subchannel` and `error` triggers and excluding draft runs, cancelled runs, skipped runs, and runs still pending retry. `rows_written_7d` sums inserted, updated, and deleted rows on the published run buckets in that window. Both are `0` for an Entity and for a Channel with no such activity. Compacted hour rows and uncompacted facts are stitched the same way as Channel Monitoring, without double-counting an hour.

## 4. Problem Codes

- `DOMAIN_NOT_FOUND` (404)
- `DOMAIN_PARENT_NOT_FOUND` (404)
- `DOMAIN_NAME_INVALID` (422)
- `DOMAIN_DESCRIPTION_INVALID` (422)
- `DOMAIN_NAME_CONFLICT` (409; extension member `conflicting_names` on transfer)
- `DOMAIN_CYCLE_INVALID` (422)
- `DOMAIN_DEPTH_EXCEEDED` (422; engineering guard `DOMAIN_MAX_DEPTH = 64`)
- `DOMAIN_IN_USE` (409; extension members `child_count`, `entity_count`, `channel_count`)
- `DOMAIN_ORDER_INVALID` (422)
- `DOMAIN_TRANSFER_INVALID` (422)

## 5. Management Audit

- `resource_type="domain"`, actions `create`, `update`, `delete`, `reorder`, `transfer` (`transfer` records target, flags, and moved counts in one event).
- Assignment actions on Entities and Channels: `entity.domain_assign` and `channel.domain_assign`.
