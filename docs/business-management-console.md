# refraq Business Rules: Management Console Shell

## 1. Scope

This document defines how the **Management Console** organizes workspaces, presents authorized destinations and registers modules. It does not define individual domain permissions or visual styling.

Related boundaries:

- Authentication and authorization: `docs/business-login-auth.md` and `docs/architecture.md`.
- Navigation, module identities and page URLs: `docs/api-contracts-console.md`.
- Account Center and personal access tokens: `docs/business-account.md` and `docs/business-user-tokens.md`.
- Site Branding and Brand Attribution: `docs/business-branding.md`.
- Code ownership and route layout: `docs/modules.md` and `docs/backend-layout.md`.

## 2. Principles

1. The sidebar selects a workspace. Horizontal links at the top of that workspace select a module. Global utilities remain available independently of the active workspace.
2. The backend owns both the module catalog and its placement. It returns only destinations the **User** may list, in the intended display order. The frontend translates labels and follows the supplied routes.
3. A navigation link grants no access. Each page checks its registered action, and the backend authorizes each operation independently.
4. A module's identity and permissions do not depend on its workspace. Moving it does not rename the module, create a URL prefix or transfer ownership of its domain APIs.

## 3. Information Architecture

The workspaces follow the work of building and operating a data product, not a mandatory sequence of steps:

- **Connect data.** Discover Sources and inspect their structure and meaning in the Catalog.
- **Define and orchestrate.** Business Entities describe the data a team publishes. Data Channels describe how work runs and data moves. These are peer capabilities: a team can publish an Entity without a Channel and run a Channel without an Entity.
- **Govern and monitor.** Business Domains describe ownership and Tags classify assets across domains. Monitoring brings issues together across assets. An operator can open the affected Entity or Channel to act on it, or follow its monitoring link back to the relevant detail.
- **Deliver and consume.** Consumers discover and use published data through the Data API or Entity MCP. The Console manages definitions and access. It does not require a separate consumption workspace to serve those clients.

### 3.1 Top Bar and Global Utilities

| Element | Behavior |
| --- | --- |
| Product mark | **Site Branding** supplies the primary mark. The default is `Refraq`. |
| Command palette | Opens from the header or with Ctrl+K or Cmd+K (§3.5). |
| MCP | The `mcp` utility opens `/console/mcp` from any workspace. It is not a Workbench module or an Account Center section. |
| Color scheme and language | Personal controls, not structural navigation. |
| Account menu | Identifies the current User and assigned Roles. Opens **Account Center** at `/console/account`, shows About with **Brand Attribution**, and offers sign-out. About is not a Console Module. |

The MCP overview links to `/console/mcp/metadata` and `/console/mcp/entity`. These are Console pages, not connection URLs. Clients connect to `/mcp/metadata` or `/mcp/entity`. Opening the pages requires `console:access`, not token-management permissions, and grants no tool permissions.

Account Center contains **User PAT** management subject to the `tokens` actions. Neither `account` nor `tokens` appears in the sidebar, workspace links or the API's `utilities` array. The account menu is independent of that array.

### 3.2 Sidebar and Workspace Links

The sidebar renders the sections and workspaces in **Console Navigation**. Sections organize workspace links; they have no destination of their own. `home` has no heading. The full structure before permission filtering is:

| Section id | Workspace id | Module ids in link order |
| --- | --- | --- |
| `home` | `workbench` | `dashboard` |
| `data-products` | `data-access` | `sources`, `catalog`, `mirrors`, `type-mappings` |
| `data-products` | `business-entities` | `entities`, `dictionaries` |
| `data-products` | `data-channels` | `channels`, `channel-variables` |
| `governance-operations` | `governance` | `domains`, `tags` |
| `governance-operations` | `operations` | `entity-monitoring`, `channel-monitoring`, `schedules`, `jobs` |
| `platform` | `integrations` | `http-accounts`, `webhooks`, `email-accounts`, `inbound-credentials`, `model-services` |
| `platform` | `identity` | `users`, `user-groups`, `roles`, `subject-attributes`, `identity-providers`, `oauth-clients` |
| `platform` | `platform` | `settings`, `branding`, `host`, `services` |

