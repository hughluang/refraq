# refraq Business Rules: Management Console Shell

## 1. Scope

This document specifies the **Management Console** shell and its business information architecture: the duties of the top bar, side nav, and main work area; how navigation derives from permissions; and the module registration contract.

It defines what the console business base must provide. It does not prescribe visual styling or frontend component implementation.

Related boundaries:

- **Management Foundation** (login, session, users, roles, permissions) is the enabling layer: `docs/business-login-auth.md`.
- Console shell mounts modules by nav group. Metadata modules mount under `metadata` (`docs/business-metadata.md`); **Business Domain** mounts under `domain` as module `domains` (`docs/business-domains.md`) and is not under the `metadata` group; **Business Entity** mounts under `entity` as module `entities` (`docs/business-entity.md`) and is not under the `metadata` group; platform **Job** / **Scheduled Task** modules mount under `operations` (`docs/business-jobs.md`, `docs/business-scheduled-tasks.md`).
- Permission decisions are authoritative in the backend; frontend show/hide only improves UX: `docs/architecture.md`.
- Identity Provider business rules: `docs/business-identity-providers.md`; its API is `docs/api-contracts-identity-providers.md`.
- Site Branding and Brand Attribution: `docs/business-branding.md`; HTTP: `docs/api-contracts-branding.md`.
- Terminology follows `docs/glossary.md`: default brand copy in the UI is `Refraq`; **Site Branding** may replace the primary product mark; the technical identifier is `refraq`.

## 2. Principles

1. **The Console is the platform product's primary UI**; the goal is lower cognitive load, not a menu of internal service names.
2. **Structural navigation lives in the side nav**; account, logout, language, and personal preferences belong in top-bar utility navigation, never the side nav.
3. **Navigation is generated from "module catalog × permission decisions"** on the backend. No permission means no entry; a deep-link visit without permission must get an explainable unauthorized state.
4. **Frontend and backend share one permission language** (resource + action); UI filtering is not a security boundary.
5. **Foundation modules are always present**; access differs only by Permission. They have no runtime enable/disable state, and the top-level catalog is code-seeded, not DB menu CRUD.
6. **Management master data (users / roles / Identity Providers) and platform settings** stay in their own zones, separate from the `metadata` group, the `domain` group, and the `operations` group. **User PAT** is managed inside **Account Center** (identity-only module `tokens`; not a sidebar entry).
7. **A new module appears by extending the backend seed** (identity + nav) and adding frontend pages/adapters — without rewriting the top-bar / side-nav duty narrative.

## 3. Information Architecture

### 3.1 Top Bar — Global Utility Navigation

| Element | Notes |
| --- | --- |
| Product mark / environment | Primary product mark resolved from **Site Branding**; defaults to `Refraq`; optional environment distinction |
| Current user and role summary | Account or display name + role name |
| Logout | Invalidate session and leave Console |
| Language / personal preferences | Stay in the top bar; never move to the side nav |
| Scope switcher | Reserved slot; may hide implementation until multi-scope exists |
| Command palette | Opens from the header and from Ctrl+K or Cmd+K. See §3.5 |
| Notifications | Reserved placeholder |

### 3.2 Side Nav — Structural Navigation

The side nav carries only module structural navigation and **renders exactly the entries returned by `GET /console/navigation`** (catalog × current-user permissions).

| Group | Group id | Modules |
| --- | --- | --- |
| Workbench | `workbench` | Home (`dashboard`) |
| Administration | `admin` | Users, Roles, User Groups (`user-groups`), Subject Attributes (`subject-attributes`), Identity Providers (`identity-providers`), OAuth Clients (`oauth-clients`) |
| Metadata | `metadata` | Sources (`sources`), Catalog (`catalog`), Type Mappings (`type-mappings`) |
| Business Domains | `domain` | Business Domains (`domains`) |
| Entity | `entity` | Entities (`entities`) |
| Tags | `tags` | Tags (`tags`) |
| Operations | `operations` | Jobs (`jobs`), Schedules (`schedules`), Host (`host`) |
| Platform settings | `settings` | System parameters (`settings`), Site branding (`branding`), Model Services (`model-services`), Webhooks (`webhooks`), Email Accounts (`email-accounts`), HTTP Accounts (`http-accounts`), Inbound Credentials (`inbound-credentials`) |

