# refraq API Contracts: Console Navigation and Module Identity

## 1. Purpose

This document defines the **Management Console** navigation, module identities, dashboard and service health APIs. It distinguishes page routes from HTTP operations. It does not grant access to domain data or MCP tools.

Related boundaries:

- Shell behavior and registration: `docs/business-management-console.md`.
- Authentication and HTTP errors: `docs/api-contracts-auth.md` and `docs/conventions-errors.md`.
- Resource URLs: `docs/api-contracts-oauth.md`, `docs/api-contracts-entity-data.md`, `docs/api-contracts-metadata-mcp.md` and `docs/api-contracts-entity-mcp.md`.

## 2. Paths and Authorization

HTTP operations in this document use API-process paths. On the Console origin, prepend `/api` to those paths. A returned `route`, route pattern or dashboard `href` is a **page URL** and never takes that prefix.

| Operation | API process | Console origin |
| --- | --- | --- |
| Navigation | `GET /console/navigation` | `GET /api/console/navigation` |
| Module identities | `GET /console/module-identities` | `GET /api/console/module-identities` |
| Metadata tool catalog | `GET /mcp/metadata/catalog` | `GET /api/mcp/metadata/catalog` |
| Entity tool catalog | `GET /mcp/entity/catalog` | `GET /api/mcp/entity/catalog` |
| Entity discovery | `POST /data/v1/entities` | `POST /api/data/v1/entities` |

The two catalogs are HTTP reads, not MCP connections. The Console pages `/console/mcp/metadata` and `/console/mcp/entity` advertise `POST /mcp/metadata` and `POST /mcp/entity` respectively. Neither `/mcp` nor `/mcp/catalog` serves a compatibility route or redirect.

The **Entity Data API** uses `/api/data` as its OAuth resource and `/api/data/v1` for public operations. General HTTP APIs, including Console APIs and the two catalogs, use the `/api` resource.

Both endpoints in §§3 and 4 require an authenticated **User** (Session or **User PAT**) with `console:access`. They do not require a particular module's list permission. `/auth/me` does not include a navigation tree.

| Status | Condition |
| --- | --- |
| `401` | No valid authentication. |
| `403` | Authenticated caller lacks `console:access`. |

## 3. `GET /console/navigation`

Returns **Console Navigation** for the caller. The response has two arrays, `sections` and `utilities`. It has no `groups` field. All labels are translation keys, not display text.

### 3.1 Response Fields

| Object | Fields | Meaning |
| --- | --- | --- |
| Section | `id`, `label_key`, `workspaces` | Orders workspace links in the sidebar. `home` has `label_key: null`; other sections use `layout.section.<id>`. |
| Workspace | `id`, `label_key`, `icon`, `route`, `modules` | `label_key` is `layout.workspace.<id>`. The required `icon` belongs to the workspace. `route` equals `modules[0].route`. |
| Module or utility | `id`, `label_key`, `route` | The module id, its catalog label key and its `routes.list` page. No icon, action map or children. |

The backend walks the registered placements in order. It keeps a module when the caller satisfies `actions.list`: a single key must be held, and an array requires **any** member. It removes empty workspaces and then empty sections. A workspace's route is therefore the first **authorized** module's list route. Clients use this route for the sidebar link. When `modules` contains more than one item, clients render them in order as horizontal links at the top of the workspace. There is no separate workspace page, permission or sort field.

`utilities` uses the same list check independently of sections. It contains the global `mcp` link for every caller with `console:access`. With that permission alone `sections` is `[]`. `account` and `tokens` appear in neither array, even when the caller may manage personal tokens.

### 3.2 Example Response (`200`)

For `console:access`, `metadata:read`, `type_mapping:read` and `jobs:read`, Data Access opens Catalog rather than Sources, and Operations opens Schedules rather than a monitoring page:

