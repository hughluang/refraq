# refraq Architecture

## 1. Purpose

`refraq` is a **Data Product Integration Platform** (a Data Business Platform).
Its business identity is defined by **Data Product Capabilities**, which turn distributed source-system data into unified, consumable, and governable data outputs.

The **Management Console** and **Management Foundation** (login, session, roles, permissions) are enabling capabilities, not the product identity. The **metadata foundation** is `docs/business-metadata.md`. **Business Entity** definition and publish are a product domain (`docs/business-entity.md`). Serving is out of scope for this document.

This repository is intentionally split into:

- `backend/`: authoritative business rules, auth state, permission checks, API contracts
- `frontend/`: Management Console UI, route protection, user interaction, API consumption

## 2. System Boundary

### In Scope

The Management Foundation slice includes:

- User login (local password and OIDC federation; `identity_source=local|oidc`)
- Current-user query
- Logout
- Configurable Role + fixed Permission catalog
- Permission-based route and action control
- Persistent User/Role storage (Postgres) and shared Session storage (Redis)
- Official Foundation Upgrade (migrate under advisory lock, ensure System Role) and entrypoint (upgrade then serve)
- Dev dependency Compose and a published site Compose template (web + api + backing services; images from a version tag)

### Out of Scope For Foundation Phase (still true)

- Business Entity / Serving / Access marketplace (defined in their own domain documents)
- Migration of legacy system code
- SAML, CAS, LDAP synchronization, MFA, and non-OIDC federation protocols
- Client / machine-token management APIs
- Empty pre-created domain packages before real code arrives
- Sliding session TTL and cross-origin browser access to the API

### In Scope For Metadata Foundation Phase

- Source registry (embedded reachability for database kinds), structure and join-detection **Jobs**, catalog browse, semantics, joins, controlled read-only query
- User PAT for API/MCP; Celery platform async runtime (Redis broker) + **Job** / Scheduled Task in Postgres; encrypted Source secrets; management-plane audit
- See `docs/business-metadata.md`

## 3. High-Level Topology

### Backend

The backend owns:

- Session issuance and invalidation
- Password verification
- User identity model
- Role and permission evaluation
- HTTP Problem Details for failures (unauthenticated, unauthorized, validation, unhandled); Request ID on every response ([`docs/conventions-errors.md`](conventions-errors.md))
- Schema migration and System Role ensure via Foundation Upgrade / official entrypoint (not app lifespan permission reconcile)
- Site Bootstrap on lifespan only when stores are empty (see `docs/adr/0003-foundation-upgrade-vs-bootstrap.md`)

### Frontend

The frontend owns:

- Login form and logout entry
- Protected page routing
- Fetching current user state
- Hiding or disabling actions based on permissions returned by backend
- Resolving locale-specific Site Branding from the backend's unresolved public maps and falling back to Refraq defaults when that read fails

### Deploy Shape

A site exposes the Management Console (web) to browsers and pulls published **linux/amd64** images pinned by the image tags in the GitHub Release compose attachment. It does not build from a source tree. The site API service must be named `api`.
The web process strips the same-origin `/api` prefix when forwarding to the internal API service. The Entity Data API uses public `/api/data/v1` and process `/data/v1`. Entity definitions use public `/api/entities` and process `/entities`. These are separate OAuth resources on the same process, not separate workspaces.
`REFRAQ_API_UPSTREAM` identifies that internal API origin. The frontend image reads it at build time for rewrites, and the running Next.js server reads the same value for direct server-rendering calls such as Site Branding. Site compose sets both. Browser-visible URLs remain same-origin and never contain the internal upstream.
The web process streams same-origin `/mcp/metadata` to the Metadata MCP service (`REFRAQ_MCP_UPSTREAM`) and `/mcp/entity` to the Entity MCP service (`REFRAQ_ENTITY_MCP_UPSTREAM`), preserving each path. The root `/mcp` is not served or redirected. Compose does not publish either listen port. Process `readyz` stays on the container network.
Postgres and Redis are **Backing Services**; app processes stay share-nothing.

An `action.http` node reaches any address the worker can reach. Egress isolation, including blocking cloud metadata endpoints, is a network-layer duty of the deployment (`docs/development.md`, Release and site install).

The platform uses two databases. The metadata database holds Foundation, metadata, Job, Scheduled Task, Entity definition, and Entity access policy rows. The entity database holds generated **Entity Table**s, **Profile View**s, and the signed-context functions that enforce **Entity Access Control** (`docs/business-entity-access.md` §15). The entity database must not be the metadata database; local and site compose use a second database `refraq_entity` on the same Postgres instance, created and bootstrapped by a one-shot service. Runtime entity connections are never superusers: the worker opens an owner pool for publish, drop, and view regeneration Jobs; persistent API opens an owner pool for writes and a reader pool for reads. The Entity MCP process (`entity_mcp`) opens a reader pool on the entity database and a signer pool in that same database. It does not open the owner pool. The Metadata MCP process does not open an entity pool. API and worker sign access contexts with the owner pool. The signer login may execute only `acl.ensure_signing_key()`.