- The `domain` group sits after `metadata` and before `entity`. The `tags` group is the module `tags` alone. Its `group_order` is 26 and its `module_order` is 25, so the group renders between the Entity group and the Channel group. A caller who cannot list Tags sees the Entity group followed by the Channel group. The `operations` group sits after `channel` and before `settings`. Module field details: `docs/business-metadata.md`, `docs/business-domains.md`, `docs/business-entity.md`, `docs/business-tags.md`, `docs/business-user-tokens.md`, `docs/business-jobs.md`, `docs/business-scheduled-tasks.md`.
- Module `entities` is registered under nav group `entity`. It is not mounted under `metadata`. Its record carries the access control tab and the data page (`docs/business-entity-access.md` §19); they are tabs of that module, not modules of their own.
- Modules `user-groups` and `subject-attributes` map list/show to `users:read` and create/edit/delete to `users:write`.
- About is a top-bar user-menu utility, not structural navigation. It carries **Brand Attribution**, is not a Console Module, and is never permission-filtered.

- Desktop navigation has an expanded width and an icon rail. The choice is stored per browser. Below the `sm` breakpoint the same entries open as an overlay that closes on pathname change and on Escape.
- The header order is menu (narrow only), brand mark, command palette trigger, color scheme, language, account menu. Account Center, About, and sign-out stay in the account menu. A skip-to-content link is the first focusable control.

**Forbidden**: putting account, logout, or language in the side nav; organizing first-level nav by internal service names; treating Foundation modules as enable/disable toggles; mounting Sources under Administration.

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
  subgraph TopBar["Top bar · global utility"]
    Brand["Product / environment"]
    UserMenu["User / role / logout / language"]
  end

  subgraph SideNav["Side nav · structural navigation"]
    G1["Workbench"]
    G2["Administration · users/roles/user-groups/subject-attributes/identity-providers/oauth-clients"]
    G3["Metadata · sources/catalog/type-mappings"]
    G_Domain["Business Domains · domains"]
    G4["Entity · entities"]
    G5["Operations · jobs/schedules"]
    G6["Platform settings"]
  end

  subgraph Main["Main work area"]
    Chrome["Breadcrumb + primary actions + title"]
    Body["Module page"]
    Empty["Unauthorized empty state"]
  end

  Catalog["Console Module catalog seed"] --> NavAPI["GET /console/navigation"]
  Catalog --> IdAPI["GET /console/module-identities"]
  RBAC["RBAC decision"] --> NavAPI
  NavAPI --> SideNav
  IdAPI --> Main
  RBAC --> Main
  TopBar --> Main
  SideNav --> Main
