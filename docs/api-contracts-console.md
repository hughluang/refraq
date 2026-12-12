# refraq API Contracts: Console Navigation and Module Identity

## 1. Purpose

This document defines the Management Console navigation and module-identity APIs backed by the code-seeded **Console Module** catalog.

Transport rules match `docs/api-contracts-auth.md` §2.

Related business rules: `docs/business-management-console.md`.

## 2. Concepts

- **Console Module catalog**: fixed seed in backend code (ids, groups, routes, actions → permissions, i18n keys, optional `icon`). Not writable at runtime.
- **Console Navigation**: catalog entries the current User may see, grouped, already filtered by `actions.list` Permission.
- **Console Module Identity**: unfiltered UX identity for every seeded module including Foundation, metadata-group, and operations-group modules (primary routes + optional `route_aliases` + action → permission). Used by the SPA for Refine wiring and page/feature ACL; not a second registration surface.
- Labels are **i18n keys**; the frontend translates them.
- Nav visibility permission is `actions.list` (no separate `nav_permission` field).

## 3. `GET /console/navigation`

Purpose: return grouped side-nav entries for the current session.

- Requires: authenticated User (Session or User PAT) and `console:access`
- Does **not** require per-module permissions to call the endpoint; missing module permissions simply omit those modules (and empty groups)

### Response: `200`

```json
{
  "groups": [
    {
      "id": "workbench",
      "label_key": "layout.navGroup.workbench",
      "modules": [
        {
          "id": "dashboard",
          "label_key": "layout.nav.home",
          "route": "/console"
        },
        {
          "id": "mcp",
          "label_key": "mcp.title",
          "route": "/console/mcp"
        }
      ]
    },
    {
      "id": "admin",
      "label_key": "layout.navGroup.admin",
      "modules": [
        {
          "id": "users",
          "label_key": "users.title",
          "route": "/console/users"
        },
        {
          "id": "identity-providers",
          "label_key": "identityProviders.title",
          "route": "/console/identity-providers"
        },
        {
          "id": "roles",
          "label_key": "roles.title",
          "route": "/console/roles"
        }
      ]
    },
    {
      "id": "settings",
      "label_key": "layout.navGroup.settings",
      "modules": [
        {
          "id": "settings",
          "label_key": "settings.title",
          "route": "/console/settings"
        }
      ]
    }
  ]
}
```

Rules:

- Groups with zero visible modules are omitted
- Module order and group order follow the seed catalog
- Each module `route` is `routes.list` from the seed
- Modules with `routes.list` null (for example `tokens`, `account`, identity-only / embedded surfaces) are omitted from navigation even when the caller has `actions.list`; they remain in module-identities for ACL
- `/auth/me` does not include the navigation tree
- **Account Center** (`/console/account`) is identity-only in module-identities (`account`); see `docs/business-account.md`

### Errors

| Status | Condition |
| --- | --- |
| `401` | No valid authentication (Session or User PAT) |
| `403` | Authenticated but lacking `console:access` |

## 4. `GET /console/module-identities`

Purpose: return the full seeded Console Module Identity catalog (Foundation, metadata-group, and operations-group modules) for SPA routing and UX ACL.

- Requires: authenticated User (Session or User PAT) and `console:access`
- **Not** filtered by per-module permissions (contrast with navigation)
- Does **not** include group or sort fields (those remain navigation-only)
- `actions.sample` is a non-route UX action (Catalog Sample). Only `catalog` maps it to `catalog:sample`; other modules return `null`.
- Each module `routes` object includes primary slots (`list`, `create`, `edit`, `show`) and an `aliases` array (empty when none). Each alias is `{ "path": "...", "action": "..." }` for exact deep-link matching when primary slots are full.
- `icon` is optional. It is a Tabler icon name in kebab-case: the `@tabler/icons` name without the `Icon` prefix (`users`, `shield-lock`). The seed is the only authoring place. A module with no icon returns JSON `null`. `GET /console/navigation` does not include `icon`.

### Response: `200`