Entity publication coordinates the metadata and entity databases. Metadata records the active Job and freezes the version's attribute IDs while `publishing`. Entity Data API and Channel row writers hold a shared per-Entity transaction advisory lock and recheck the resolved head after acquiring it. The publisher takes the exclusive lock before copying any rows. A single PostgreSQL transaction in the entity database creates the table, optionally copies retained columns, applies the Change Log policy and triggers, switches the stem, regenerates Profile Views and verifies activation. Readers of the stem can see the committed switch before metadata records the new published head. Metadata completion stores `published` and the applied policy. An interrupted completion keeps writes blocked until publish recovery verifies the database state (`docs/business-entity.md` §3.3).

```mermaid
flowchart LR
  api[api]
  mcp[mcp]
  entityMcp[entity_mcp]
  worker[worker]
  beat[beat]
  meta[(Metadata database)]
  entitydb[(Entity database)]
  api --> meta
  api --> entitydb
  mcp --> meta
  entityMcp --> meta
  entityMcp --> entitydb
  beat --> meta
  worker --> meta
  worker --> entitydb
```

The Session cookie's `Secure` flag follows browser-facing HTTPS stamped by the web `/api` rewrite (`REFRAQ_BROWSER_FACING_PROTO`, default `http`), not `REFRAQ_ENV` and not client-supplied `X-Forwarded-Proto`. HTTP sites must keep the Session. OIDC callback origin uses the same rewrite for proto plus `REFRAQ_BROWSER_FACING_HOST` (or a loopback Host when unset); client-supplied public `Host` values are not used as `redirect_uri`.

### 3.1 Optional Source Capture And Mirrors

The approved design uses independently deployed Connect/Kafka and a deployer-supervised capture runtime. The runtime sends immutable bundles through the bound Connect HTTPS origin to a Refraq credential receiver on the Connect host. The receiver owns a local encrypted volume mounted read-only by the workers. The API, Beat and Channel Jobs do not supervise these processes. Metadata owns capture and the `source_mirror`/`source_mirror_state` schemas in the entity database; dedicated restricted non-superuser identities and a Metadata administrative bootstrap are separate from Entity/query credentials. Management owns intent/outboxes/history gates; the target owns transactional rows/log/progress, publication and durable reader pins. Metadata reconciles publication and History against observed target evidence under the management Source and History locks. Foundation owns site HTTPS notification routing, not workflow external actions. Exact invariants, qualification gates and published seams are `docs/business-source-mirrors.md` and `docs/api-contracts-source-mirrors.md`. Approval of this architecture is not runtime qualification; absent ownership/barrier/safety evidence blocks admission.

## 4. Auth Architecture

The Management Console uses server-managed sessions with cookie transport.

Reason:

- The existing frontend API helper already sends `credentials: "include"`
- This matches a same-site Management Console better than exposing bearer token handling in the browser
- It keeps browser auth small

The general API and the Entity Data API accept Session cookies and **User PAT** Bearer credentials. HTTP MCP accepts User PATs, not cookies (`docs/business-user-tokens.md`). All four surfaces also accept a **Delegated Access Token** bound to that specific resource. The general API resource `{origin}/api` does not include the Data API resource `{origin}/api/data`. The two MCP resources match their respective connection URLs. All resolve to a User, not a machine principal (`docs/business-oauth-delegation.md` §5).

### Session Flow

1. User submits account and password to backend
2. Backend verifies credentials and account status
3. Backend creates a session and returns current user summary
4. Backend sets an `HttpOnly` session cookie
5. Frontend calls `GET /auth/me` on refresh or protected-route entry
6. Backend derives current user from the session cookie
7. Logout invalidates session and clears cookie

Session expiry has two clocks frozen at creation. Lookup renews the idle deadline from the last authenticated request and does not move the absolute deadline. A legacy session value that is only a user id keeps its original absolute expiry and is not renewed.

## 5. Permission Model

The first version uses RBAC with **Role** as a first-class entity.

