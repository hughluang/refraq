# Refraq Glossary

## Product Identity

### Refraq

The default human-facing brand name of the product. **Site Branding** may replace the site's primary product mark, but **Brand Attribution** always names `Refraq`.
Avoid lowercase `refraq` in user-visible strings; avoid translating the brand; avoid treating the default product mark as an attribution override.

### refraq

The technical identifier for the same product (repository, packages, cookies, env vars).
Avoid title-case `Refraq` for technical identifiers.
Avoid describing the product as a scaffold only or an auth demo.
Avoid using “machine tokens” here as a synonym for **User PAT** or **Client** credentials.

### Data Business Platform

An internal platform that combines data workflows, operational interfaces, and management capabilities into a single business system.
Avoid describing it as an auth shell or a generic admin starter.

### Data Product Integration Platform

An internal platform that integrates data from distributed business systems and turns it into unified, consumable data products.
This is the preferred, more specific product identity of Refraq.
UI copy is locale-specific and will grow beyond the first locales; translate the product-identity phrase for each locale, keep the brand `Refraq` in Latin script, and follow that locale's natural casing (English UI uses Title Case).
Avoid hard-coding one locale's phrasing as the only product name, or treating the current locale set as closed.
Avoid describing it as a generic admin platform or an auth-first product.

### Data Product Capability

A business-defining capability that turns distributed source-system data into unified, consumable, and governable data outputs.
Avoid treating it as a generic admin feature or a page-level function.

### Management Foundation

The generic administrative capabilities required by almost any internal system, such as users, organizations, roles, permissions, and login.
Avoid treating it as the core product identity or the differentiating business capability.

### Management Console

The operator-facing UI surface of Refraq, not the product identity.
This is a docs/domain term, not user-visible UI copy.
Avoid treating it as the product definition, a standalone admin project, or a synonym for Refraq itself.

### Site Branding

The single site-wide operator configuration that may replace the primary product mark with localized brand names and taglines, one shared logo, one favicon, one primary color palette, and independent display choices for the logo and the brand name.
Logo and favicon defaults come from packaged seed files in the Site Branding language unit. Storage holds only operator overlays. Clearing an overlay or resetting the resource deletes the overlay; subsequent reads use the current seed files. Origin is `user` on a stored overlay and `seed` at read time when no overlay exists.
It is distinct from the immutable **Brand Attribution**, **System Parameter**s, and per-User presentation preferences.
Avoid treating it as per-User skinning, a per-tenant theme, a theme workshop, or a System Parameter.

### Brand Attribution

The non-overridable statement that identifies Refraq as the technology provider even when **Site Branding** replaces the primary product mark.
It is constant frontend product identity, not a Site Branding field or a permission-filtered Console Module.
Avoid making it configurable, returning it from the branding API, hiding it behind a Permission, or translating the brand name `Refraq`.

### Console Module

A Management Console capability registered in the backend catalog. Each module has one **Console Module Identity** and exactly one placement: a **Console Workspace** member, a **Global Utility**, or an identity-only module.
Avoid treating it as a toggleable app install, a microservice name, or a Plugin.

### Console Module Identity

The stable id, `label_key`, optional icon, page routes (including `routes.aliases`) and action-to-**Permission** requirements of a **Console Module**. A requirement is one key or a list of alternatives, any one of which suffices.
`GET /console/module-identities` supplies the full catalog to the Console for route resolution and action checks, regardless of which modules the current User may list.
Avoid deriving identity from a workspace or URL prefix, or treating client-side checks as API authorization.

### Console Navigation

The ordered `sections` and `utilities` returned by `GET /console/navigation` for the current User. The backend filters workspace members and utilities by `actions.list`, then drops empty workspaces and sections. The Console translates the label keys.
Avoid maintaining a second navigation catalog in the frontend or treating a visible link as an access grant.

### Console Section

An ordered set of **Console Workspace** links in the sidebar. A section has no route. The `home` section has no heading and contains Workbench (`workbench`), whose only module is `dashboard`.

### Console Workspace

A sidebar destination that opens the first visible module's list route. When two or more modules are visible, horizontal links switch between them in backend order. For example, Business entities (`business-entities`) contains `entities` and `dictionaries`, while Data channels (`data-channels`) contains `channels` and `channel-variables`. See `docs/business-management-console.md` §3.2 for the full structure.
Avoid assuming a workspace has a separate index page, URL prefix, permission, or remembered landing page.

### Global Utility

A **Console Module** available from the top bar independently of the active workspace. The MCP utility (`mcp`, `/console/mcp`) requires `console:access` and is available even when no workspace is visible.
Avoid treating MCP as part of Workbench or **Account Center**.

### Identity-Only Module

A **Console Module** with `routes.list` set to `null`. It can own a page (`account`) or embedded actions (`tokens`) but appears in neither `sections` nor `utilities`.

### Platform Settings

The Console Module `settings` in Platform management (`platform`) that presents **System Parameter**s. Its navigation label is “System parameters”.
Distinct from Users and Roles in Identity & access (`identity`), **Model Service** in Integration resources (`integrations`), and **Account Center**.
Avoid treating the module as the parameter itself, or conflating it with user preferences or Data Product governance.

### System Parameter

A named, site-wide configuration key that an operator can decide from the business, presented by **Platform Settings**.
The product seeds a default stored row; that row is what the operator sees. Consumers derive a safe value from the declared constraint when the stored value sits outside it. Reset restores the seed default.
A field of one **Scheduled Task** / **Source** / **User** is not a **System Parameter**. **Schedule Timezone** is the site-wide key `schedule_timezone`, not a field of one row. Occupancy lost-detection, session TTL, and **Schedule Timezone** are **System Parameter**s. Changing session TTL does not rewrite existing **Session**s. Widening lost-detection is live; tightening waits one old renew interval before the reaper cutoff shrinks. The hidden system reaper **Scheduled Task** interval is derived from lost-detection. Worker concurrency is a deployment concern. Beat loop / reload intervals are in-code constants (`docs/business-system-parameters.md` §5.2).
Avoid env as the home of these keys; avoid Settings Override as a second entity; avoid Platform Parameter; avoid **Account Center** preferences; avoid treating the Console Module as the key; avoid moving **Running Time Limit** here; avoid editing the hidden system **Scheduled Task** as the reaper-interval UI; avoid putting an engineering tuning knob (pool size, loop interval, replica count) on this page.

### Email Account

A site-wide saved SMTP account. An `action.email` node sends one plain-text message through it when that node executes. The catalog test sends one fixed message to an address supplied with the test. The platform does not send mail for any other reason. The password is optional and is not returned by the API. Deleting one that a Data Channel draft or latest published version still names is refused.
Avoid the User contact `email`, an inbox, **Data Channel**, a per-workflow mail route, Cc, Bcc, HTML, attachments, **System Parameter**, **Management Audit Event**, and a platform event bus.

### Webhook

A site-wide saved HTTPS endpoint. An `action.webhook` node POSTs one JSON body to it when that node executes. The catalog test POSTs a fixed body. The platform does not call a Webhook for any other reason. A bearer secret is optional and is not returned by the API. Deleting one that a Data Channel draft or latest published version still names is refused.
Avoid **Data Channel**, a per-workflow route, chat integrations, **Email Account**, **System Parameter**, **Management Audit Event**, a platform event bus, and an inbound URL.

### HTTP Account

A site-wide credential an `action.http` node may reference. It holds an optional bearer or basic auth, static headers, secret query parameters, and an optional list of allowed origins, and it has no URL of its own. The bearer token, the basic password, header values, and query values are not returned by the API. There is no catalog test. Deleting one that a Data Channel draft or latest published version still names is refused.
Avoid a saved base URL, a per-workflow secret, **Webhook**, **Email Account**, **System Parameter**, **Management Audit Event**, and a platform event bus.

### Settings Override

Retired as a named entity. A persisted override is a state on a **System Parameter**, not a second object.
The former in-process overlay is the thing this slice replaces.

### Plugin

An optional sub-capability extension under a Console Module (future).
Not a top-level Console Module enable/disable mechanism.
Out of scope for Foundation and for the metadata foundation phase.
Avoid using Plugin as a synonym for Console Module.

## People And Access

### User

A person identity in the Management Foundation. A User may authenticate with a local password or an OIDC-backed Identity Provider; `identity_source=oidc` means no usable local password.
A User may hold zero or more Roles. Console access requires `console:access` in the union of those Roles.
Avoid using User for machine integration principals.

### Administrator

Historical / colloquial label for a User who can operate the Management Console.
Not a separate entity; console access is conferred by Role permissions (notably `console:access`).
Avoid modeling Administrator as its own table or API resource.

### Account

The login identifier used by a User.
Initially modeled as a single username-like field.
Avoid calling it a user id or employee id.

### Identity Source

Where a User's credentials and asserted directory attributes originate. `local` permits password authentication; `oidc` names an OIDC-backed origin. Non-OIDC protocols remain out of scope.
Avoid treating identity source as a role or permission.
Avoid conflating Identity Source with **Source** (registered data origins).

### Identity Provider