The backend removes modules whose `actions.list` requirement the caller does not meet, then removes empty workspaces and sections. Selecting a workspace opens the **first remaining module's list page**, not a workspace index or a remembered page. For example, a User with only `console:access` and `jobs:read` enters Monitoring & jobs (`operations`) at `/console/schedules`, with Schedules followed by Jobs. With `console:access` alone the sidebar has no workspaces and MCP remains available.

When two or more modules remain, the active workspace presents them as horizontal page links in the same order. A single module opens directly without a link row. The sidebar does not repeat modules as nested items. A module's detail, edit and alias routes belong to the same module; they are not additional links. For example, Entity access and data are part of the Entity record, not separate modules. The shell resolves the active module by its registered route and action, not by a URL prefix.

Desktop navigation supports an expanded sidebar and an icon rail. The choice is stored per browser. Below the `sm` breakpoint the same workspace links open in an overlay that closes on pathname change or Escape. A skip-to-content link is the first focusable control.

### 3.3 Main — Shared Work Area Regions

| Region | Purpose |
| --- | --- |
| Breadcrumb or back | Locate deep resources |
| Primary action cluster | Show only authorized actions |
| Title + short description | This page's business object and purpose |
| Content area | List / form / detail |
| Status area | Empty list, unauthorized, load failure |

### 3.4 Architecture Sketch

```mermaid
flowchart TB
  Catalog["Module identities"] --> Nav["GET /console/navigation"]
  Structure["Ordered placements"] --> Nav
  Permissions["Effective permissions"] --> Nav
  Nav --> Sidebar["Sections and workspace links"]
  Nav --> Links["Active workspace: horizontal module links"]
  Nav --> Global["Global utilities: MCP"]
  Catalog --> Identities["GET /console/module-identities"]
  Identities --> Gate["Page and action checks"]
  Permissions --> Gate
  Sidebar -->|First visible module| Gate
  Links --> Gate
  Global --> Gate
  Account["Account menu"] -->|Account Center| Gate
```

### 3.5 Command Palette, Home, and Color Scheme

The command palette opens from the header trigger and from Ctrl+K or Cmd+K, including while focus is in a field. It lists this **User**'s recent record visits in this browser (the latest eight), permitted **Console Navigation** modules, create actions for modules that have a create route and create permission, and records from the list endpoints the actor may list: Users, Roles, Sources, Business Domains, Entities, Dictionaries, Tags, Channels, and User Groups, five each. Tags appear only for a caller who may open the Tag module; Business Domains appear only for a caller who may open the Business Domain module. Record search waits 250 ms and labels each hit by its module. A failed module is omitted. A response for an older query is ignored. The palette also toggles the color scheme, toggles navigation width, changes the UI language through the account locale, and opens **Account Center**. It lists the keyboard shortcuts.

The Workbench home at `/console` requires `dashboard:read`. Its 12-column dashboard does not duplicate workspace links as entry cards. Each User may arrange, resize, configure and save up to 24 permitted windows via `GET`, `PUT` and `DELETE` on `/console/dashboard`. Without a saved layout the backend supplies a permission-filtered default covering attention signals, Source collection health, Metadata MCP readiness, Data Channel overview, Entity serving health and controlled Entity data. The optional `recent_records` window uses browser-local visits stored per User id and cleared at sign-out. Visual rules live in `docs/ui-console-dashboard.md`.

The color scheme is light, dark, or system. System is the default. The choice is stored in this browser and applied before the first paint. It is a display choice: not an Account Center preference and not Site Branding.

## 4. Module Registration Contract

### 4.1 Identity and Placement

Registration has two parts. The backend catalog defines each **Console Module Identity** once: a stable id, label key, optional icon, primary page routes, `routes.aliases` and action-to-**Permission** requirements. A requirement is one key or a list of alternatives; any listed key suffices. An action can authorize a control without owning a page.

The navigation structure places each catalog id exactly once:

