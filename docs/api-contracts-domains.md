# refraq API Contracts: Business Domains

## 1. Purpose

This document defines the HTTP endpoints for Business Domains, the domain tree with caller-scoped counts, Domain Panorama, and domain assignment on Business Entities and Data Channels.

Related boundaries:

- Business rules: `docs/business-domains.md`
- Entities HTTP: `docs/api-contracts-entity.md`
- Data Channels HTTP: `docs/api-contracts-data-channel.md`
- Tags HTTP: `docs/api-contracts-tags.md`

## 2. Endpoints

### 2.1 `GET /domains/tree`

Permissions: any of `domain:read`, `entity:read`, `channel:read`.

Returns `{ domains, uncategorized_entity_count, uncategorized_channel_count }`, where each node includes `id`, `name`, `description`, `parent_id`, `sort_order`, `depth`, `path`, `direct_entity_count`, `direct_channel_count`, `entity_count` (subtree), `channel_count` (subtree), and `children`.

### 2.2 `POST /domains`, `GET /domains/{domain_id}`, `PATCH /domains/{domain_id}`, `DELETE /domains/{domain_id}`

- `POST /domains` (`domain:write`): creates a domain (`name`, optional `description`, `parent_id`, `sort_order`). Returns 201 `{ domain }`.
- `GET /domains/{domain_id}` (`domain:read`): returns `{ domain }`.
- `PATCH /domains/{domain_id}` (`domain:write`): updates `name`, `description`, `parent_id`, or `sort_order`. Validates depth and cycles.
- `DELETE /domains/{domain_id}` (`domain:write`): returns 204 when unused, or 409 `DOMAIN_IN_USE` when children or assigned records exist.

### 2.3 `GET /domains/{domain_id}/panorama`

Permissions: `domain:read`. Query parameter: `include_subdomains` (boolean, default `true`).

Returns `{ domain, path, subdomains, entities, channels, edges, entity_references, channel_calls }`:

- `domain`: the requested `DomainOut`.
- `path`: ordered `{ id, name }` breadcrumbs from root to the requested domain.
- `subdomains`: flat list of descendant `DomainOut` records in depth-first order (siblings ordered by `sort_order`, `name`, `id`), or `[]` when `include_subdomains` is `false`.
- `entities[]`: in-scope visible entities followed by one-hop outside visible entities (sorted by `name`, `id`); each includes `in_domain` and `domain: { id, name } | null`.
- `channels[]`: in-scope channels, cross-domain channels linked via `channel_entity_refs`, and call-only one-hop outside channels (sorted by `name`, `id`); each includes `in_domain` and `domain: { id, name } | null`.
- `edges[]`: `{ channel_id, entity_id, role: "write" | "read" }` from `channel_entity_refs` whose channel and entity are both in this response. A one-hop neighbor may be an end. An entity or channel that is not already included is not added to satisfy an edge.
- `entity_references[]`: `{ entity_id, attribute_name, attribute_display_name, target_entity_id }` from current-version `reference` attributes, filtered by entity and attribute visibility, sorted by `(entity_id, attribute_name)`.
- `channel_calls[]`: `{ channel_id, target_channel_id }` from `action.call_channel` nodes on each channel's effective graph, sorted by `(channel_id, target_channel_id)`.

### 2.4 Entity & Channel Facets, Filters, and Domain Assignment

- `GET /entities` supports `domain_id`, `include_subdomains` (default `true`), `uncategorized`, `untagged`, `tag_match` (`any` | `all`), `publish_status`, and `sort` (`created_desc` | `updated_desc` | `name_asc`).
- `GET /entities/facets` (`entity:read`) returns `{ total, by_status, by_publish_status, by_domain, uncategorized_count, untagged_count, top_tags }`.
- `PUT /entities/{entity_id}/domain` and `POST /entities/domain` (`entity:write`) assign or clear `domain_id`.
- `GET /channels` supports `domain_id`, `include_subdomains` (default `true`), `uncategorized`, `untagged`, `tag_match` (`any` | `all`), `trigger_type`, `health` (`failing` | `never_published` | `draft_ahead`), `entity_id`, and `sort` (`updated_desc` | `created_desc` | `name_asc`).
- `GET /channels/facets` (`channel:read`) returns `{ total, by_state, by_trigger, by_domain, uncategorized_count, untagged_count, top_tags }`.
- `PUT /channels/{channel_id}/domain` and `POST /channels/domain` (`channel:write`) assign or clear `domain_id`.

## 3. Problem Codes

- `DOMAIN_NOT_FOUND` (404)
- `DOMAIN_PARENT_NOT_FOUND` (404)
- `DOMAIN_NAME_INVALID` (422)
- `DOMAIN_DESCRIPTION_INVALID` (422)
- `DOMAIN_NAME_CONFLICT` (409)
- `DOMAIN_CYCLE_INVALID` (422)
- `DOMAIN_DEPTH_EXCEEDED` (422)
- `DOMAIN_IN_USE` (409; extension members `child_count`, `entity_count`, `channel_count`)