The external system that authenticates a person and asserts who they are, without owning that person's **Role**, **Permission**, **Session**, or **User PAT**.
Avoid using SSO as the entity name, treating the provider as the authorization authority, or conflating it with **Source** or **Client**.

### External Subject

The **Identity Provider**'s stable identifier for a person (`sub` in OIDC). Together with issuer, it is the binding key from a federated login to exactly one **User**.
Avoid using the `account` field, email, or an Identity Provider display name or username as the binding key.

### Pending Identity

An administrative handoff record for a validated external assertion that was not admitted as a **User**. It is not a User, has a single pending state, and expires at a fixed `expires_at`.
Avoid treating a pending identity as a User, a denied state, or a silently attached local account.

### Client

A machine integration principal that will consume APIs or product capabilities with its own credentials.
Distinct from User (people). Client credential management remains out of scope for the metadata foundation phase.
Avoid calling a Client a User or an Administrator.
Avoid conflating Client with **User PAT** (person-owned Bearer credentials) or a Serving-layer delivery target. Avoid calling an **Entity Data API** caller a Client.

### Session

Server-managed authenticated state created after successful console login and carried through a cookie.
The cookie's `Secure` flag follows browser-facing HTTPS stamped by the Console rewrite (`REFRAQ_BROWSER_FACING_PROTO`), not `REFRAQ_ENV` or client-supplied `X-Forwarded-Proto`; HTTP self-deploy must keep the Session. OIDC `redirect_uri` uses the same trusted origin (`REFRAQ_BROWSER_FACING_HOST` or loopback), not a client-supplied `Host`.
Avoid calling it a User PAT, a Bearer token, or a permanent login.

### User PAT

A personal access token owned by a User for non-browser API and MCP access (`Authorization: Bearer`); may be deactivated (restorable) or soft-deleted.
A null `expires_at` means the token does not expire.
Coexists with Console Session cookies; authenticates the same User and the union of that User's Role permissions.
Console operator copy uses **personal access token**. Do not show PAT or User PAT on screen.
Avoid calling it a Client token, a Session id reused as Bearer, or a machine principal.

### OAuth Client

A registered relying application bound to one **Identity Provider** that may exchange user identity assertions (`ID-JAG` JWT Authorization Grant or RFC 8693 Token Exchange) at `/oauth/token` (public `/api/oauth/token`) for short-lived **Delegated Access Token**s. Authenticates with `private_key_jwt` (preferred) or a client secret.
Avoid treating an OAuth Client as a machine **Client** acting without a User.

### Delegated Access Token

A short-lived opaque Bearer token (`rfq_oat_...`) issued on behalf of a resolved **User** for exactly one **Resource Surface**. Its **Permission**s are limited by the User's current Role union, client, requested scopes, and resource (never `console:access`). Stored in Redis with instant revocation on User or OAuth Client disablement.
Avoid treating a client's allowed surfaces as interchangeable token audiences.

### Resource Surface

An RFC 8707 OAuth target under the trusted site origin: `api` (`/api`), `data_api` (`/api/data`), `metadata_mcp` (`/mcp/metadata`), or `entity_mcp` (`/mcp/entity`). Every authenticated `Principal` is bound to exactly one Resource Surface.
Avoid prefix matching or including the Data API operation version in the resource URI.

### Display Timezone

An optional IANA zone on a **User** that the **Management Console** uses to format **Instants** for that operator. `null` means follow the browser’s system timezone. Not part of Instant storage or HTTP/MCP Instant JSON (those stay UTC `Z`). The stored id is a current name from the shared zone catalog; a historical alias is rewritten to that name on write.
Avoid **Schedule Timezone**, worker process timezone, or treating the preference as a second Instant type.

### Account Center

The current User’s self-service Console surface for profile, local password change, UI locale, **Display Timezone**, and User PAT management. The account menu opens `account.show` at `/console/account`. The page embeds `tokens` and links to the MCP **Global Utility**.
Avoid conflating it with **Platform Settings** or hosting the Metadata **MCP endpoint** and **Entity MCP endpoint** pages here.

### MCP endpoint

The Metadata MCP endpoint is `POST /mcp/metadata` on the Console origin, using Streamable HTTP (2026-07-28). It accepts a **User PAT** or a **Delegated Access Token** for `metadata_mcp` in `Authorization: Bearer`. Business Entity data is served separately by the **Entity MCP endpoint**.
Avoid treating the unserved root `/mcp`, the HTTP tool catalog, or the Console overview as a connection URL. A Session cookie or tool argument named `authorization` is not an MCP credential.

### Backing Service

A replaceable attached store for shared or durable state (for example Postgres or Redis), selected through configuration.
Avoid treating process memory or sticky load-balancer affinity as the production source of Session or User truth.

### Store Backend

Which adapter class implements Foundation User, Role, and Session ports: `memory` (automated tests only) or `persistent` (default runtime; Postgres + Redis).
Avoid inferring memory mode from missing URLs, or documenting `memory` as a supported production setting.

### Current User

The User resolved from the active Session, User PAT, or Delegated Access Token for the current request.

### Role

A site-wide capability bundle assigned to Users through `user_roles`. A User may hold zero or more Roles; all assigned Roles take effect together.
Roles bind a subset of the fixed Permission catalog. A User's effective Permissions are the union of the assigned Roles. A Role does not by itself open a **Source**. A Role may also be the subject of an **Access Grant** and of a **Source Membership**.
Seeded roles include locked `super_admin` and editable `operator`.
Avoid calling it a job title, a department, or a per-Source Role. Avoid Authorization Scope as the name for Source access.

### System Role

The product-owned locked Role `super_admin`: stable identity (`key`), not editable via Role APIs; **effective** permissions are definitionally the current Permission catalog.
Stored `permissions` are not authoritative for this Role. **Foundation Upgrade** ensures the identity row exists; it does not grant access by rewriting that list.
Avoid calling every seeded role a System Role (`operator` is a seeded ordinary role).

### Foundation Upgrade

The official product upgrade path: schema migration under advisory lock, then ensure of the System Role identity row.
Does not create or rewrite Users, does not reset editable roles, and does not realign System Role permissions for authz correctness.
Invoked as `python -m backend.core.upgrade` or as the first phase of `python -m backend.core.entry`.

### Site Bootstrap

First-time empty-store initialization: insert seed roles when none exist; create the initial admin User when no users exist.
Does not substitute for Foundation Upgrade schema migrate / identity ensure.
Runs from the API process lifespan (and must not be confused with Foundation Upgrade).

### Permission

A concrete allowed action expressed as `resource:action`, such as `dashboard:read`, `console:access`, `settings:read`, or `sources:read`.
Chosen only from a fixed catalog when editing Roles.
Avoid reducing it to a menu or a page label.
Avoid free-form permission strings invented in the UI.

## Platform Mechanisms

### Job

A single durable asynchronous execution with an observable lifecycle (queued → running → terminal), discriminated by kind, carrying only a generic input payload that each domain interprets.
Domains mint structure and join-detection **Jobs** only via a **Scheduled Task** (due tick or run-now); the Job record is not owned by Source and is not a Metadata business object.
API (or a **Scheduled Task**) enqueues; a Celery worker executes; operator-visible status lives on the Postgres job record.
Lifecycle stamps (`created_at`, `started_at`, `finished_at`, log line times) are **Instants**.
Successful Jobs may carry a nullable generic **Job result**; failed or cancelled Jobs leave it null.
Occupancy lost-detection is a **System Parameter** (seed 60s → `JOB_WORKER_LOST`) and assumes Beat is alive; if Beat is down, reaping stops — API alone does not clear a false `RUNNING`. Widening the window is live; tightening waits one old renew interval before the reaper uses the new cutoff.
A minted **Running Time Limit** snapshot may end the Job `failed` with `JOB_RUNNING_TIMEOUT`; a null snapshot is not limited this way. That stamp is cooperative: the worker process is not killed; the structure runner stops before catalog write.
Avoid calling it an Ingestion Job. Avoid running long work inside the Management Console API request.
Avoid treating a Job as a **Scheduled Task**, or reading Celery result/Flower as the product lifecycle.
Avoid promoting domain foreign keys into universal Job fields.
Avoid promoting kind-specific result fields (for example structure `class`) into universal Job fields.
Avoid overloading enqueue **summary** with outcome, or writing `{}` to mean “no result”.
Avoid treating a global env as the **Running Time Limit** definition, or conflating worker-lost with running-timeout.
Avoid treating **Kind execution lock** or `JOB_ALREADY_ACTIVE` as a schedule mutex, Beat skip, or schedule HTTP error.

### Kind execution lock

Metadata control that serializes same-kind structure or join-detection **Job** execution per **Source**. After claim, the runner try-acquires a lock for `structure:{source_id}` or `join_detection:{source_id}` for the whole run (collect/parse through persist). Failure ends that Job `failed` with `JOB_ALREADY_ACTIVE`. Cross-kind may overlap. Authority is the lock, not the Job table. The **Scheduled Task** always mints.
Avoid Source-wide cross-kind single-flight, Job-table collision scans, using the lock as a schedule mutex, or treating a stale Job row as still holding the lock after the worker connection is gone.