```json
{
  "modules": [
    {
      "id": "dashboard",
      "label_key": "layout.nav.home",
      "icon": "layout-dashboard",
      "routes": { "list": "/console", "create": null, "edit": null, "show": null, "aliases": [] },
      "actions": {
        "list": "dashboard:read",
        "create": null,
        "edit": null,
        "delete": null,
        "show": null,
        "sample": null
      }
    },
    {
      "id": "users",
      "label_key": "users.title",
      "icon": "users",
      "routes": {
        "list": "/console/users",
        "create": "/console/users/new",
        "edit": null,
        "show": null,
        "aliases": []
      },
      "actions": {
        "list": "users:read",
        "create": "users:write",
        "edit": "users:write",
        "delete": "users:write",
        "show": null
      }
    },
    {
      "id": "roles",
      "label_key": "roles.title",
      "icon": "shield-lock",
      "routes": {
        "list": "/console/roles",
        "create": "/console/roles/new",
        "edit": "/console/roles/:id",
        "show": null,
        "aliases": []
      },
      "actions": {
        "list": "roles:read",
        "create": "roles:write",
        "edit": "roles:write",
        "delete": "roles:write",
        "show": null
      }
    },
    {
      "id": "catalog",
      "label_key": "catalog.title",
      "icon": "table",
      "routes": {
        "list": "/console/catalog",
        "create": null,
        "edit": null,
        "show": "/console/catalog/:id"
      },
      "actions": {
        "list": "metadata:read",
        "create": null,
        "edit": "metadata:write",
        "delete": null,
        "show": "metadata:read",
        "sample": "catalog:sample"
      }
    },
    {
      "id": "settings",
      "label_key": "settings.title",
      "icon": "settings",
      "routes": { "list": "/console/settings", "create": null, "edit": null, "show": null },
      "actions": {
        "list": "settings:read",
        "create": null,
        "edit": "settings:write",
        "delete": null,
        "show": null
      }
    }
  ]
}
```

### Errors

| Status | Condition |
| --- | --- |
| `401` | No valid authentication (Session or User PAT) |
| `403` | Authenticated but lacking `console:access` |

## 5. Seed Catalog

