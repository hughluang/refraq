# refraq Business Rules: Business Domains

## 1. Scope

This document defines **Business Domain** hierarchy rules, single-ownership assignment on **Business Entity** and **Data Channel**, **Domain Transfer**, **Domain Relations**, cross-domain couplings, **Domain Landscape**, the `/console/domains` **Console Module**, authorization, and audit events.

Related boundaries:

- HTTP: `docs/api-contracts-domains.md`
- Tags: `docs/business-tags.md`
- Business Entity: `docs/business-entity.md`
- Data Channel: `docs/business-data-channel.md`
- Console shell and module registration: `docs/business-management-console.md`
- Terminology: `docs/glossary.md`

## 2. Narrative and Principles

A **Business Domain** is an architecture boundary container (`dom_` plus 12 lowercase hex characters) used to organize mutually cross-dependent **Business Entity** and **Data Channel** assets by business ownership and to show where boundaries couple.

- **Containment, not flow**: Entities and Channels live in a domain; they do not flow through it. There is no pipeline, swimlane, or `channel -> domain -> entity` model.
- **No necessary relationship between Entities and Channels**: An Entity can exist without a Channel (serving via **Entity Data API**, **Entity MCP endpoint**, or **Entity Reference**s, including self-references). A Channel can touch no Entity (for example an inbound hook to HTTP, a scheduled SQL query to email, or a **Sub Data Channel** library), touch many Entities, or read and write the same Entity. The dependency graph is a general directed graph that may contain cycles.
- **Not a permission boundary**: Moving an asset between domains changes no User's access. A domain has no owner, steward, status, lifecycle, icon, color, or code.
- **Always in effect**: A domain exists and is in effect upon creation. Empty domains and entity-only domains are normal. There is no `blueprint`, `active`, or `archived` state, and nothing may be inferred from a domain's name.
- **Orthogonal to Tags**: Domain answers which part of the business owns an asset (at most one, hierarchical). **Tag** answers which cross-cutting properties an asset has (many, flat).

## 3. Hierarchy and Invariants

A Business Domain is stored as an adjacency list (`parent_id` self-referencing FK) with:

- `name` and case-normalized `name_key` (enforced via `NicknameCasePreserved` / `NicknameCaseMapped`), display form up to 64 characters
- optional `description` (trimmed, up to 2000 characters, no control characters; empty string becomes `null`)
- optional `parent_id` (no materialized path and no `code` column)
- integer `sort_order` (default `0`)

Invariants:

1. **No business depth limit**: Users may nest domains as deep as needed, and any node (leaf or non-leaf) may own assets directly. `DOMAIN_MAX_DEPTH = 64` is an engineering guard only; exceeding it fails with `DOMAIN_DEPTH_EXCEEDED` (422). Store and use-case traversals are iterative.
2. **Acyclic**: Reparenting a domain to itself or any descendant fails with `DOMAIN_CYCLE_INVALID` (422).
3. **Sibling uniqueness**: `name_key` is unique among siblings sharing the same `parent_id` (including root-level `parent_id IS NULL`). The same name is allowed under different parents. Duplicates fail with `DOMAIN_NAME_CONFLICT` (409).
4. **Sibling order**: Siblings are ordered by `(sort_order, name_key, id)`. A newly created or reparented domain is appended after its last sibling. `sort_order` is not accepted on create or patch; explicit reordering rewrites `sort_order` for all current children of `parent_id`.
5. **Safe delete**: A domain with child domains or assigned Business Entities or Data Channels cannot be deleted (`DOMAIN_IN_USE`, 409).
6. **Serialized topology writes**: Every topology write (create, reparent, reorder, delete, transfer) acquires a transaction-level PostgreSQL advisory lock (or an in-process lock in the memory store) before validating, preventing concurrent-reparent cycles and check-then-act delete races.

## 4. Single-Ownership Assignment

Only **Business Entity** and **Data Channel** (including **Sub Data Channel**) records are assignable to a Business Domain. Each has a nullable native `domain_id` foreign key (`ON DELETE RESTRICT`). Unassigned records (`domain_id IS NULL`) belong to **Uncategorized**.

- Assigning or unassigning a domain (`PUT /entities/{id}/domain`, `POST /entities/domain`, `PUT /channels/{id}/domain`, `POST /channels/domain`) requires definition management on every target Entity (`docs/business-entity.md` §6) or `channel:write` respectively. A bulk Entity assignment that includes an Entity the caller cannot manage is refused as a whole.
- Changing a record's domain does not bump its definition `draft_revision` or trigger version publishing, and remains available while a Data Channel has an active run.
- Domain names are not part of Business Entity semantic search text (`docs/business-entity.md` §8), so renaming or moving a domain takes effect immediately without re-embedding.

## 5. Domain Transfer