### Job result

A nullable JSON outcome written when a Job reaches a successful terminal state. The platform does not interpret the document; each `kind` supplies its envelope (structure: `class`, `counts`, `structure_diff_id`; join detection: `join_detection.v1` counters).
Avoid Celery result backend, **Management Audit Event** `result`, treating result as whether the Job succeeded, treating structure `class` as a public Job attribute, or treating join-detection `joins_upserted` as the count of pairs planned after the join-graph baseline (it is the count of rows this Job inserted). Console Job detail may show the document uninterpreted; classification is read on **Structure Diff**.

### Scheduled Task

The platform **scheduling foundation**: a cadence intent stored in Postgres that commits a next-due Instant (`next_run_at`), consumes a due tick only by minting a domain **Job**, and can be paused or **withdrawn** by the calling domain via opaque **owner_ref**.
Celery Beat reads these rows (single Beat replica). Distinct from any one **Job** instance.
A platform mechanism like **Job**, not a product domain, not a Metadata business object, and **not owned by Source** (no Source FK; scheduler never parses Source).
Operator-facing identity is a closed work kind plus target projected by a **domain facade** (`structure` and `join_detection` targeting a **Source**; `catalog_embed` with no Source target; `channel_run` targeting a **Data Channel** Scheduled node, synced by publish as a locked, undeletable row), not a Celery task name. Facades may register several schedules of each Source kind that *target* one Source; that target lives in facade/kwargs projection, not as schedule ownership. `catalog_embed` is one site schedule.
Cron wall clock uses **Schedule Timezone**; `last_run_at` is the consumed-due mint Instant, not the planned time, actual execution start, or success. `next_run_at` is one recoverable stored commitment (null when paused), not a collection of historical slot debts. A valid enabled cron commitment can be consumed once after delay or downtime; subsequent uncommitted historical slots are not backfilled. An optional **Running Time Limit** on the definition is copied onto each minted **Job**. Operator run-now enqueues without moving those fields. Observation “recent runs” joins the latest related **Jobs**.
Console operator copy, docs that name the row, and identifiers whose referent is this entity use **schedule**, not clock.
Avoid storing product schedules only in Redis Beat state or static code when operators need to change them.
Avoid treating Celery `timezone` as the business schedule zone.
Avoid treating a Scheduled Task as a Job, putting cron **on** a **Source**, or treating Source delete as an ORM cascade into schedules.
Avoid scanning schedule kwargs for `source_id` as the withdraw key (use **owner_ref**).
Avoid treating **Kind execution lock** (or the retired phrases “Source catalog-write single-flight” / “structure single-flight”) as a schedule mutex, Beat skip, or schedule HTTP conflict.
Avoid treating Scheduled Task **as** a DAG/workflow; a **Data Channel** graph lives on its **Channel Version**, and the schedule only decides when a **Channel Run** starts. Avoid treating `last_run_at` or `scheduled_for` as a **Checkpoint**.
Avoid Clock as a product noun, Console label, or identifier for this entity. Avoid renaming Instant test `Clock` / `get_clock`, cron wall-clock English, or ADR file `0025-clock-first-structure-jobs.md`.
Avoid treating stored `next_run_at` as a debt of missed ticks or computing it only on GET.
Avoid treating **Running Time Limit** as cron wall-clock or a global Job env.

### Running Time Limit

An optional positive-second bound on a **Scheduled Task** (`running_timeout_sec`) for how long a minted **Job** may stay `running`. Default, seed, and omit are null: the reaper does not mark `JOB_RUNNING_TIMEOUT`. Mint copies the value onto the Job; the reaper reads only that snapshot. PATCH of the definition does not rewrite in-flight Jobs. The stamp is cooperative (not process kill); the structure runner does not write catalog after it. Console: Running time limit.
Avoid wall-clock, timeout, clock, a global env as the definition, a platform safety cap beside the schedule field, live-reading the schedule at reap time, merging with occupancy / `JOB_WORKER_LOST`, or treating null as a hidden 3600s default.

### owner_ref

Opaque string on a **Scheduled Task** written only by a domain facade (product HTTP cannot set it). Create and withdraw must use the same literal (Metadata structure: `metadata:source:{id}`; site embed: `admin:model_services:embedding`). Null only for store-only rows. The scheduler stores and matches it; it does not parse domain meaning.

### Withdraw (schedule)

Caller asks the scheduler to delete matching definitions for an **owner_ref** and immediately terminalize unfinished **Jobs** those schedules minted (`cancelled`). Hidden, locked, and undeletable rows stay. Historical Jobs remain. Distinct from pause (`enabled=false`) and from single-row `DELETE /schedules/{id}`.
Avoid “cascade from Source”, “wait for the worker”, or scanning kwargs for Source id.

### Instant

An absolute moment on the timeline, represented as aware UTC in process, `timestamptz` in Postgres, and RFC 3339 on the wire (outbound `Z`).
Contract: [`docs/conventions-time.md`](conventions-time.md).
Avoid wall-clock local time, treating cron hour/minute as a stored Instant, or encoding a viewer’s **Display Timezone** into the Instant wire form.

### Schedule Timezone

The IANA zone that interprets **cron** wall-clock fields for every **Scheduled Task**. It is the System Parameter `schedule_timezone` (seed `UTC`), not a field of one row. Ignored for interval schedules. Not part of an **Instant** and not the Celery process timezone. The shared zone catalog is the same set **Display Timezone** stores.
Avoid storing the zone inside a timestamptz Instant, a per-schedule zone, conflating with **Display Timezone**, or assuming interval schedules shift when the zone changes.
Avoid calling **Running Time Limit** wall-clock.

### Monitoring & Jobs Workspace

The **Console Workspace** `operations` in Governance & operations (`governance-operations`). It contains `entity-monitoring`, `channel-monitoring`, `schedules` and `jobs` in that order. The two monitoring lists open at `/console/monitoring/entities` and `/console/monitoring/channels`.
Avoid treating the workspace as a product domain. Host (`host`) and Service health (`services`) belong to Platform management. Business Domains and Tags belong to Asset governance (`governance`).

## Metadata Foundation

### Source

A registered data origin whose catalog refraq owns. Slice A covers live databases (for example U9 or MES); later kinds may include static imports such as CSV.
Has a stable key, display name, `kind`, and kind-specific catalog scope (for database: engine-dialect keys inside `access` such as `database`/`schema` or `service_name`/`owner`); not a login directory.
For `kind=database`, the Source also carries `engine` and a per-engine validated `access` document (secrets and scope inside; whole document encrypted at rest). Non-database kinds may omit those fields.
Who may open a Source is **Source Membership** at a **Source Access Level**, intersected with the caller's **Role**.
Avoid calling it Identity Source or Client. Avoid assuming every Source is an enterprise application. Avoid treating reachability as a separate reusable entity. Avoid fixed top-level `database_name` / `schema_filter` beside `access`.

### Capture Precheck

A read-only observation of whether a database **Source** currently exposes the engine facts capture needs. It uses the same catalog queries as the engine capture profile and groups them into four stages: connection and catalog scope, capture account, server and change log, and table capture. Each fact is pass, fail, blocked, or not applicable. A fact the login cannot read is fail, and its action names the missing grant. Blocked means an earlier fact failed, so this fact was not judged. The result is not stored.
Avoid treating it as capture readiness, qualification, component availability, or a substitute for the runtime profile. Avoid enabling CDC, publications, supplemental logging, or grants from the check.

### Source Membership

A binding of one subject (`user`, `role`, or `group`) to one target (one **Source**, or every Source) at one **Source Access Level**. One subject has at most one membership per target. The row lives in the metadata database. A missing subject grants nothing and is still listed as missing.
The effective level on a Source is the highest match among the User, the User's **Role**, and each **User Group** the User belongs to, on that Source or on every Source. Effective permissions are the Role's permissions intersected with that level's keys.
`sources:access_manage` creates, changes, and deletes memberships. A `maintainer` on that Source may list them. `super_admin` is `maintainer` on every Source by identity and has no stored row.
Avoid Grant, Authorization Scope, or Visibility Set as the name. Avoid a second Role. Avoid access below the Source. Avoid a maintainer adding or changing members.

### Source Access Level

The closed ladder `viewer` < `steward` < `maintainer` attached to a **Source Membership**.
`viewer` allows `sources:read`, `metadata:read`, `catalog:sample`, and `query:run`. `steward` adds `metadata:write`. `maintainer` adds `sources:write`, `jobs:read` and `jobs:run`.
No membership means no level, and a route for that Source answers with the resource's not-found code. A level that does not allow the needed key is forbidden, except Job get, logs, and cancel, and schedule GET, which use the resource not-found code when the caller lacks `jobs:read` for observation or `jobs:run` for cancellation on the stamp. The level never adds a key the **Role** lacks. `sources:access_manage` is not a level.
Avoid Authorization Scope, object-level ACL, or a per-Catalog-Object level as the name.

### Structure Diff