| Module id | Group | `icon` | `routes.list` | `actions.list` (nav) | Other routes / actions |
| --- | --- | --- | --- | --- | --- |
| `dashboard` | `workbench` | `layout-dashboard` | `/console` | `dashboard:read` | — |
| `mcp` | `workbench` | `plug` | `/console/mcp` | `console:access` | show `/console/mcp/metadata` → `console:access`; alias `/console/mcp/entity` action `show` → `console:access`; not gated on `tokens:read` or `tokens:write` |
| `users` | `admin` | `users` | `/console/users` | `users:read` | create/edit/delete → `users:write`; create route `/console/users/new`; show `/console/users/:id` → `users:read` |
| `user-groups` | `admin` | `users-group` | `/console/user-groups` | `users:read` | create/edit/delete → `users:write`; show `/console/user-groups/:id` → `users:read` |
| `subject-attributes` | `admin` | `id-badge` | `/console/subject-attributes` | `users:read` | create/edit/delete → `users:write` |
| `roles` | `admin` | `shield-lock` | `/console/roles` | `roles:read` | create/edit/delete → `roles:write`; create `/console/roles/new`; edit `/console/roles/:id` |
| `identity-providers` | `admin` | `plug` | `/console/identity-providers` | `identity_providers:read` | create/edit/delete/test → `identity_providers:write` |
| `tokens` | `admin` (identity only; **not** in navigation) | `key` | `null` (UI in Account Center) | `tokens:read` | create/edit/delete → `tokens:write`; see `docs/business-account.md` |
| `account` | `workbench` (identity only; **not** in navigation) | `user-circle` | `null` | `console:access` | show `/console/account` → `console:access`; see `docs/business-account.md` |
| `sources` | `metadata` | `database` | `/console/sources` | `sources:read` or `sources:access_manage` | create `/console/sources/new`, edit `/console/sources/:id/edit`, and delete → `sources:write`; show `/console/sources/:id` admits the same keys as list; diffs are a tab on show (`record` default, `?tab=diffs`); aliases `/console/sources/:id/structure-diffs` and `/console/sources/:id/structure-diffs/:diffId` reuse show |
| `catalog` | `metadata` | `table` | `/console/catalog` | `metadata:read` | edit → `metadata:write`; show → `metadata:read`; sample → `catalog:sample` (no route); show route `/console/catalog/:id` |
| `type-mappings` | `metadata` | `arrows-exchange` | `/console/type-mappings` | `metadata:read` | edit → `metadata:write` (no create/delete) |
| `domains` | `domain` | `stack-2` | `/console/domains` | `domain:read` | create/edit/delete → `domain:write` (no create/edit routes); show `/console/domains/:id` → `domain:read` |
| `entities` | `entity` | `box` | `/console/entities` | `entity:read` or `entity:data_read` or `entity:access_manage` | create/edit/delete → `entity:write`; create `/console/entities/new`; edit `/console/entities/:id/edit`; show `/console/entities/:id` admits the same keys as list |
| `dictionaries` | `entity` | `book` | `/console/dictionaries` | `entity:read` | create/edit/delete → `entity:write`; create `/console/dictionaries/new`; edit `/console/dictionaries/:id/edit`; show `/console/dictionaries/:id` → `entity:read` |
| `entity-monitoring` | `entity` | `activity` | `/console/entity-monitoring` | `entity:read` or `entity:access_manage` or `entity:data_read` | show `/console/entity-monitoring/:id` admits the same keys as list |
| `tags` | `tags` | `tag` | `/console/tags` | `tag:read` | create/edit/delete → `tag:write`; create `/console/tags/new`; edit `/console/tags/:id/edit`; show `/console/tags/:id` → `tag:read` |
| `channels` | `channel` | `route` | `/console/channels` | `channel:read` | create/edit/delete → `channel:write`; create `/console/channels/new`; edit `/console/channels/:id/edit`; show `/console/channels/:id` → `channel:read`; alias show `/console/channels/:id/runs/:jobId` |
| `channel-variables` | `channel` | `variable` | `/console/channel-variables` | `channel:read` | delete → `channel:write` |
| `channel-monitoring` | `channel` | `activity` | `/console/channel-monitoring` | `channel:read` | `/console/channel-monitoring/:id` |
| `jobs` | `operations` | `list-check` | `/console/jobs` | `jobs:run` | — |
| `schedules` | `operations` | `clock` | `/console/schedules` | `jobs:run` | edit/delete → `jobs:run`; show `/console/sources/:id/schedules` → `jobs:run` |
| `host` | `operations` | `chart-bar` | `/console/host` | `host:read` | — |
| `services` | `operations` | `activity` | `/console/services` | `host:read` | show `/console/services/metadata` admits `metadata:read` or `host:read` |
| `settings` | `settings` | `settings` | `/console/settings` | `settings:read` | edit → `settings:write` |
| `branding` | `settings` | `palette` | `/console/branding` | `branding:read` | edit → `branding:write` |
| `model-services` | `settings` | `brain` | `/console/model-services` | `model_services:read` | create/edit/delete → `model_services:write` |
| `webhooks` | `settings` | `webhook` | `/console/webhooks` | `webhook:read` | create/edit/delete/test → `webhook:write`; create `/console/webhooks/new`; edit `/console/webhooks/:id/edit`; show `/console/webhooks/:id` → `webhook:read` |
| `email-accounts` | `settings` | `email-account` | `/console/email-accounts` | `email_account:read` | create/edit/delete/test → `email_account:write`; create `/console/email-accounts/new`; edit `/console/email-accounts/:id/edit`; show `/console/email-accounts/:id` → `email_account:read` |
| `http-accounts` | `settings` | `world` | `/console/http-accounts` | `http_account:read` | create/edit/delete → `http_account:write`; create `/console/http-accounts/new`; edit `/console/http-accounts/:id/edit`; show `/console/http-accounts/:id` → `http_account:read` |
| `inbound-credentials` | `settings` | `lock` | `/console/inbound-credentials` | `inbound_credential:read` | create/edit/delete → `inbound_credential:write`; create `/console/inbound-credentials/new`; edit `/console/inbound-credentials/:id/edit`; show `/console/inbound-credentials/:id` → `inbound_credential:read` |