```json
{
  "sections": [
    {
      "id": "data-products",
      "label_key": "layout.section.data-products",
      "workspaces": [
        {
          "id": "data-access",
          "label_key": "layout.workspace.data-access",
          "icon": "database",
          "route": "/console/catalog",
          "modules": [
            { "id": "catalog", "label_key": "catalog.title", "route": "/console/catalog" },
            { "id": "type-mappings", "label_key": "typeMappings.title", "route": "/console/type-mappings" }
          ]
        }
      ]
    },
    {
      "id": "governance-operations",
      "label_key": "layout.section.governance-operations",
      "workspaces": [
        {
          "id": "operations",
          "label_key": "layout.workspace.operations",
          "icon": "activity",
          "route": "/console/schedules",
          "modules": [
            { "id": "schedules", "label_key": "schedules.title", "route": "/console/schedules" },
            { "id": "jobs", "label_key": "jobs.title", "route": "/console/jobs" }
          ]
        }
      ]
    }
  ],
  "utilities": [
    { "id": "mcp", "label_key": "mcp.title", "route": "/console/mcp" }
  ]
}
```

## 4. `GET /console/module-identities`

Returns `200` with `{ "modules": [...] }`. Unlike navigation, this is the **complete**, unfiltered **Console Module Identity** catalog, including global utilities and identity-only entries. It describes page and action checks, not the caller's grants. It carries no section, workspace, placement or sort fields. Catalog order does not determine navigation order.

### 4.1 Identity Fields

| Field | Contract |
| --- | --- |
| `id`, `label_key` | Stable module id and translation key. |
| `icon` | Kebab-case Tabler module icon name or `null`. Independent of the workspace icon. |
| `routes` | `list`, `create`, `edit` and `show` are page patterns or `null`. `aliases` is an array of `{ "path", "action" }`, empty when none. An alias uses an existing action, not another navigation entry. |
| `actions` | `list` is required. `create`, `edit`, `delete`, `show` and `sample` are `null` when unsupported. A non-null requirement is one permission key or an array of alternatives, as in §3.1. |

An action need not own a page. For example, `catalog.sample` authorizes a control with `catalog:sample`. A null list route does not disable other routes: `account.show` opens `/console/account`, whereas `tokens` has no page. A visible list link is not a prerequisite for an independently authorized detail page: `metadata:read` permits `services.show` but not `services.list`.

### 4.2 Example Response (`200`, Excerpt)

```json
{
  "modules": [
    {
      "id": "sources",
      "label_key": "sources.title",
      "icon": "database",
      "routes": {
        "list": "/console/sources",
        "create": "/console/sources/new",
        "edit": "/console/sources/:id/edit",
        "show": "/console/sources/:id",
        "aliases": [
          { "path": "/console/sources/:id/structure-diffs", "action": "show" },
          { "path": "/console/sources/:id/structure-diffs/:diffId", "action": "show" }
        ]
      },
      "actions": {
        "list": ["sources:read", "sources:access_manage"],
        "create": "sources:write",
        "edit": "sources:write",
        "delete": "sources:write",
        "show": ["sources:read", "sources:access_manage"],
        "sample": null
      }
    },
    {
      "id": "mcp",
      "label_key": "mcp.title",
      "icon": "plug",
      "routes": {
        "list": "/console/mcp",
        "create": null,
        "edit": null,
        "show": "/console/mcp/metadata",
        "aliases": [{ "path": "/console/mcp/entity", "action": "show" }]
      },
      "actions": {
        "list": "console:access",
        "create": null,
        "edit": null,
        "delete": null,
        "show": "console:access",
        "sample": null
      }
    }
  ]
}
```

## 5. Registered Pages and Actions

Placement below identifies a workspace, `utilities` or `identity_only`; it is not a field on an identity. The section and workspace order is defined in `docs/business-management-console.md` §3.2. Page patterns use `:id` and other named parameters for one path segment each. `show` uses the list requirement unless specified otherwise. Actions without a page path are controls, not additional destinations.

