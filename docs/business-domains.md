# refraq Business Rules: Business Domains

## 1. Scope

This document defines **Business Domain** hierarchy rules, single-ownership assignment on **Business Entity** and **Data Channel**, the `/console/domains` **Console Module**, **Domain Panorama**, authorization, and audit events.

Related boundaries:

- HTTP: `docs/api-contracts-domains.md`
- Tags: `docs/business-tags.md`
- Business Entity: `docs/business-entity.md`
- Data Channel: `docs/business-data-channel.md`
- Terminology: `docs/glossary.md`

## 2. Hierarchy and Invariants

A **Business Domain** is an organizational tree node (`dom_` plus 12 lowercase hex characters) with:

- `name` and case-normalized `name_key` (enforced via `NicknameCasePreserved` / `NicknameCaseMapped`)
- optional `description` (trimmed, up to 200 characters, no control characters)
- optional `parent_id` (self-referencing FK)
- integer `sort_order` (default `0`)

Invariants:

1. **Maximum depth**: `DOMAIN_MAX_DEPTH = 3`. Creating or reparenting a domain such that its subtree exceeds depth 3 fails with `DOMAIN_DEPTH_EXCEEDED` (422).
2. **Acyclic**: Reparenting a domain to itself or any descendant fails with `DOMAIN_CYCLE_INVALID` (422).
3. **Sibling uniqueness**: `name_key` is unique among siblings sharing the same `parent_id` (including root-level `parent_id IS NULL`). Duplicates fail with `DOMAIN_NAME_CONFLICT` (409).
4. **Safe delete**: A domain with child domains or assigned Business Entities or Data Channels cannot be deleted (`DOMAIN_IN_USE`, 409).

## 3. Single-Ownership Assignment

Each **Business Entity** and **Data Channel** has a nullable native `domain_id` foreign key (`ON DELETE RESTRICT`). Unassigned records (`domain_id IS NULL`) appear in the **Uncategorized** inbox.

- Assigning or unassigning a domain (`PUT /entities/{id}/domain`, `POST /entities/domain`, `PUT /channels/{id}/domain`, `POST /channels/domain`) requires `entity:write` or `channel:write` respectively.
- Changing a record's domain does not bump its definition `draft_revision` or trigger version publishing, and remains available while a Data Channel has an active run.
- Every domain CRUD and assignment action persists a Management Audit Event.

## 4. Authorization and Panorama Visibility

- `domain:read`: read domain records and `/domains/{domain_id}/panorama`.
- `domain:write`: create, update, and delete domains.
- `GET /domains/tree` is accessible to callers holding any of `domain:read`, `entity:read`, or `channel:read`, returning counts scoped to the caller's visible Entities (§12 visibility) and Channels.
- `GET /domains/{domain_id}/panorama` requires `domain:read` and returns descendant `subdomains` (`[]` when `include_subdomains` is `false`), in-domain Entities (filtered by `entity:read` and §12 visibility) plus one-hop outside Entities connected via current-version `entity_references` (filtered by entity and attribute visibility), in-domain Channels plus cross-domain Channels linked via `channel_entity_refs` and one-hop outside Channels connected via `channel_calls` (calls only, not error-channel settings; when `channel:read` is held), and `{ channel_id, entity_id, role }` edges between channels and entities that are both in the response.