A persisted record of structural changes committed by one successful structure **Job**, belonging to exactly one **Source**. Full locators live here; Job result holds only class, counts, and the Diff id.
Avoid Catalog Snapshot, Drift entity, Job child table, using the Diff as the live catalog, or treating Diff `class` as a Job list or detail field.

### Catalog Object

A collected structural unit (table, view, materialized view, or equivalent) under exactly one Source, including columns, constraints when collected, and optional DDL.
Avoid calling a Catalog Object a Data Product or Business Entity.
Avoid treating catalog identity as anything other than Source-scoped.

### Current catalog

The live Catalog Objects under a Source after the last successful structure Job, including tombstones (`is_present=false`). Authoritative; not versioned per Job.
The Per-Source object list pages this set as summaries (optional literal substring on schema, technical name, or business name; optional filter on **Object Semantics** readiness). Columns, foreign keys, indexes, and DDL are not part of that list projection.
Avoid Catalog Snapshot; avoid treating **Structure Diff** as the live catalog; avoid requiring a search query to page a Source's objects; avoid matching locator or business description on list `q`.

### Locator

A readable unique key addressing a Source (`src/…`), Catalog Object (`obj/…`), or column (`col/…`).
Derived from natural keys; MCP is locator-first; HTTP echoes `locator_key` on responses.
Avoid treating it as a second identity or requiring agents to use opaque surrogate ids.

### Object Semantics

Business meaning fields on a Catalog Object (name, description, category, grain, business primary key, evidence, open questions, and readiness).
Every field must pass the ADR 0015 admission criteria; time/status semantics, relation summary, and confidence were removed by that ADR.
Avoid inventing meaning without evidence; persist open questions instead.
Avoid electing one "primary" column out of several of the same kind at object level — that is a use-time choice, not a source fact.

### Semantic Type

Optional free-text annotation on a column's `column_semantics.semantic_type`.
A closed vocabulary and derived completeness gaps are deferred until a concrete reader exists (ADR 0016).
Several columns on one object may each describe a time axis; there is no elected primary axis.
Avoid re-introducing object-level primary time or status fields.
Avoid conflating with **Normalized Type**.

### Normalized Type

A closed coarse physical type on a catalog column (`string` | `integer` | `number` | `decimal` | `boolean` | `date` | `timestamp` | `time` | `interval` | `binary` | `json` | `array` | `unknown`). On a database-kind Source it is assigned by a **Type Mapping** for that `engine` and native type. The value on a column is the snapshot from the last successful structure **Job**, not a live lookup. `number` is approximate; `decimal` is exact. Precision is not part of the Type Mapping identity; on a catalog column it stays in native `data_type`.
`type_changed` on a **Structure Diff** compares native `data_type` strings, not Normalized Type.
Avoid replacing native `data_type`; avoid **Semantic Type**; avoid treating Normalized Type as MCP catalog payload; avoid folding `decimal` back into `number`.

### Type Mapping

A global rule that assigns one **Normalized Type** to one native type of one `engine` (ADR 0024). Unique on `(engine, native type)`. The native type is parameter-free: `varchar(50)` and `varchar(100)` share one mapping; aliases such as `varchar` and `character varying` are distinct. Product seed mappings are immutable. A structure **Job** records a mapping with `unknown` when it first sees a native type that has no row. Console Module `type-mappings` lists mappings and may PATCH a non-seed row (`metadata:read` / `metadata:write`); no CREATE or DELETE.
Avoid Source-local type override; avoid a code dict or sqlglot DType as the catalog; avoid treating Type Mapping as per-operator personalization of product seeds.

### Type Mapping Origin

Whether a **Type Mapping** is the product seed (`product`), was recorded by a structure **Job** (`job`), or was assigned by an operator as gap-fill (`user`).
Avoid **Semantic Source**, **Join Origin**, treating origin as an audit log, or treating origin as per-Source personalization.

### Enum Catalog

Discrete `{ code, label, description }` entries on a column when evidenced.
Avoid unconstrained free-form maps without codes. Avoid **Dictionary**, which is an authored shared list referenced by an entity attribute.

### Semantic Source

Provenance tag on semantics writes (`mcp`, `user_input`).
Records the last write; field-level MCP protection is deferred (ADR 0014).
Avoid conflating with **Source** (data origin) or **Identity Source**.

### Join Origin

First attester of a directed column pair, recorded on the **Join Change** create event: `foreign_key`, `sql_lineage`, `human`, or `mcp`. Not a column on the live join row. Not a rank and not the current witness.
`sql_lineage` is a discovered SQL attestation, not a claim that current DDL still contains the join.
Avoid storing Join Origin on `catalog_joins`; treating origin as authority, precedence, last-writer, or “FK still present”; encoding **Join Rejection** as an origin value.

### Model Service

A site-wide operator-managed external model endpoint (purpose + protocol). The embedding purpose is one shared call used by Catalog Search and by Entity semantic search. Generation identifies the embedding space for both. Each domain keeps its own index ready bit: Catalog readiness is `catalog_index_state`, and Entity readiness is `entity_index_state`. The purpose row's `ready` column is still written when a Catalog sweep publishes; Catalog Search does not read it. Not a **System Parameter**, not a **Source**, and not an **Identity Provider**.
Console operator copy labels set-in-use **Enable**. Status remains **In use**. Enable is not open.
Avoid env as the embeddings home; treating the URL as a System Parameter; a second object type for LLM; treating Enable as open; treating the purpose `ready` column as Catalog readiness or as Entity readiness.

### Catalog Search

Cross-Source object and column search by required non-empty query. Empty or whitespace-only query is `CATALOG_SEARCH_QUERY_REQUIRED` on HTTP and MCP. Complete state is vector nearest-neighbor when an embedding **Model Service** is in use, the purpose is not closed, and ready is true; otherwise the path is the portable lexical ladder (process state) (ADR 0043 / 0039). `source_id` and `object_type` bind both paths. Each page names its path (`rank_mode`: `vector` or `lexical`). A failed query embed or neighbor score is a Problem Code, not a silent lexical page. Envelope is **Top-K Read** (no `total`). HTTP and MCP share that rank. Join Path `q` / `query_text` ranks the reachable set; it is not a catalog-wide Search that then tries BFS (ADR 0044).
Avoid treating Per-Source list `q` as Catalog Search; avoid FTS as the ranking authority; avoid a second MCP-only rank; avoid treating exact-name first place as a Search guarantee (use locator resolve).

### Semantics Change

An append-only ledger of applied object or column semantics writes on a Catalog Object: field name, old value, new value, `semantic_source`, actor, Instant (ADR 0038). Visible on catalog object detail, `GET /objects/{id}/semantics-changes`, and MCP `list_semantics_changes`. Last write still wins; the ledger does not lock or restore.
Avoid **Join Change**; avoid **Management Audit Event** as the object-side history; avoid field-level overwrite protection.

### Join Change

An append-only fact ledger on a directed column pair: create (includes first attester / **Join Origin**), human/MCP amend, **Join Rejection**, restore. Not a **Management Audit Event** and not a **Structure Diff**. List, **Join Path**, and public join HTTP do not read it. There is no PAT/MCP resource. A collected FK disappearing is recorded on **Structure Diff** (`fk_removed`) and Current catalog foreign keys; it does not append here and does not mutate the join row. Join detection does not append when the pair already has a row.
Avoid appending “still seen” or SQL corroboration; writing automatic lineage into **Management Audit Event**; stuffing join lineage into **Structure Diff**; recording FK-gone as a join-row reclaim or delete; joining **Join Change** on catalog list or path reads.

### Join Rejection

A durable operator judgment that a directed column pair carries no relationship. Stored as `rejected_at` (and `rejected_by_user_id`) on the unique join row; evidence stays. Rejected pairs are omitted from **Join Path**. List endpoints include rejected rows by default. Single HTTP/MCP create or amend on a rejected pair is refused. Batch create / `upsert_joins` report rejected pairs without restoring. Automatic Jobs skip an existing row, including a rejected one. A later collected FK does not restore. FK collection and Structure Diff are unaffected.
Avoid a second uniqueness table, implicit revive by upsert or by structure seeing a FK, treating rejection as a delete, or writing **Join Rejection** because a collected FK disappeared.

### Join Path

A multi-hop chain of join edges discovered by graph search between objects or columns. It walks a join when endpoint columns are present and the pair is not rejected.
Avoid guessing paths from column-name similarity alone. Avoid walking rejected joins as relationships. Avoid gating the path on current FK, SQL discovery, User create, or **Join Origin**.

### Catalog Sample

A first-class live peek of rows for one Catalog Object: structured filters and offset/limit pagination, platform-compiled dialect SQL, readonly execution guards.
Permission: `catalog:sample`. Not an Explore, not Controlled Query UI sugar, and not an MCP tool in this phase.

### Controlled Query

Caller-submitted single read-only SQL against a Source, guarded by platform AST allowlist, timeout, row cap, and audit.
Permission: `query:run`. Distinct from Catalog Sample.

### Data Access Workspace