**Domain Transfer** (`POST /domains/{id}/transfer`) moves direct contents of a source domain to a target domain or **Uncategorized** in a single transaction (all-or-nothing):

- Moves only what the source owns directly: direct child domains (each keeping its own subtree and assets), direct Entities, and direct Channels.
- `target_domain_id: null` means **Uncategorized** for assets and root level (`parent_id: null`) for moved subdomains.
- Any moved child domain whose `name_key` already exists among the target's children rejects the whole request with `DOMAIN_NAME_CONFLICT` (409) and extension member `conflicting_names`. Nothing is merged or renamed.
- `target_domain_id` equal to the source, or inside the source's subtree while `move_subdomains` is true, fails with `DOMAIN_CYCLE_INVALID` (422). The engineering depth guard (`DOMAIN_DEPTH_EXCEEDED`, 422) applies.
- A request that selects nothing to move (`move_subdomains`, `move_entities`, `move_channels` all false) and does not set `delete_source: true` fails with `DOMAIN_TRANSFER_INVALID` (422).
- `delete_source: true` deletes the source after the moves; if any child domain or asset still remains in the source, the whole request fails with `DOMAIN_IN_USE` (409).

## 6. Domain Relations and Couplings

**Domain Relations** (`GET /domains/{id}/relations`) answers two questions: inside this domain (optionally including its descendants), what depends on what, and where does this domain couple to other domains.

- **Edges**:
  - `entity_references`: current-version `reference` attributes between Business Entities.
  - `edges`: `read` and `write` relationships between Data Channels and Business Entities. Explicit node ids and entity-database SQL relation names are resolved to entities that exist now.
  - `channel_calls`: `action.call_channel` relationships between Data Channels from `channel_call_refs` (error-channel settings are not calls).
- **Effective scope for channel projections**: A channel's published projection rows are used when the channel has a published version; otherwise its draft projection rows are used. A channel never appears because of a row that this rule does not select.
- **Nodes**: Includes every in-scope node that has at least one returned edge (or all in-scope nodes when `include_isolated=true`) plus every out-of-scope end of a returned edge. Isolated counts are always returned.

Cross-domain **Couplings** (`GET /domains/couplings`) returns directed counts (`entity_reference_count`, `channel_read_count`, `channel_write_count`, `channel_call_count`) for each ordered pair of distinct owning domains (`source_domain_id != target_domain_id`), using each asset's own `domain_id` and excluding Uncategorized ends. Rolling pairs up to ancestor domains is performed by the client using the domain tree.

## 7. Authorization

- `domain:read` allows reading domain records, relations, couplings, and the landscape. It controls **Console Navigation** visibility for `/console/domains`.
- `domain:write`: create, update, reorder, transfer, and delete domains. Domain Transfer is site-wide domain governance and may move Entities the caller cannot otherwise manage. Transfer does not change any Entity Membership. Role configuration and the transfer confirmation state that effect.
- Read endpoints (`GET /domains/tree`, `GET /domains/{id}`, `GET /domains/{id}/relations`, `GET /domains/couplings`, `GET /domains/landscape`) accept any of `domain:read`, `entity:read`, or `channel:read`. Returned content is cut to what the caller may see.
  - Entity counts, nodes, and Entity-side edges require `entity:read` and follow definition visibility (`docs/business-entity-access.md` §12). Membership-assignment summaries do not widen this range.
  - Channel counts, nodes, and Channel-side edges require `channel:read`.
  - Edges require both ends to be visible to the caller. Domain Relations also requires at least one end in the requested scope.
- Assigning one or many Entities or Channels requires definition management on every target Entity, or `channel:write`.
- Elsewhere in the Console, a User without `domain:read` sees domain names as plain text, never as a link to `/console/domains`.

## 8. Management Console

The Business Domains module (`domains`) precedes Tags (`tags`) in the Asset governance workspace (`governance`) under Governance & operations (`governance-operations`). It has only `list` (`/console/domains`) and `show` (`/console/domains/:id`) routes, both requiring `domain:read`. There are no `/console/domains/new` or `/console/domains/:id/edit` routes; all domain mutations use in-place dialogs.

- **Navigation**. Overview, Uncategorized (`?view=uncategorized`), and individual domains share a persistent Domain Landscape. A searchable tree selects the scope. Below 64rem of workspace width the tree opens in a drawer. The header offers top-level creation. A shared menu on each tree row and on the selected domain groups subdomain creation and editing, reparenting and sibling ordering, content transfer, and deletion.
- **Asset inspection**. Selecting an asset from search or the map expands its owner in the tree, navigates to the owner with `?asset=<id>`, and shows the asset and its immediate neighbors. Closing the inspector keeps that scope. Single reassignment follows the asset to its new owner. Browser history restores the scope and selected asset.
- **Asset management**. The selected domain or Uncategorized opens a drawer with the permitted Entity and Channel tabs. The drawer accepts `?tab=entities` and `?tab=channels`. Legacy `?tab=relations` shows the map. Domain lists include descendants by default and show ownership paths. Operators can move existing assets into a domain or change the domain of selected assets, including unassigning them. Bulk changes refresh the source scope. Asset operations use the permissions in section 7.
- **Domain operations**. Reparenting moves the domain intact. Content transfer requires an explicit destination and categories, with source deletion off by default. Confirmation explains the destination, all selected categories, and effects on hidden assets and child domains. Ordinary deletion is restricted to empty domains.