```

### 3.5 Command Palette, Home, and Color Scheme

The command palette opens from the header trigger and from Ctrl+K or Cmd+K, including while focus is in a field. It lists this **User**'s recent record visits in this browser (the latest eight), permitted **Console Navigation** modules, create actions for modules that have a create route and create permission, and records from the list endpoints the actor may list: Users, Roles, Sources, Business Domains, Entities, Dictionaries, Tags, Channels, and User Groups, five each. Tags appear only for a caller who may open the Tag module; Business Domains appear only for a caller who may open the Business Domain module. Record search waits 250 ms and labels each hit by its module. A failed module is omitted. A response for an older query is ignored. The palette also toggles the color scheme, toggles navigation width, changes the UI language through the account locale, and opens **Account Center**. It lists the keyboard shortcuts.

Management Console home renders a server-persisted, 12-column free-grid observation canvas (`/console`) scoped by the current **User**'s permissions. It does not duplicate the side-nav module groups as entry cards (`home.modules` is retired; structural navigation belongs solely to **Console Navigation** and the command palette). Each User may arrange, resize, configure, and persist up to 24 permitted windows (including optional `recent_records` from browser-local recents) via `GET/PUT/DELETE /console/dashboard`; when uncustomized, the backend synthesizes a permission-cropped default home layout covering attention signals, Source collection health, Metadata MCP readiness, Data Channel overview, Entity serving health (Data API and Entity MCP), and controlled Entity data. Visual rules live in `docs/ui-console-dashboard.md`. Recent visits remain stored per User id in this browser and cleared at sign-out.

The color scheme is light, dark, or system. System is the default. The choice is stored in this browser and applied before the first paint. It is a display choice: not an Account Center preference and not Site Branding.

## 4. Module Registration Contract

**Registration** means adding a module to the backend code-seeded Console Module catalog. It is not a runtime admin UI and not an enablement flag.

Each Console Module declaration includes at least:

| Field (business meaning) | Notes |
| --- | --- |
| Module id | Stable technical name (e.g. `users`, `roles`, `settings`) |
| Nav group | `workbench` / `admin` / `settings` / `metadata` / `entity` / `operations` / … |
| Routes | List (nav entry) plus optional create/edit/show paths for SPA wiring; optional `route_aliases` for extra deep-link paths when primary slots are full |
| Actions | Refine action → Permission; `list` is also the nav visibility permission |
| Label key | i18n key for the module label |
| Group label key | i18n key for the group label |

Rules:

- The shell builds the side nav from navigation API results (catalog × current-user permissions).
- Foundation modules have no enabled/disabled state; visibility is permission-only.
- SPA Refine resources and UX ACL adapt from `GET /console/module-identities` (unfiltered Console Module Identity); the frontend does not hand-maintain a parallel catalog. Typed module ids are generated from the seed (`scripts/gen_console_module_catalog.py`).
- Identity-only pages (for example **Account Center**, User PAT module `tokens`) register with `routes.list` null so they stay out of Console Navigation but remain in module-identities for `PageCanAccess`.
- Authenticated visits under `/console/*` always enter the Console shell. When the path matches a catalog route, the shell applies the mapped Permission. When it does not, the shell shows a page-not-found state inside the shell: the heading says the page is missing, the explanation says the path is not a registered Console route, and a link returns to the console home. That state is not a permission refusal and not a bare framework 404. A permission refusal is a separate state: one sentence names the **Console Module** by its label and links to the console home. It does not show a raw permission key. Identity-only modules without a registered page route (for example `tokens`) do not claim a URL; legacy paths such as `/console/tokens` are treated as unregistered, not redirected to Account Center.
- Leaving a console page with unsaved changes asks in a console dialog for link, hook, account-menu, and sign-out navigation. A query-only change on the same path is not leaving. Browser Back and Forward are not intercepted: the App Router exposes no cancellable event for them.
- Adding a module means extending the backend seed and adding pages — not rewriting the shell duty narrative.

## 5. Platform Settings (System Parameters)

Platform Settings is a real Console Module (`settings`), not a placeholder. It **presents** **System Parameter**s; it does not own the set. Membership, ownership, and lifecycle live in `docs/business-system-parameters.md`.

Console rules:

- One route `/console/settings` and one panel rendered from the catalog payload: no second-level Settings nav, no per-key page, no per-key frontend code.
- Each parameter shows a value control driven by its constraint fragment, its `source` (`seed` or `user`), who changed it and when, an apply note, and a per-key reset. Console disables reset when `source` is `seed`; the API still records a change if reset is called. A stored value outside the current constraint is flagged; Reset or a new save clears it.
- Keys needing an operator action outside this page are visually distinguished. After the intent test, this slice has none (`docs/business-system-parameters.md` §5.2).
- The stored value is the effective value; reset restores the product seed; there is no env fallback for these keys.
- Session TTL changes affect **only sessions created after** the write.
- Secrets and initial admin credentials are never exposed.
- Permissions: `settings:read` (view / nav), `settings:write` (write / reset); seeded `operator` does not include them.
- The page presents System Parameters only; reference data with its own lifecycle (**Type Mapping**) stays in its own module.

## 6. Anti-Patterns

1. Packing first-level business capabilities into the top bar.
2. Mixing users / roles with business modules without Administration / Settings zones.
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