The **Console Workspace** `data-access` in Data products (`data-products`). It contains `sources`, `catalog`, `mirrors` and `type-mappings` in that order.
Avoid treating the workspace as the Metadata domain. **Job** and **Scheduled Task** belong to the **Monitoring & Jobs Workspace**, even when a Source links to its schedules.

### Management Audit Event

A persisted record of a sensitive management-plane action (who, when, resource, action, result) for metadata and related credentials.
Avoid treating it as a full platform SIEM or a substitute for application access logs.

## Business Domain

### Business Domain

An architecture boundary container (`dom_` plus 12 lowercase hex characters) organized as an unlimited-depth tree (`parent_id` adjacency list) that owns **Business Entity** and **Data Channel** assets by single-ownership assignment. It exists and is in effect upon creation; any node may own assets directly. Rules: `docs/business-domains.md`.
Avoid using it as a permission boundary or **Entity Access Control** scope, storing an owner, status, lifecycle, icon, color, or `code` on it, or modeling pipelines or `channel -> domain -> entity` flow through it.

### Uncategorized

The state of a **Business Entity** or **Data Channel** that has no assigned **Business Domain** (`domain_id IS NULL`), and the corresponding Console inbox for reviewing and bulk-assigning unassigned records.
Avoid creating a synthetic domain row for unassigned records.

### Domain Relations

The directed dependency and cross-domain coupling view (`GET /domains/{id}/relations`) for a **Business Domain** (optionally including descendants), showing current-version **Entity Reference**s, **Data Channel** read/write edges, and `action.call_channel` edges.
Avoid "Domain Panorama", swimlanes, pipeline columns, or nested subdomain boxes.

### Domain Landscape

The interactive overview on `/console/domains` that groups visible **Business Entity** and **Data Channel** assets by **Business Domain** hierarchy, includes **Uncategorized** assets and isolated assets, and shows directed relationships between individual assets.
Avoid aggregating landscape edges by domain pair.

### Domain Transfer

A single-transaction operation (`POST /domains/{id}/transfer`) that moves direct child domains, direct **Business Entity** records, and direct **Data Channel** records from a source **Business Domain** to a target domain or **Uncategorized**, optionally deleting the source afterwards.
Avoid merging or renaming colliding child domains, or moving transitive descendants independently of their parent.

## Entity Layer

### Business Entity

A definition of a reusable business thing (material, supplier, inventory fact), identified by an immutable `table_name` that spans all its **Entity Version**s and is the stem view name in the entity database. Authoring one requires business meaning and not only a shape: name and description. Each attribute has one **Attribute Type** and that type's configuration, and may be marked `unique`, `indexed`, and, for at most one attribute, the version's **Business Key**. The Entity Table carries a platform `row_id` identity column that is not that business identity. **Inbound Reference**s are derived and are not attributes.
Permissions: `entity:read` / `entity:write` / `entity:write_assigned` / `entity:create` / `entity:drop_table` (definition); `entity:access_manage` / `entity:access_manage_assigned` (**Entity Access Control**); `entity:membership_manage` (**Entity Membership**); `entity:data_read` / `entity:data_write` (**Entity Data API** master switches).
Avoid calling it a **Catalog Object**, a Data Product, or a Serving output. Avoid putting source bindings, extract SQL, transforms, or lineage on the definition — those belong to a **Data Channel**. Avoid putting the `object_category` closed set on the Entity. Avoid treating `row_id` as a **Data Channel** match key. Avoid a link table or a relationship-entity subtype; a many-to-many is an ordinary Business Entity with two **Entity Reference**s. Avoid many-to-one, one-to-many, and many2one as names. Avoid **Join** and **Enum Catalog** as the home of entity references or dictionaries. Avoid hierarchy and inheritance between Business Entities. Avoid typing an attribute with **Normalized Type**.

### Entity Monitoring

The read-only assessment of **Business Entity** service, freshness, volume, structure, quality, and lineage. The `entity-monitoring` module in the **Monitoring & Jobs Workspace** opens fleet and detail pages at `/console/monitoring/entities` and `/console/monitoring/entities/:id`. Rules: `docs/business-entity-monitoring.md`.
Avoid treating monitoring access as permission to inspect **Entity Access Log** evidence.

### Entity Data API

The **Data API** for consuming published **Business Entity** data. The public path `/api/data/v1` maps to `/data/v1` on the API process. Callers discover Business Domains and readable Entities, then use immutable `table_name` for head schema, dictionary codes, and synchronous row reads and writes. Authentication is a Session, a **User PAT**, or a **Delegated Access Token** for `data_api` (`{origin}/api/data`). `entity:data_read` and `entity:data_write` are master switches; **Access Grant**s control what callers see and write, and reads go through their **Profile View**. Contract: `docs/api-contracts-entity-data.md`.
Avoid naming it Entity Consumer API, Entity Row API, a "consume" service, or Serving. Avoid conflating it with the definition API (`entity:read` / `entity:write`), with a **Data Channel**, with ISC `/v1/serving`, or with a **Client** principal. Avoid `entity:consume` / `entity:consume_write` as Permission keys.

### Entity MCP endpoint

The read-only MCP port for **Business Entity** data: Console-origin path `/mcp/entity`, User PAT (`rfq_pat_`) or an `/mcp/entity`-bound Delegated Access Token (`rfq_oat_`) in the HTTP `Authorization` header, Streamable HTTP, process role `entity_mcp`. Nine tools require `entity:data_read` and, where a row or name is read, an effective `read` **Access Grant**. Row tools and read-only SQL read through the caller's **Profile View**. `search_entities` ranks serving definitions the caller can read by cosine similarity and stays outside the admission pool. It is not a Metadata MCP tool. Contract: `docs/api-contracts-entity-mcp.md`.
Avoid confusing it with the Metadata **MCP endpoint** (`/mcp/metadata`), a Session-authenticated Console API, a write or authoring surface, a tool argument named `authorization`, or natural-language SQL.

### Attribute Type

The closed set of classes that define one attribute of a **Business Entity**: `string`, `text`, `integer`, `decimal`, `number`, `boolean`, `date`, `timestamp`, `time`, `json`, `dictionary`, `reference`, `user`. Each class owns its configuration. `json` is a JSON document with an empty configuration; a JSON array is a value of that type. `user` holds one **User** id. Every attribute also carries a server-assigned `attribute_id` that stays stable across versions while the name is unchanged. `required`, `unique`, `indexed`, and `business_key` are facts of every attribute.
Avoid **Normalized Type**, **Semantic Type**, a JSON Schema or OpenAPI format, `array` as its own class, a unit or quantity on `decimal`, a cardinality on `reference`, and treating `dictionary` as a constraint on `string` or `integer`.

### Access Pattern

An attribute can support `exact`, `range`, `prefix`, or `contains` lookup. The definition records the author's declaration. The effective patterns also include `exact` for every **Business Key** and `prefix` for a string Business Key. The legacy `indexed` flag implies `exact` when the declaration is empty.
Avoid copying effective patterns from a query schema into an editable definition.

### Dictionary

A shared, operator-authored set of codes that a `dictionary` **Attribute Type** references by id. Codes are strings with an optional label. Publish snapshots the active codes into that version's CHECK. The list is not altered into a published table.
Avoid **Enum Catalog**, a database enum type, **Normalized Type**, an inline list on the attribute, declaring one on `string` or `integer`, and an integer code kind.

### Tag

A platform-scoped vocabulary record for one word. The name lives only on the Tag. The stored display name is the precis-i18n `NicknameCasePreserved` enforcement of the operator's input, and uniqueness is the `NicknameCaseMapped` enforcement of that same input. It is not a **Business Entity**, not a **Dictionary**, not a **User Group**, and not a Catalog Object category.
Avoid a color, an owner, a folder, or a certificate on the Tag, copying the nickname profile into the browser or into SQL, and treating a Tag as a label stored on each record.

### Saved Filter

A named list query belonging to one **User**, for the Entity list or the Channel list. Choosing one makes the next visit from that list's navigation entry open on it. An address that already carries a query stays as the sender saw it. The server stores the query and does not run it. It is not a Tag assignment.
Avoid a database view, a **System Parameter**, an Account Center preference, and an organization-wide default view.

### Attribute Dictionary

The binding from a `dictionary` attribute to one **Dictionary**. The attribute stores `dictionary_id` only. The codes live on the Dictionary, and a publish snapshot fixes the CHECK.
Avoid **Enum Catalog**, a database enum type, **Normalized Type**, an inline `entries` list, declaring one on `string` or `integer`, and an integer code kind.

### Entity Reference

An attribute whose **Attribute Type** is `reference`. It names a target Business Entity by entity id and stores that target's **Business Key** value, snapshotted at publish. The target may be the same entity. A stored value may not resolve. It is not a **Normalized Type** and not a database foreign key.
Avoid many-to-one, many2one, **Join**, **Inbound Reference** as something the author saves, a `kind` beside the type, storing `row_id`, and a foreign key constraint.

### Business Key