| Module id | Placement | `icon` | `routes.list` | `actions.list` | Other page routes and actions |
| --- | --- | --- | --- | --- | --- |
| `dashboard` | `workbench` | `layout-dashboard` | `/console` | `dashboard:read` | None |
| `sources` | `data-access` | `database` | `/console/sources` | `sources:read` or `sources:access_manage` | `show` `/console/sources/:id` and the two `show` aliases in §4.2; `create` `/console/sources/new`, `edit` `/console/sources/:id/edit` and `delete` require `sources:write` |
| `catalog` | `data-access` | `table` | `/console/catalog` | `metadata:read` | `show` `/console/catalog/:id`; `edit` requires `metadata:write`; `sample` requires `catalog:sample` |
| `mirrors` | `data-access` | `database` | `/console/mirrors` | Any of `metadata:read`, `sources:write`, `settings:read`, `settings:write` | `show` requires `metadata:read` at `/console/mirrors/:id`; `list` aliases `/console/mirrors/diagnostics` and `/console/mirrors/inventory` redirect to `/console/mirrors` and keep the query string; `/console/mirrors/setup` remains Connection settings; `edit` and `delete` require `sources:write` |
| `type-mappings` | `data-access` | `arrows-exchange` | `/console/type-mappings` | `type_mapping:read` | `edit` on the list page requires `type_mapping:write` |
| `entities` | `business-entities` | `box` | `/console/entities` | `entity:read`, `entity:data_read`, `entity:access_manage`, `entity:access_manage_assigned` or `entity:membership_manage` | `show` `/console/entities/:id`; `create` `/console/entities/new` admits `entity:write` or `entity:create`; `edit` `/console/entities/:id/edit` and `delete` admit `entity:write` or `entity:write_assigned`. Create, edit, and delete still require the full combination or the per-Entity `management_capabilities` |
| `dictionaries` | `business-entities` | `book` | `/console/dictionaries` | `dictionary:read` | `show` `/console/dictionaries/:id`; `create` `/console/dictionaries/new`, `edit` `/console/dictionaries/:id/edit` and `delete` require `dictionary:write` |
| `channels` | `data-channels` | `route` | `/console/channels` | `channel:read` | `show` `/console/channels/:id` and alias `/console/channels/:id/runs/:jobId`; `create` `/console/channels/new`, `edit` `/console/channels/:id/edit` and `delete` require `channel:write` |
| `channel-variables` | `data-channels` | `variable` | `/console/channels/variables` | `channel:read` | `delete` requires `channel:write` |
| `domains` | `governance` | `stack-2` | `/console/domains` | `domain:read` | `show` `/console/domains/:id`; `create`, `edit` and `delete` require `domain:write` |
| `tags` | `governance` | `tag` | `/console/tags` | `tag:read` | `show` `/console/tags/:id`; `create` `/console/tags/new`, `edit` `/console/tags/:id/edit` and `delete` require `tag:write` |
| `entity-monitoring` | `operations` | `activity` | `/console/monitoring/entities` | `entity:read`, `entity:access_manage` or `entity:data_read` | `show` `/console/monitoring/entities/:id` |
| `channel-monitoring` | `operations` | `activity` | `/console/monitoring/channels` | `channel:read` | `show` `/console/monitoring/channels/:id` |
| `schedules` | `operations` | `clock` | `/console/schedules` | `jobs:read` | `show` `/console/sources/:id/schedules`; `edit` on the list page and `delete` require `jobs:run` |
| `jobs` | `operations` | `list-check` | `/console/jobs` | `jobs:read` | None |
| `http-accounts` | `integrations` | `world` | `/console/http-accounts` | `http_account:read` | `show` `/console/http-accounts/:id`; `create` `/console/http-accounts/new`, `edit` `/console/http-accounts/:id/edit` and `delete` require `http_account:write` |
| `webhooks` | `integrations` | `webhook` | `/console/webhooks` | `webhook:read` | `show` `/console/webhooks/:id`; `create` `/console/webhooks/new`, `edit` `/console/webhooks/:id/edit` and `delete` require `webhook:write` |
| `email-accounts` | `integrations` | `mail` | `/console/email-accounts` | `email_account:read` | `show` `/console/email-accounts/:id`; `create` `/console/email-accounts/new`, `edit` `/console/email-accounts/:id/edit` and `delete` require `email_account:write` |
| `inbound-credentials` | `integrations` | `lock` | `/console/inbound-credentials` | `inbound_credential:read` | `show` `/console/inbound-credentials/:id`; `create` `/console/inbound-credentials/new`, `edit` `/console/inbound-credentials/:id/edit` and `delete` require `inbound_credential:write` |
| `model-services` | `integrations` | `brain` | `/console/model-services` | `model_services:read` | `create` and `edit` on the list page and `delete` require `model_services:write` |
| `users` | `identity` | `users` | `/console/users` | `users:read` | `show` `/console/users/:id`; `create` `/console/users/new`, `edit` and `delete` require `users:write` |
| `user-groups` | `identity` | `users-group` | `/console/user-groups` | `users:read` | `show` `/console/user-groups/:id`; `create`, `edit` and `delete` require `users:write` |
| `roles` | `identity` | `shield-lock` | `/console/roles` | `roles:read` | `create` `/console/roles/new`, `edit` `/console/roles/:id` and `delete` require `roles:write` |
| `subject-attributes` | `identity` | `id-badge` | `/console/subject-attributes` | `users:read` | `create`, `edit` and `delete` require `users:write` |
| `identity-providers` | `identity` | `plug` | `/console/identity-providers` | `identity_providers:read` | `show` `/console/identity-providers/:id`; `create` `/console/identity-providers/new`, `edit` `/console/identity-providers/:id/edit` and `delete` require `identity_providers:write` |
| `oauth-clients` | `identity` | `key` | `/console/oauth-clients` | `oauth_client:read` | `show` `/console/oauth-clients/:id`; `create` `/console/oauth-clients/new`, `edit` `/console/oauth-clients/:id/edit` and `delete` require `oauth_client:write` |
| `settings` | `platform` | `settings` | `/console/settings` | `settings:read` | `list` alias `/console/settings/notification-channel`; `edit` requires `settings:write` |
| `branding` | `platform` | `palette` | `/console/branding` | `branding:read` | `edit` requires `branding:write` |
| `host` | `platform` | `chart-bar` | `/console/host` | `host:read` | None |
| `services` | `platform` | `activity` | `/console/services` | `host:read` | `show` `/console/services/metadata` requires `metadata:read` or `host:read` |
| `mcp` | `utilities` | `plug` | `/console/mcp` | `console:access` | `show` `/console/mcp/metadata` and alias `/console/mcp/entity` |
| `account` | `identity_only` | `user-circle` | `null` | `console:access` | `show` `/console/account` |
| `tokens` | `identity_only` | `key` | `null` | `tokens:read` | Embedded in Account Center; `create`, `edit` and `delete` require `tokens:write` |