- People are **User** records; each User may hold zero or more Roles. Effective Permissions are the union of those Roles.
- Permissions are chosen from a fixed catalog (`console:access`, `dashboard:read`, `users:*`, `roles:*`, `settings:*`, `branding:*`, plus `sources:*`, `metadata:*`, `identity_providers:*`, `model_services:*`, `domain:read` / `domain:write`, `entity:read` / `entity:write` / `entity:write_assigned` / `entity:create` / `entity:drop_table` / `entity:access_manage` / `entity:access_manage_assigned` / `entity:access_log_read` / `entity:membership_manage` / `entity:data_read` / `entity:data_write`, `channel:read` / `channel:write` / `channel:code_write` / `channel:source_query`, `tag:read` / `tag:write`, `webhook:read` / `webhook:write`, `email_account:read` / `email_account:write`, `http_account:read` / `http_account:write`, `inbound_credential:read` / `inbound_credential:write`, platform-mechanism `jobs:read` / `jobs:run`, `dictionary:*`, `type_mapping:*`, `query:run`, `catalog:sample`, `tokens:*`, `audit:read`).
- The backend owns Console Module Identities (`backend/admin/console/catalog.py`) separately from their placement (`backend/admin/console/structure.py`). `GET /console/module-identities` supplies all routes and action requirements. `GET /console/navigation` supplies ordered sections, workspaces and modules plus independent global utilities, filtered by list permission. Identity-only modules never appear in navigation. Both APIs require `console:access`. See `docs/api-contracts-console.md`.
- Seeded roles: locked `super_admin` (effective permissions = full catalog by identity) and editable `operator` (`console:access` + `dashboard:read` by default; metadata write/query/sample/token permissions are not implied).
- Machine principals are reserved as **Client** and remain out of scope; person-owned **User PAT** is in scope for metadata foundation.
- Console login requires the union of the User's Roles to include `console:access`.
- Business Entity data adds **Entity Access Control** on top of the Permission check: `entity:data_read` / `entity:data_write` are master switches, and rows, columns, and cells come from **Access Grant**s to Users, Roles, and **User Group**s, enforced inside the entity database (`docs/business-entity-access.md`). No Permission bypasses grants.
- Restricted Entity management adds **Entity Membership** on top of the assigned Role switches: `entity:write_assigned` and `entity:access_manage_assigned` take effect only on Entities where the caller has the matching membership capability. Site-wide `entity:write` and `entity:access_manage` are not narrowed by membership (`docs/business-entity.md` §6).

Permission checks happen in backend first.
Frontend checks are only for UX and must never be treated as the final enforcement layer.

## 6. Request Path

1. The caller uses the Console origin (`/api` to the API process; `/mcp/metadata` streamed to the Metadata MCP process; `/mcp/entity` streamed to the Entity MCP process)
2. The target route selects its Resource Surface. The API resolves the User from a Session or Bearer credential; HTTP MCP uses `Authorization: Bearer` only
3. The backend loads the User's Roles, unions their Permissions, and applies any delegated scope limits
4. Backend checks permission against requested resource/action
5. Backend returns:
   - `200` for allowed access
   - `401` if not authenticated
   - `403` if authenticated but lacking permission

## 7. Dependency Direction

The repository should follow these dependency rules:

- `frontend` depends on backend API contracts, never on backend source code
- `backend/routers` depends on `schemas` and service/repository logic
- `repositories` must not import frontend concepts
- Business rules must not be buried inside UI components

## 8. Persistence And Evolution

- Default **Store Backend** is `persistent` (Postgres for User/Role, Redis for Session).
- `memory` exists for automated tests only; missing URLs must not silently select memory.
- Shared infrastructure (settings, engine, `DeclarativeBase`, Redis, `AppError`) lives under `backend/core/`. Business ORM tables live in owning packages (Foundation: `backend/admin/`; metadata: `backend/metadata/`; Entity definitions and Entity Data API: `backend/entity/`; platform Job: `backend/jobs/`; Celery/Scheduled Task: `backend/worker/`). Entity definition tables stay on the metadata-database Alembic chain. That same database holds `catalog_embeddings`, Catalog index readiness (`catalog_index_state`), Entity definition vectors (`entity_embeddings`), and Entity index readiness (`entity_index_state`). `entity_embeddings` is not a table in the entity database. Generated Entity Tables and Profile Views live in the entity database and have no Alembic chain; the entity bootstrap owns that database's roles and schemas. Entity pools exist in the worker (owner), in persistent API (owner and reader), and in the Entity MCP process (reader, plus a one-connection signer pool). The Metadata MCP process does not open them.
- Module layout stays a modular monolith with package tiers and published APIs: see `docs/backend-layout.md`. Add packages when real code arrives; do not pre-scaffold empty domain trees.
- Directory structure aids maintainability; multi-instance correctness depends on **Backing Services**, not sticky sessions.
- Structure and other long-running **Jobs** use an out-of-process queue and worker with Redis as broker (`docs/adr/0004-redis-queue-for-ingestion.md`); the default runtime is Celery (`docs/adr/0006-celery-platform-async-runtime.md`). Job shape: `docs/adr/0008-job-generic-input.md`. Source `access` is app-encrypted as a whole document (`docs/adr/0005-app-encrypted-connection-secrets.md`, `docs/adr/0011-encrypted-access-blob-and-connector-spec.md`).
- Catalog identity and database reachability are Source-scoped (`docs/adr/0007-source-owns-catalog-identity.md`, `docs/adr/0010-source-owns-access.md`).
- See `docs/adr/0001-postgres-redis-foundation-stores.md`.

### Port Configuration

Local convention: backend `127.0.0.1:8000`, browser same-origin `/api`, Next.js rewrite to the backend upstream. See `docs/env.md` §3.

## 9. Architecture Rule Summary

- Auth truth lives in backend
- UI protection is secondary to backend enforcement
- `refraq` stays independent from the old system
- Login, federation, session, and permission belong to the Management Foundation, not the product identity
- New features must fit the User and Permission model (Session, User PAT, or resource-bound delegation) instead of inventing parallel auth flows
- Shared state belongs in Backing Services; grow modules with real capabilities only
- Metadata foundation precedes Entity work; do not dual-read external `dbmeta` as authority