The single attribute of an **Entity Version** marked `business_key`. It is `string` or `integer`, and the author sets `unique` and `required` on it. An **Entity Reference** stores that value. The **Entity Data API** may address a row by it, and it is the default match key of a **Data Channel** write node, which may instead name any other `unique` attribute. A version may declare none. `row_id` is not a Business Key and never a match key.
Avoid a second business key on the same version, a composite key, treating `row_id` as the business identity, and implying `unique` or `required` when the flag is set.

### Title Attribute

An optional attribute name (`title_attribute`) on a **Business Entity** that names one `string` or `text` attribute of the Entity's serving head (or current version when never published) used by display surfaces to label rows alongside or ahead of the **Business Key**. Unlike shape attributes, `title_attribute` is Entity-level metadata rather than physical table DDL and can be changed on a published Entity without opening a new version.
Avoid storing it as a foreign key or physical column property, pointing it at a `reference` or non-text attribute, or requiring a new version publish to change it.

### Inbound Reference

A read-only fact that another **Business Entity**'s current version has an **Entity Reference** aimed at this one. It carries that entity's id and `table_name`, and the attribute name. Not an attribute, not saved, and not named on this entity.
Avoid one-to-many, one2many, treating it as part of the saved shape, and counting a historical version as current.

### Entity Version

One shape of a **Business Entity**, owning exactly one **Entity Table**. A version stores `unpublished` / `publishing` / `published`. An unpublished current version may save any valid shape. Publish creates that version's table and locks the version; a version is published at most once. The next change after publish opens a new unpublished version. A version is **superseded** when a newer version exists. Supersession is derived. A version is not deleted independently; delete of a never-published definition is Entity-level.
Avoid treating a version as a byte-exact frozen shape, ALTERing a published table, sharing one Entity Table across versions, or reading the version as a data-refresh generation.

### Entity Table

The physical table refraq creates from a **Business Entity** definition, in the refraq-owned entity database declared separately from the metadata database. The Entity `table_name` is a view of the latest published version that still has a table. Each version's physical table name is the stem, `__v`, the version number, `__`, and that version's 16-hexadecimal-digit id, and is not renamed when a successor publishes. The application keeps that name within 63 characters by shortening the stem from the right when the suffix would not fit, and writes a table comment of the full stem only then. `table_name` is character-set and length constrained to the engine identifier limit. A superseded version is not a product write target. Every table carries `row_id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY`; each attribute becomes one remaining column, with optional UNIQUE constraints and non-unique indexes. An **Entity Reference** column follows the snapshotted target **Business Key** (`VARCHAR(max_length)` or `BIGINT`). An **Inbound Reference** is not a column.
Created empty by **Publish**; rows arrive from a **Data Channel** and/or the **Entity Data API**. The definition lands before the table exists: publish is an explicit **Job** and no transaction spans the two databases. Publish status is stored; `table_present` is derived from the attribute-set snapshot. Dropping one is a destructive act behind `entity:drop_table`, permitted on a published version that is not the metadata head, or on the head after the Entity is deprecated, and is refused while the table holds rows.
Avoid creating it inside a **Source** (Sources stay read-only origins), placing it in the metadata database, collecting it as a Catalog Object, auto-suffixing around a name collision, reading an empty table as a failed publish, or using `row_id` as a **Data Channel** match key.

## Entity Access

### Entity Membership

A binding of one subject (`user`, `role`, or `group`) to one **Business Entity** with an independent capability set: `definition` and/or `access_policy`. One subject has at most one membership per Entity. The row lives in the metadata database. A missing subject grants nothing and is still listed as missing.
Effective capabilities on an Entity are the union of memberships that match the User, the User's **Role**, and each **User Group** the User belongs to, and only when the matching Role switch is present. Site-wide `entity:write` or `entity:access_manage` is not narrowed by a membership. `entity:membership_manage` creates, changes, and deletes memberships. A definition or policy manager on that Entity may list them.
Avoid Source Membership, Access Grant, or a second Role as the name. Avoid a capability level. Avoid treating a membership as a data grant.

### Entity Access Control

The rules that decide which rows of a **Business Entity** a User reads or writes, which attributes exist for that User, and how each cell is presented. Default deny; enforced inside the entity database through **Profile View**s and a signed access context, the same for every Entity data surface. Rules: `docs/business-entity-access.md`.
Avoid ACL, data permission, or Authorization Scope as the name; avoid treating `entity:data_read` as access to any Entity's data by itself; avoid application-side row filtering as the enforcement layer.

### User Group

A named set of **User**s, many-to-many, that **Access Grant**s and **Access Restriction**s may name. It carries no **Permission** and no **Role**. Managed under `users:read` / `users:write`.
Avoid department, organization, team, or a second Role; avoid synchronizing it from an Identity Provider.

### Subject Attribute

A centrally defined typed key (`string`, `integer`, `date`, `dictionary`, `user`; single- or multi-valued) whose values are set on Users and **User Group**s and compared by row rules. A User's effective values are its own values united with its groups' values.
Avoid Principal Attribute, user profile field, claim, or treating a Subject Attribute as a Permission.

### Presentation Ladder

The per-attribute, totally ordered list of presentation levels, most revealing first: `clear`, then masks. Profiles pick one level per column; merging takes the more revealing level; a restriction ceiling caps it.
Avoid treating masks as a fixed global hierarchy or a hidden level; absence from a profile is hiding.

### Access Profile

A per-Entity fixed set of columns with one presentation level each, independent of rows. Copyable from another Entity; not shared by reference.
Avoid calling it a view, a role, or a column grant.

### Access Grant

A permissive binding of one subject (User, Role, or **User Group**) to one **Access Profile**, a row rule, actions (`read`, `write`, `export`, `mcp_query`), status, and an optional expiry, on one Business Entity.
Avoid Grant (the Permission × scope binding), policy, or ACL entry; avoid granting columns directly.

### Access Restriction

A restrictive rule on one Business Entity that applies to all, listed, or all-but-listed subjects: an extra row rule ANDed onto every grant, denied columns, and presentation ceilings. Overrides grants.
Avoid deny grant or negative permission.

### Profile View

A `security_barrier` view in the entity database for the head of one Business Entity and one profile combination. Its columns are the shape; its guards check the request's signed access context per grant. Every Entity data read goes through one.
Avoid stem view, exposure view per User, or a view per Role.

### Coupled Union

The merge rule for several effective grants: a cell is shown only at a level that one single grant reveals for both its row and its column; cells no grant covers are withheld (NULL, listed in `__withheld`).
Avoid naive union of rows and columns, intersection, or priority ordering.

### Narrowing

Restricting a request to the grants that one of the caller's own identities (direct, Role, or one User Group) contributes. Only reduces. The Console names it "view as".
Avoid impersonation, role switching that adds access, or previewing another subject.

### Entity Access Log

The application-level record of Entity data access that reaches the access decision: Entity Data API requests, Data Channel row reads and writes (`channel-read`, `channel-write`), an access preview that returns rows (verb `preview`), and Entity MCP `describe_entity` and `list_dictionary_codes` (verb `schema`), `get_row` and `query_rows` (verbs `get` and `query`), and `run_sql` (verb `sql`, one record per referenced Entity). `validate_sql` writes no record. Each record names who, which grants, which Profile View, which revision, and the outcome. For Bearer calls, `pat_id` stores the User PAT id or Delegated Access Token id. Verb `sql` also stores `sql_sha256` and a 200-character `statement_summary` of the submitted SQL. Retention is a **System Parameter**.
Avoid **Management Audit Event** for data access. Avoid treating the log as a full statement store: the summary is bounded, and the bound SQL is not stored.

## Data Channel

### Data Channel

The product domain of user-orchestrated, versioned data workflows, and one such workflow. A Data Channel is a graph of trigger, read, transform, volume, state, write, and action nodes joined by edges that order execution. It owns the mapping, transform, and lineage that a **Business Entity** definition does not carry, and one Data Channel may write several **Entity Table**s. Its draft is edited freely. Unattended triggers run only a published **Channel Version**. An on-demand **Channel Run** may execute a frozen draft and still writes Entity Tables. The author orchestrates increments, deletes, concurrency, checkpoint policy, and error handling with nodes; the platform does not derive them. Write nodes are safe to re-execute. An `active` switch outside versions decides whether schedules and event triggers fire. A delivery target outside the Entity Table is another write target kind on this domain, not a second write implementation. Rules: `docs/business-data-channel.md`.
Avoid conflating it with **Job** or **Scheduled Task**, or with structure collection (which reads a **Source** into the catalog). Avoid "one declared target table". Avoid platform-derived dirty keys, grain checks, or fan-out thresholds as Data Channel behaviour. Avoid an execution lock as a platform guarantee. Avoid a general automation engine. Network access belongs only to the **Webhook** node, the **Email Account** node, and `action.http`. The Code sandbox has no network. An **Inbound Trigger** is not outbound network access. Avoid an Entity-only name. Avoid reading "channel load" as request load in the load-shedding sense. Avoid treating the **Entity Data API** as a Data Channel, and avoid "Ingestion Job" or "sync task". Avoid treating an edge as a carrier of rows.

### Channel Version