An action value is one permission key or a list of keys. Navigation and the page gate admit the action when the caller holds any listed key. `GET /console/navigation` includes Sources when the Role holds `sources:read` or `sources:access_manage`. Create, edit, and delete stay `sources:write`. The structure-diff HTTP API still requires `metadata:read` on that Source (`docs/api-contracts-metadata.md` §3.1).

## 6. Console Home Dashboard (`GET / PUT / DELETE /console/dashboard` and `GET /console/dashboard/signals`)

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
  - `ops_jobs_schedules` (multi-instance; `jobs:run`; config `{ "kind"?: string }`)
  - `ops_mirror_replication` (multi-instance; `mirror:read`; config `{ "source_id"?: string, "window"?: "1h" | "6h" | "24h" }`)
  - `ops_host_vitals` (single instance; `host:read`; config `{ "range"?: "hour" | "day" }`)
  - `ops_service_health` (single instance; `host:read`; config `{ "window"?: "1h" | "24h" }`)
  - `admin_governance_feed` (multi-instance; `users:read | audit:read`; config `{ "resource_type"?: string }`)
- `GET /console/dashboard` returns `{ "is_customized": boolean, "schema_version": 1, "updated_at": Instant | null, "items": LayoutItem[], "catalog": WindowSpec[] }`. Each `LayoutItem` has `{ "id", "kind", "x", "y", "w", "h", "config" }`. Saved items whose `kind` is no longer permitted for the caller are filtered out of the response without mutating the stored record.
- `PUT /console/dashboard` accepts `{ "schema_version": 1, "items": LayoutItem[] }`. Validates at most 24 items, permitted `kind`, single-instance uniqueness, `0 <= x < 12`, `min_w <= w <= 12 - x`, `0 <= y` and `y + h <= 192` (`24 * 8` max rows), `min_h <= h <= max_h`, pairwise non-overlap, and per-kind `config`. Forbidden `kind` returns `403` `AUTH_FORBIDDEN`; invalid geometry or config returns `422` `DASHBOARD_LAYOUT_INVALID`. Persists and emits audit event `dashboard.update`.
- `DELETE /console/dashboard` removes the caller's custom layout, emits audit event `dashboard.reset`, and returns the synthesized default layout (`is_customized: false`).
- `GET /console/dashboard/signals` returns `{ "total": number, "items": SignalItem[] }` (up to 20 prioritized operational/governance signals across domains the caller is permitted to read). A Data Channel item uses the Channel Monitoring pillar `reason_code` as `code` and links to `/console/channel-monitoring/{channel_id}`. Domain readers run concurrently under a 10-second per-request deadline: a reader that raises is reported as one warning item with `code` `SIGNAL_PROVIDER_FAILED`, and a reader that does not finish within the deadline is reported as one warning item with `code` `SIGNAL_PROVIDER_TIMEOUT`, without dropping the other readers' items.

## 7. Service Health (`GET /console/service-health`, `GET /console/service-events`, `GET /console/service-events/{request_id}`)

Requires `host:read`.

- `GET /console/service-health?window=1h|24h`: returns `prometheus_available`, per-process (`api`, `mcp`, `entity_mcp`) `up`, `loop_lag_seconds`, `request_rate_rps`, `error_rate`, `p95_seconds`, `event_count`, per-process trend series, `top_codes`, and `top_targets`.
- `GET /console/service-events`: Offset Page (`limit`, `offset`) filtered by `process`, `surface`, `target`, `code`, `request_id`, `since`, `until`.
- `GET /console/service-events/{request_id}`: returns matching **Service Event** rows plus correlated `entity_access_logs` rows for that `request_id`.

## 8. Non-Goals

- A navigation permission other than `actions.list`. When list admits more than one key, the seed stores that list; the page gate uses the same value.