| Placement | List route | Effect |
| --- | --- | --- |
| Workspace member | Required | Eligible for its workspace's horizontal links and landing page. |
| Global utility | Required | Eligible for `utilities`, independently of workspace visibility. |
| Identity only | `null` | Available for page or embedded action checks, never for navigation. |

Both navigable placements use `actions.list`. A `show`, `create` or `edit` permission alone never adds an entry. `GET /console/navigation` supplies placement and visible destinations; `GET /console/module-identities` supplies all identities for Refine resources and action checks. The frontend does not maintain a second registry.

### 4.2 Direct Visits and Leaving a Page

Authenticated visits under `/console` enter the shared shell. A registered path checks the matched action, even when the module has no visible list link. For example, `metadata:read` permits `/console/services/metadata` without granting `host:read` for `/console/services`.

An unregistered path shows a page-not-found state inside the shell, explains that the path is not registered and links home. `tokens` has no page, so `/console/tokens` does not redirect to Account Center. A permission refusal instead names the module by its translated label and links home without displaying a raw permission key.

Leaving a page with unsaved changes prompts in a Console dialog for links, navigation hooks, account-menu actions and sign-out. A query-only change on the same path is not leaving. Browser Back and Forward are not intercepted.

## 5. Platform Settings (System Parameters)

**Platform Settings** (`settings`) presents **System Parameter**s in the `platform` workspace. Membership, ownership and lifecycle live in `docs/business-system-parameters.md`.

Console rules:

- `/console/settings` renders one panel from the catalog payload, with no per-key pages or frontend code. `/console/settings/notification-channel` is a `list` alias of `settings`, not a separate module or a parameter page.
- Each parameter shows a value control driven by its constraint fragment, its `source` (`seed` or `user`), who changed it and when, an apply note, and a per-key reset. Console disables reset when `source` is `seed`; the API still records a change if reset is called. A stored value outside the current constraint is flagged; Reset or a new save clears it.
- Keys needing an operator action outside this page are visually distinguished (`docs/business-system-parameters.md` §8).
- The stored value is the effective value; reset restores the product seed; there is no env fallback for these keys.
- Session TTL changes affect **only sessions created after** the write.
- Secrets and initial admin credentials are never exposed.
- Permissions: `settings:read` (view / nav), `settings:write` (write / reset); seeded `operator` does not include them.
- The page presents System Parameters only; reference data with its own lifecycle (**Type Mapping**) stays in its own module.

## 6. Non-Goals

1. Repeating workspace modules in the global top bar or sidebar.
2. Assigning a workspace its own landing page or a fixed default module irrespective of permissions.
3. Shipping persona composers, widget marketplaces, per-User skinning, per-tenant themes, or theme workshops as part of the shell. The bounded, operator-managed, site-wide **Site Branding** resource is not a theme workshop.
4. Treating frontend-only menu hiding as the security model.
5. Organizing navigation by internal service names.
6. Passing off a full data-catalog IA as the console home.
7. Runtime enable/disable of Foundation modules, or DB-dynamic top-level menus.
8. Keeping a **System Parameter** in two homes — an env baseline with a stored overlay, or an in-process override beside the store.
9. Turning Platform Settings into a junk drawer: temporary rollout switches, per-object knobs, per-**User** preferences, reference data catalogs, or engineering tuning knobs (pool size, loop interval, replica count).
10. Declaring another package's knobs inside the settings mechanism, or having the store call back into domains to apply a value.
11. Hand-writing a page or a bespoke response field per parameter instead of rendering the catalog.
12. Wording an unregistered `/console/*` path as a permission refusal.
13. Intercepting browser Back or Forward.

## 7. References

- `docs/api-contracts-console.md`
- `docs/api-contracts-settings.md`
- `docs/api-contracts-branding.md`
- `docs/business-branding.md`
- `docs/business-system-parameters.md`
- `docs/business-entity.md`
- `docs/business-metadata.md`
- `docs/business-user-tokens.md`
- Industry notes (non-normative): Refine Authorization, React-Admin Permissions, Cloudscape Service navigation, Grafana-style code navtree + server prune