One immutable published graph of a **Data Channel**, numbered from 1 per channel. Publish copies the draft into a new version; editing the draft never changes a version. Node ids are stable across versions. An unattended **Channel Run**, and an on-demand run with target `published`, executes the current published version resolved when it starts and records which one, unless the Job pins a version. A pinned run executes that version and does not follow a newer one.
Avoid **Entity Version**, a mutable published graph, and an unattended trigger running a draft.

### Channel Monitoring

The read-only assessment of whether a **Data Channel** needs a person now. Four pillars — Runs, Cadence, Checkpoint, and Admission — share one status vocabulary: `healthy`, `attention`, `unhealthy`, and `unknown`. Overall status ignores pillars that do not apply. A selected history window does not change that status. Rules: `docs/business-channel-monitoring.md`.
The `channel-monitoring` module in the **Monitoring & Jobs Workspace** opens fleet and detail pages at `/console/monitoring/channels` and `/console/monitoring/channels/:id`.
Avoid using a count of failures inside a long window as the current status. Avoid "execution" for the whole channel, "watermark" for a **Checkpoint**, and "trial" or "dry run" for a draft **Channel Run**.

### Channel Run

One run of a **Data Channel**: exactly one **Job** of kind `channel_run`, executed in one worker child process, entered at the trigger node that minted it. An on-demand run may name a stop node and then execute only that node's ancestor closure, including the node. There is no separate testing action and no pinned output. Every node the run reaches performs its normal effects. User cancel kills the worker child process. Runs may target a frozen draft or the published version and may overlap; there is no execution lock. A run ends `succeeded` (outcome `completed` or `skipped`), `failed`, or `cancelled`; a newer published version cancels runs still executing an older published version and does not cancel a `draft` run or a run pinned to a version. A rerun of a failed published run is a new Job pinned to that version. The run stores the graph it executed, the **Expression Context** it evaluated with, each node execution's output and **Execution Input**, and each **Container Round**. The channel's keeping settings may delete that record and the Job after the run is terminal. A cancelled run stays.
Avoid Ingestion Job, sync job, a Scheduled Task, in-place retry, and **Kind execution lock** or `JOB_ALREADY_ACTIVE` for this kind. Avoid "execution" for the whole run; one node's step inside a run is a node execution. Avoid a dry-run interpretation: every node the run reaches performs its normal effects. Avoid a separate testing action and a pinned output that skips execution.

### Inbound Trigger

A **Data Channel** trigger (`trigger.inbound`) that publishes one path. A third party calls that path, and an accepted call starts one **Channel Run**. The trigger names an **Inbound Credential**. The graph does not hold the secret. The path answers only while the published version that registered it is current, and editing the draft does not move it.
Avoid **Webhook**, an outbound call, a **User Session**, a **User PAT**, and a second trigger beside it.

### Inbound Credential

A site-wide secret an **Inbound Trigger** names. The secret is not returned by the API. Deleting one that a Data Channel draft or latest published **Channel Version** still names is refused. The credential has no URL of its own.
Avoid **HTTP Account**, a **Webhook** bearer secret, a secret stored on the graph, and a per-channel catalog.

### Respond

A **Data Channel** action node (`action.respond`) that builds the HTTP response for an **Inbound Trigger** waiting on the run. The first execution that produces the caller's response is the one that was sent. A later execution is recorded and does not replace it.
Avoid **Webhook**, an HTTP request node, and a second public URL.

### Inbound Rejection

A record of one request an **Inbound Trigger** refused. It is not a **Channel Run**. A repeat that receives an answer already stored is counted and is not one of these records.
Avoid a **Channel Run**, a **Management Audit Event**, and a log of accepted calls.

### Sub Data Channel

A **Data Channel** whose single trigger is a **Sub-channel Trigger** (`trigger.subchannel`). It keeps the full Data Channel lifecycle, versions, **Channel Variable**s, **Checkpoint**s, concurrency policy, run retention settings, error workflow, and standalone test runs, and is invoked synchronously by **Call Channel** (`action.call_channel`) from another Data Channel.
Avoid a second workflow resource type, a copy-pasted node macro, an asynchronous fire-and-forget queue dispatch, or sharing `self`, **Channel Variable**s, or **Run Variable**s with its caller.

### Sub-channel Trigger

A **Data Channel** trigger (`trigger.subchannel`) that declares a typed input parameter contract (`string`, `integer`, `number`, `boolean`, `object`, `array`, or `dataset`) and an optional `sample_input` object for on-demand editor runs.
Avoid **Inbound Trigger**, **Manual** trigger, or untyped passthrough of undeclared caller keys.

### Call Channel

A **Data Channel** action node (`action.call_channel`) that invokes a published **Sub Data Channel** synchronously in the current worker process, creating a child **Channel Run** (`trigger_kind` `subchannel`) and returning `{job_id, channel_id, version, outcome, result}`. Within one root run, the first resolution of a target channel fixes that published version number for later calls to the same channel in that run.
Avoid calling a draft, calling a channel whose published trigger is not `trigger.subchannel`, or forming a static or runtime call cycle.

### Return

A **Data Channel** action node (`action.return`) valid only when the graph's trigger is `trigger.subchannel`. It evaluates one template expression (any JSON value or a **Dataset Reference**) and stores the result returned to a **Call Channel** caller. Omitting Return, or executing no Return node, yields `result: null`.
Avoid **Respond** (`action.respond`, which builds an HTTP response for an **Inbound Trigger**) and early-exit control flow that skips sibling branches.

### Channel Note

Explanatory text on a **Data Channel** graph. It has an id, a canvas position, a size, and text. It is saved with the draft and published with the **Channel Version**. It has no effect on execution or validation.
Avoid treating it as a node, an edge, a port, or a configuration value an expression can read.

### For

A **Data Channel** volume node that contains a **Loop Body**. A node is inside that For when its `parent` is the For's node id. A nested For's children belong to the inner For. The For runs the body once per element of a JSON array. Its ports are the input `main` and the outputs `each` and `done`. While a round runs, the body reads `{current, index, count}` from the For. The stored output is `{current, index, count, iterations}`. Each `iterations` object is keyed by the **Node Ref** of each body node that ran on that element, sorted by `ref`, and the value is that node's output. The For fails when the UTF-8 byte length of the compact JSON of `iterations` exceeds 16 MiB.
Avoid a loop-back port, a `loop` input, a `results` field, a legal cycle through the For, and naming a body node from a node reached by `done`.

### Until

A **Data Channel** volume container. A node is inside that Until when its `parent` is the Until's node id. Configuration is the boolean template `until` and the required integer `max_iterations` from 1 to 100000, with no default. The Until runs its **Loop Body** once per round until `until` is true. Its ports are the input `main` and the outputs `each` and `done`. During a round the body reads `{previous, index}`. The stored output is `{index, count, last}` and has no `previous`. `last` is the final round's body outputs. A **Container Round** records `{index}` when the round starts and, after the condition is evaluated, `until` as `{value}` or `{error: {code, message}}`. `previous` is not on the round. The Until fails with `CHANNEL_UNTIL_MAX_ITERATIONS` when `max_iterations` rounds finish and `until` is still false. It does not fail with `CHANNEL_ITERATION_VOLUME_EXCEEDED`.
Avoid a loop-back port, a `loop` input, a back edge, a duration field, and a `previous` field on the stored output or the Container Round.

### Loop Body

The direct child nodes of one container (**For**, Batch Read, or **Until**): every node whose `parent` is that container. Membership is that `parent`, not the set of nodes reachable from a port. An edge may enter the body only from that container's `each` output. `done` connects only to a node outside the body. An edge that crosses the frame is illegal in either direction. A body node's canvas position is relative to the container's frame. The frame's size is derived from those positions, with a margin and a minimum size, and is not stored.
Avoid a return edge into the container, and storing null for a body node that did not run.

### Node Ref

The Python identifier on a **Data Channel** node, unique in the graph, generated when the node is created and editable. An expression reads that node's output as `self.<ref>.output`. The same output is `self.nodes["<node name>"].output`.
Avoid using the node id as the expression name, and a `ref` that is not an identifier.

### Expression Context

The name `self` visible to a **Data Channel** template expression: node outputs by **Node Ref** or by node name, plus `self.channel`, `self.run`, and `self.platform`. `self.platform` includes the site name, the **Schedule Timezone**, the run start instant, and **System Parameter** values, all read-only. **Global Variable**, **Channel Variable**, and **Run Variable** values are read and written by a node, not by `self`. There is no current-row name.
Avoid `item` as an implicit current row, credentials in the context, and naming another channel's run data.

### Template Field

A **Data Channel** configuration value stored as text. `{{ }}` marks a calculation. Text with no calculation is static data, and the field's declared value type is what that text must become.
Avoid requiring `{{ }}` around static JSON, and a separate literal mode.

### Output View

How a **Data Channel** node type says its stored success output is shown. `kind` is `record`, `rows`, `dataset`, `counts`, `container`, or `value`. `rows` or `dataset` names the payload key when the kind uses one. When `kind` is `container`, `item` names the round-step key that holds that round's data. `metrics` lists the top-level measure keys, in display order. The `error` output `{code, message, detail}` has no Output View. Rules: `docs/business-data-channel.md`.
Avoid a per-type rendering exception, a JSON dump of every output, and treating a metric key as a row of data.