### 8.1 Domain Landscape

The landscape shows every visible **Business Entity** with status **In service** or **Not in service** and every visible **Data Channel**, including draft and inactive Channels. It includes isolated assets and assets in **Uncategorized**. References use current Entity versions and visible attributes. Each Channel uses its published dependency projections when it has a published version and its draft projections otherwise.

- The canvas groups assets by domain hierarchy with space for a parent's direct assets and for its subdomains. Root domains use distinct hues. Descendants use the root hue at a darker shade for each level, with the same shade at the same depth. Region boundaries blend into adjacent regions. Each root title sits at its region's area centroid, and subdomain titles appear as their regions grow on screen. A subtree without visible assets appears only in the domain tree. An edge whose ends share a root domain uses that root's ink, including edges inside its subdomains and edges that stay inside Uncategorized. An edge that joins two root groups uses a lighter neutral stroke so it is not read as either group's color.
- The map projects API edges into data flow. Reads point from Entity to Channel, writes from Channel to Entity, references from referenced Entity to referencing Entity, and calls from caller to sub-channel. Reference direction describes the source of a business key without implying synchronization. The call edge represents invocation input and does not include a return edge. The API retains the actor and target defined in the contract. Several visible reference attributes from one Entity to the same Entity target form one edge. Read and write are separate edges. A self-reference counts once. Relation kinds share one solid curve; root membership sets the stroke. Clicking a relation does not focus it. Node size follows dependency centrality: inbound edges weigh more than outbound edges. A self-reference counts once toward that size and does not inflate a bridge asset.
- Each asset also carries a readiness status, and seven-day activity readings are loaded separately and overlaid onto the graph without delaying the initial structure view or changing which edges are returned. An Entity is `serving` when it has a serving head and `not_serving` otherwise. A Channel is `draft` when it has no published version, `active` when that version is published and the channel is active, and `inactive` when a published version exists but the channel is inactive. `calls_7d` counts Entity access-log calls on an hour-aligned seven-day window (completed hourly buckets starting at or after the seven-day cutoff plus unrolled rows). `row_estimate` is the latest daily row estimate from the last 30 days, or absent when none exists. `runs_7d` counts succeeded and failed published Channel runs in the last seven days, including sub-channel and error triggers. `rows_written_7d` sums inserted, updated, and deleted rows on those published runs. Draft runs are excluded. Channels report `calls_7d` as 0 and no row estimate. Entities report `runs_7d` and `rows_written_7d` as 0.
- Users can pan, zoom, and search by asset name. Overview shows domain regions and titles. Choosing a tree entry or clicking a region focuses that scope and its descendants in the same layout, dims unrelated content, and preserves direct cross-domain connections. Labels appear as space permits and on hover or selection. A lens switches the same layout among lineage, seven-day heat, and data volume without moving nodes. Heat and volume dim assets with no activity in that lens. A filter can keep one edge kind, or keep hot, cold, isolated, or unready assets. Focusing an asset shows its direct upstream supply and downstream consumption. Viewport resizing preserves layout coordinates. Entities and Channels use different shapes. The reset control and the 0 key fit the current scope. Overview restores the full map.

## 9. Management Audit

Persist a **Management Audit Event** with `resource_type="domain"` for actions `create`, `update`, `delete`, `reorder`, and `transfer`. A transfer persists one `domain` / `transfer` event recording the target, flags, and moved counts, with no per-asset events. Per-asset and bulk assignments persist `entity.domain_assign` and `channel.domain_assign`.

## 10. Non-Goals

1. Assigning **Source**s, **Catalog Object**s, **Dictionary** records, **Tag**s, **User**s, or **Role**s to a Business Domain.
2. Using Business Domains as a permission boundary or **Entity Access Control** scope.
3. Storing an owner, steward, status, lifecycle state (`blueprint`, `active`, `archived`), icon, color, or `code` on a Business Domain.
4. Modeling pipelines, swimlanes, or `channel -> domain -> entity` flow semantics.
5. Domain write tools on any MCP endpoint, or including domain names in Entity semantic search embeddings.

## 11. References

- `docs/api-contracts-domains.md`
- `docs/business-entity.md`
- `docs/business-data-channel.md`
- `docs/business-entity-access.md`
- `docs/business-management-console.md`
- `docs/glossary.md`