Static pages take precedence over parameterized routes. `/console/channels/variables` selects `channel-variables.list`, not `channels.show` with `id=variables`. A shared list and edit URL opens under `list`; editing still requires the edit action. A Source structure-diff alias uses `sources.show` for page access, while the HTTP read requires `metadata:read` on the Source (`docs/api-contracts-metadata.md` §3.1).

## 6. Console Home Dashboard

Purpose: persist and serve each authenticated User's 12-column free-grid home layout and cross-module attention signals, cropped by effective permissions.

- Requires: authenticated User (Session or User PAT), `console:access`, and `dashboard:read`.
- Supported window `kind` catalog (15 kinds):
  - `entity_serving_health` (single instance; `entity:read | entity:access_manage | entity:data_read`; config `{ "window": "1h" | "24h" }`)
  - `metadata_mcp_health` (single instance; `metadata:read | host:read`; config `{ "window"?: "1h" | "24h" }`; links to `/console/services/metadata`)
  - `source_collection_health` (multi-instance; `sources:read | sources:access_manage | metadata:read`; config `{ "source_id"?: string }`)
  - `attention_signals` (single instance; `dashboard:read`)
  - `recent_records` (single instance; `dashboard:read`)
  - `biz_entity_data` (multi-instance; `entity:data_read`; config `{ "entity_id"?: string, "title"?: string, "mode"?: "stat" | "table" | "stat_and_table", "columns"?: string[], "where"?: object[], "order_by"?: object, "limit"?: number }`)
  - `biz_entity_changes` (multi-instance; `entity:data_read`; config `{ "entity_id"?: string, "change_kind"?: "insert" | "update" | "delete" }`)
  - `biz_channels_overview` (multi-instance; `channel:read`; config `{ "domain_id"?: string, "window"?: "24h" | "7d" | "30d" }`; omitted `window` is `30d`. That window changes history totals and the trend. The badge follows current Channel Monitoring status, `docs/business-channel-monitoring.md`)
  - `biz_channel_watch` (multi-instance; `channel:read`; config `{ "channel_id"?: string }`; the window reads the last 24 hours)
  - `biz_domain_landscape` (single instance; `domain:read | entity:read`)
  - `ops_jobs_schedules` (multi-instance; `jobs:read`; config `{ "kind"?: string }`)
  - `ops_mirror_replication` (multi-instance; `metadata:read`; config `{ "source_id"?: string, "window"?: "1h" | "6h" | "24h" }`)
  - `ops_host_vitals` (single instance; `host:read`; config `{ "range"?: "hour" | "day" }`)
  - `ops_service_health` (single instance; `host:read`; config `{ "window"?: "1h" | "24h" }`)
  - `admin_governance_feed` (multi-instance; `users:read | audit:read`; config `{ "resource_type"?: string }`)