### Execution Input

The template values one node execution evaluated, keyed by configuration path. A path is dot-separated, and a list index is a numeric segment. Each stored list keeps its first 100 elements, and the original length of each list is kept by path, including a list that was not shortened. An execution may have no Execution Input.
Avoid reading an ancestor's stored output as this node's input, and storing a rendered list without the 100-element cap.

### Container Round

The record a **For**, a Batch Read, or an **Until** writes at the start of one round. A For records `{current, index, count}`, the step the body reads. A Batch Read records `{rows, index, count, total}`, with `rows` kept to its first 100 elements and the original length recorded; the body reads the full page. An Until records `{index}` when the round starts and, after the condition is evaluated, `until` as `{value}` or `{error: {code, message}}`. The Until body reads `{previous, index}` at run time, and that `previous` is not on the round record. The round is addressed by the run, the container execution, and the zero-based round index. It is not the container's stored output.
Avoid reading `iterations`, `{count, total, batch_size}`, or an Until `previous` as this record.

### Node Sample

The one server-defined reading of a recorded **Channel Run** for one node and one scope of **Container Round**s: the upstream values that node read, and the output it produced. Ancestors come from the submitted graph. A container in the scope contributes that round's step. The node settings panel, **Template Preview**, and completion all use this reading. It executes no node, reads no **Source**, and writes nothing.
Avoid a dry-run, a sample computed in the browser, a separate choice of execution for completion or preview, and reading a container's stored output as the step its body read.

### Template Preview

The value one **Template Field** takes against a recorded **Channel Run** for one scope of container rounds, using the **Node Sample** binding: the run's recorded **Expression Context** and those bound upstream values, evaluated in the run sandbox and converted to the declared value type as at run time. It executes no node, reads no **Source**, and writes nothing. A named node for which the binding has no value is reported missing, not failed.
Avoid a dry run, a sample value computed in the browser, previewing against a refined schema, and a binding rule of its own.

### Coarse Port Type

The broad type of a **Data Channel** port: `object`, `items`, or `unknown`. Two known types that differ cannot be connected. A refined schema, when the node can derive one, states the value's shape; `unknown` means that shape is not derived yet. A property schema `{}` is a known key whose value is unconstrained, and it is not an unknown port.
Avoid an untyped port, and an empty schema in place of an unknown port.

### System Identity

The single User with `identity_source` `system`. It cannot sign in. It holds one locked **Access Grant** on every published **Business Entity**, and a **Data Channel** run reads and writes Entity Tables as this User.
Avoid a permission bypass, a human account, and `super_admin` as a stand-in for platform writes.

### Checkpoint

A durable cursor owned by a concrete **Data Channel** business node that reads an incremental stream. The key is the channel, the node id, and a stream. `read.changes` and `volume.changes_dataset` each use the Business Entity id as the stream and a position of `(commit_seq, seq)`. `commit_seq` is assigned when the writing transaction commits. `seq` is the change-log sequence. The stored cursor moves only after a completed run with no stop node (or when `state.checkpoint` commits a batch with no stop node), and only forward. `draft` and `published` do not otherwise differ.
Avoid watermark, treating `last_run_at` or `scheduled_for` as a checkpoint, a per-schedule cursor, a framework-wide advancement rule, and a platform-derived dirty-key set.

### Dataset Reference

A claim check. The value `{dataset_id, columns, count}` names a run-scoped table in the entity database and has no `relation`. The registry row is the only fact source. **Data Channel** owns the registry and the lifecycle. `backend.entity.datasets` creates, reads, and drops the table and does not own the registry. Dataset Query, Materialize, Changes Dataset, and Dataset Buffer produce one. Each producer may be a direct child of a container. One execution creates one dataset (or appends to a named buffer for Dataset Buffer). Batch Read, Write Entity, and entity-scoped `datasets` bindings on Dataset Query and SQL consume one. Rows are numbered by `_ord` from 1 to `count`, the table's only index.
Avoid a `relation` on the value, rows traveling on an edge, a Read or SQL node producing one, temp table as a user concept, **Entity Table**, **Source Mirror**, an item list, and expiry with run-record retention as the only clock.

### Channel Variable

A named JSON value owned by one **Data Channel**. Draft runs and published runs of that channel see the same value. Nodes get, set, delete, set-if-absent with optional expiry, and compare-and-set on the same node type as a **Global Variable**; writes take effect immediately and are not rolled back with a run. Deleting the channel deletes these values.
Avoid per-version state, another node type, and creating or editing a value over HTTP.

### Global Variable

A named JSON value in one site-wide namespace shared by every **Data Channel**. Nodes get, set, delete, set-if-absent with optional expiry, and compare-and-set; writes take effect immediately and are not rolled back with a run. Values have a size cap. Authors build mutual exclusion from it.
Avoid execution lock as a platform feature, **System Parameter**, per-version state, and values that vanish at run end.

### Run Variable

A named JSON value in the memory of one **Channel Run**. Nodes get, set, delete, set-if-absent, and compare-and-set on the same node type as a **Global Variable**. A retry starts empty. Container rounds of that run share the value. The value is not stored and is not part of the run record.
Avoid an expiry, a stored row, a **Checkpoint**, and a value in `self`.

### Source Mirror

A platform-managed full-column copy of one **Catalog Object** in a dedicated schema of the entity database. An operator enables it in Catalog. The **Source** supplies capture credentials and snapshot timing. The Source mirrors module in the **Data Access Workspace** shows desired state and observed evidence for the single Mirror per source table.
Avoid replica, staging table, ODS, snapshot, a per-channel copy, **Catalog Object**, **Entity Table**, **Catalog Sample**, and a write target.

### Change Log

An append-only record of row changes. For a **Source Mirror**, the applier commits each effective live change with its row mutation and transport delivery progress. Deployment verification can inspect the committed changes.

A **Business Entity** has a separate log. The unpublished **Entity Version** holds the draft switch `change_log_enabled` and the draft retention `change_log_retention_days`. The effective record in the entity database decides recording and retention. Retention there is never-expire or a whole number of days of at least 1, and is not a site-wide maximum-retention **System Parameter**. While recording is on, a trigger appends one entry in the same transaction as the row write. An entry stores the operation, a sequence number, the writing transaction id, the transaction time, the physical table, a before image and an after image, and a source of `user`, `channel_run`, or unattributed. A delete records the greatest deleted position as that entity's purge mark. An insert has no before image. A delete has no after image. An update's before image is the after image with the previous value of each changed column restored. An equal update does not write. The stored row is not tagged with the source.
Avoid **Structure Diff**, **Semantics Change**, **Join Change**, **Management Audit Event**, the Entity Access Log, a Kafka topic, the source database's own CDC log, and a site-wide maximum-retention bound on an entity log.

## Auth Concepts

### Authentication

The process of proving User identity through Console login, Session validation, or validation of a User PAT or resource-bound Delegated Access Token.

### Authorization

The process of deciding whether an authenticated User can access a route or perform an action, based on their Role's permissions.

### Protected Route

A frontend route that requires a valid authenticated Session (Console). API and MCP credentials do not substitute for a Console Session.

### Forbidden

The state where a user is authenticated but does not hold the required permission.
Mapped to HTTP `403`.

### Unauthenticated

The state where no credential valid for the requested resource is present.
Mapped to HTTP `401`.

### API Contract

The agreed request and response shape between frontend and backend.

### Offset Page

The platform envelope for a paged collection list: `{ "items", "total", "limit", "offset" }`. `total` is the filtered set. Newest-first pages order by `created_at DESC` with an `id` tiebreaker.
Contract: [`docs/conventions-pagination.md`](conventions-pagination.md).
Avoid `{items}`-only collection responses for new lists; avoid `total_count`; avoid a Cursor Page without ADR admission; avoid treating page bounds as Job retention.

### Top-K Read

The Catalog Search envelope: `{ "items", "limit", "offset", "rank_mode", "truncated" }`. No `total`. `limit` / `offset` slice a declared window. Admitted by ADR 0043; new uses need an ADR.
Avoid using Offset Page `total` as a neighbor count; avoid a silent third envelope.

## Repository And Process

### Project Boundary

The rule that new refraq code is implemented inside refraq as the standalone implementation home of the product.
Concretely, new logic belongs only in `backend/` and `frontend/`, not in the old system.
Avoid a hybrid home or temporary dual-write.

### Process Document

A transient repository document that captures execution sequencing or working guidance for a specific implementation phase.
Avoid treating it as a canonical spec, a durable product document, or a governance rule.

### Process Workspace

A repository-local location dedicated to Process Documents and excluded from the versioned product baseline.
In this repository it is `.process/`.
Avoid treating it as the docs directory or the committed documentation set.

### Agent Protocol Entry

A repository-root file with a conventional name that tooling may discover automatically to load stable repository guidance.
In this repository the root `AGENTS.md` is the Agent Protocol Entry.
Avoid treating it as a transient process note or a business specification.