- `GET /console/dashboard` returns `{ "is_customized": boolean, "schema_version": 1, "updated_at": Instant | null, "items": LayoutItem[], "catalog": WindowSpec[] }`. Each `LayoutItem` has `{ "id", "kind", "x", "y", "w", "h", "config" }`. Saved items whose `kind` is no longer permitted for the caller are filtered out of the response without mutating the stored record.
- `PUT /console/dashboard` accepts `{ "schema_version": 1, "items": LayoutItem[] }`. Validates at most 24 items, permitted `kind`, single-instance uniqueness, `0 <= x < 12`, `min_w <= w <= 12 - x`, `0 <= y` and `y + h <= 192` (`24 * 8` max rows), `min_h <= h <= max_h`, pairwise non-overlap, and per-kind `config`. Forbidden `kind` returns `403` `AUTH_FORBIDDEN`; invalid geometry or config returns `422` `DASHBOARD_LAYOUT_INVALID`. Persists and emits audit event `dashboard.update`.
- `DELETE /console/dashboard` removes the caller's custom layout, emits audit event `dashboard.reset`, and returns the synthesized default layout (`is_customized: false`).
- `GET /console/dashboard/signals` returns `{ "total": number, "items": SignalItem[] }` (up to 20 prioritized operational/governance signals across domains the caller is permitted to read). A Data Channel item uses the Channel Monitoring pillar `reason_code` as `code` and links to `/console/monitoring/channels/{channel_id}`. Entity monitoring details use `/console/monitoring/entities/{entity_id}`. Domain readers run concurrently under a 10-second per-request deadline: a reader that raises is reported as one warning item with `code` `SIGNAL_PROVIDER_FAILED`, and a reader that does not finish within the deadline is reported as one warning item with `code` `SIGNAL_PROVIDER_TIMEOUT`, without dropping the other readers' items.

## 7. Service Health

Requires `host:read`.

- `GET /console/service-health?window=1h|24h`: returns `prometheus_available`, per-process (`api`, `mcp`, `entity_mcp`) `up`, `loop_lag_seconds`, `request_rate_rps`, `error_rate`, `p95_seconds`, `event_count`, per-process trend series, `top_codes`, and `top_targets`.
- `GET /console/service-events`: Offset Page (`limit`, `offset`) filtered by `process`, `surface`, `target`, `code`, `request_id`, `since`, `until`.
- `GET /console/service-events/{request_id}`: returns matching **Service Event** rows plus correlated `entity_access_logs` rows for that `request_id`.

## 8. Non-Goals

- A second navigation permission, client-defined workspace defaults or runtime menu editing.
- Deriving API authorization from a page URL, a visible link or an unfiltered module identity.
