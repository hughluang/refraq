# refraq Module Responsibilities

## 1. Purpose

This document defines backend and frontend module responsibilities and allowed dependencies. It does not replace the backend package contract or the HTTP contracts.

Related boundaries:

- Package tiers, published APIs, placement and enforcement: `docs/backend-layout.md` takes precedence on backend layout.
- Console structure, registration and route contracts: `docs/business-management-console.md` and `docs/api-contracts-console.md`.
- HTTP and MCP resource boundaries: `docs/api-contracts-oauth.md`, `docs/api-contracts-entity-data.md`, `docs/api-contracts-metadata-mcp.md` and `docs/api-contracts-entity-mcp.md`.

## 2. Backend Modules

### 2.1 `backend/main.py`

Responsibilities:

- Create FastAPI app (composition root)
- Mount package routers (including health probes from `core`)
- Map `AppError`, validation errors, HTTPException, and unhandled exceptions to Problem Details
- Install request-id middleware (`X-Request-ID`)
- Run **Site Bootstrap** when stores are empty (seed roles + initial admin); must not realign System Role permissions on non-empty stores

Must not contain:

- Permission logic
- Data access logic
- Schema migrations
- Foundation Upgrade orchestration (belongs in `core/upgrade.py`)
- Probe route implementations (belong in `core`)
- Large request validation blocks

### 2.2 `backend/core/`

Responsibilities:

- Shared kernel used by Foundation and capability packages
- `core/config.py`: environment-driven settings via pydantic-settings (Store Backend, backing-service URLs)
- `core/db.py`: SQLAlchemy `DeclarativeBase`, engine, and session factory for Postgres (sessions pin `TimeZone=UTC`; pool sizing from `core/runtime.py`)
- `core/runtime.py` / `core/bulkhead.py` / `core/admission.py` / `core/load_shed.py` / `core/metrics.py` / `core/http_runtime.py` / `core/worker_runtime.py`: process-role capacity, admission pool, HTTP load-shed, intranet `/metrics`, worker/beat capacity banner (`docs/env.md`)
- `core/time.py`: **unique Instant / Clock entry** — `Clock` / `utc_now`, Instant field type, `UtcDateTime`, format helpers; Schedule wall-clock DST helpers used by `worker`
- `core/staging_types.py`: pure staging-column types shared by metadata streams, controlled query, dataset tables, and channel dataset loading. It canonicalizes a native type name, classifies a temporal declaration (including `interval(p)` and `second(p)` fractional precision), and maps a Normalized Type or a PostgreSQL `format_type` string to staging DDL and temporal conflict facts. It does not persist Type Mapping and it does not choose Attribute Type physical SQL
- `core/time_zones.py`: shared IANA zone catalog (`iana_zone_ids`, `zone_aliases`, `canonical_zone_id`) for **Display Timezone** and **Schedule Timezone**
- `core/redis_client.py`: Redis client factory for Session storage
- `core/secrets.py`: application secret encryption helpers
- `core/errors.py`: `AppError` (code + http_status) and HTTP Problem Details serialization
- `core/request_id.py`: `X-Request-ID` middleware helpers, log filter, Celery header transfer
- `core/pagination.py`: Offset Page query dependency (`page_params`) and envelope (`OffsetPage`)
- `core/upgrade.py`: **Foundation Upgrade** (advisory-locked Alembic migrate, then call domain System Role ensure, system schedules, and Type Mapping seeds); exit non-zero on failure
- `core/entry.py`: official product start path (run Foundation Upgrade, then serve); exit non-zero if upgrade fails (does not serve)
- Process probes (health/ready HTTP adapters)

Time contract: `docs/conventions-time.md`.
Error / request-id contract: `docs/conventions-errors.md`.
Pagination contract: `docs/conventions-pagination.md`.

Must not contain:

- Business rules for what a System Role is (those live in `admin/`; `core` only orchestrates)
- Domain-specific ORM table definitions (those live in owning packages such as `admin/models.py`)
- Product-domain use-case HTTP
- Business Schedule Task ownership (lives in `worker/`; `core` only supplies Instant/DST primitives)
- Type Mapping product seeds, or Entity Attribute Type physical SQL (`core.staging_types` is the staging-column calculation only)

### 2.3 `backend/admin/`

Responsibilities:

- Management Foundation platform kernel: auth, permission, cookie/deps, User/Role/Session/PAT/audit
- Foundation ORM (`admin/models.py`) and Foundation stores (`*_store.py`)
- Foundation HTTP adapters under `admin/routers/` and shapes under `admin/schemas/`
- Published API listed in `docs/backend-layout.md` §3

Recommended modules:

- `admin/models.py` (Foundation ORM tables)
- `admin/permissions.py`
- `admin/deps.py`
- `admin/security.py`
- `admin/console/` owns **Console Module Identity** and **Console Navigation**. `catalog.py` defines the complete identity catalog; `structure.py` orders and validates placements; `projection.py` produces permission-filtered navigation. `codegen.py` generates frontend identities, not navigation. See `docs/backend-layout.md` §4.1.
- `admin/routers/console.py` and `admin/schemas/console.py` expose the catalog, navigation and dashboard over HTTP. A workspace is a navigation choice, not a new backend domain.
- `admin/principal.py` defines the general API, Data API and two MCP resource surfaces. `admin/mcp_gate.py` enforces the shared MCP authentication and method checks; each product domain owns its tool host.
- `admin/dashboard/` (Console home 12-column free-grid layout catalog, validator, store, and permission-filtered signal port)
- `admin/branding/` (Site Branding language unit: singleton configuration, packaged seed files, operator overlays, resolution-independent presentation, validation, caching, and HTTP)
- `admin/model_services/` (Model Service registry, shared embedding call, purpose vector state, connectivity test, and HTTP). Catalog and Entity consume the published call; this package does not own either index
- `admin/system_parameters/` (System Parameter mechanism: registry, store, resolver, occupy, HTTP)
- `admin/federation/` (Identity Provider configuration, OIDC validation, binding, pending admission, claim, and unfederation)
- `admin/subjects/` (User Group, membership, Subject Attribute definition and values, HTTP, and the published subject resolver: a User's groups and effective Subject Attribute values. Dictionary code validation is an injected adapter bound by composition; `admin` never imports `entity`)
- `admin/parameters.py` (admin-owned System Parameter specs and typed accessors)
- `admin/roles.py` (Role domain: System Role ensure, Site Bootstrap seed, write invariants)
- `admin/audit.py` (audit write facade)
- `admin/notifications/` (site authenticated HTTPS primary/fallback Notification Channel, encrypted routes, redacted transactional enqueue, bounded delivery outbox and visible failure; no Metadata/Channel imports). Contract: `docs/api-contracts-source-mirrors.md` §5
- Foundation stores: `user_store`, `role_store`, `session_store`, `token_store`, `audit_store`

Must not contain:

- Source/catalog/structure-Job domain logic (belongs in `metadata/`)
- Platform Job table ownership (belongs in `jobs/`)
- Celery app / Beat / Scheduled Task (belongs in `worker/`)

Do not put Console Module catalog, System Parameter mechanism, or System Role ensure rules into `backend/core/`.
The mechanism package must not name an occupancy window, a Beat loop, or a Session.
Do not pre-create empty packages for future capabilities before implementation.

### 2.4 `backend/jobs/`

Responsibilities:

- Platform **Job** ORM (`jobs` table), store adapters, and lifecycle status machine
- Opaque generic `input` payload; no domain foreign keys as universal columns
- `jobs/parameters.py` (Job-owned System Parameter specs and typed accessors)
- Shared helpers used by domain enqueue paths and the stuck-Job reaper
- Job observation presentation (`present_jobs`: trigger actor / schedule names); Scheduled Task name lookup is an injected adapter
- Mechanism-resource HTTP (get/cancel by Job id) under `jobs/routers/`
- Supervised Job child process entry (`python -m backend.jobs.job_child`): assembles System Parameters, binds the Entity channel-link port, then runs the claimed handler
- Published API in `docs/backend-layout.md` §3

Must not contain:

- Domain collector / Source facade HTTP (stay in `metadata/`)
- Celery app / Beat scheduler / Scheduled Task ownership (stay in `worker/`)
- Importing `worker`, except the `job_child` process entry may import `worker.parameters` to assemble System Parameters and `worker.channel_links` to bind the Entity channel-link port. Scheduled Task names stay an injected adapter, bound by composition

### 2.5 `backend/metadata/`

Responsibilities:

- Source domain models and services (embedded reachability for database kinds); `sources.access` interprets Connector Spec (validate / seal / project / endpoint)
- Source capture foundation: separate encrypted capture credential with a write-only password, durable credential revision, snapshot-window validation, and live Schedule Timezone projection. Capture readiness and connector lifecycle/signaling orchestration belong to a metadata language unit; generated connector configuration must not become a secret read surface. Configuration state is not component availability (`docs/business-metadata.md` §4.1.1; `docs/api-contracts-sources.md` §2)
- Capture lifecycle retains Source-derived identity and continuity on rotation, clear, disable, delete, and last Mirror disable; cross-domain mirror/applier needs use ports bound by composition, not imports of `entity` or `channel`. Approved real-code seams and the independent process/bootstrap entries are specified in `docs/api-contracts-source-mirrors.md` §3 and `docs/backend-layout.md`; no empty modules are authorized
- Source Mirrors (`mirrors/`): Catalog enablement, Operations, target schemas and bootstrap, fenced transactional applier, isolated generations and publication, protected target verification and History invalidation gates. Capture engines (PostgreSQL, MySQL, SQL Server, Oracle) register through `capture/engines.py`; management asks only `mirror_eligible` and `capture_authorized`. `mirrors/progress.py` stores the latest per-table sync observation and 24 hourly change buckets. `capture/source_clock.py` reads SQL Server CDC log time and Agent status. `mirrors/alerts.py` checks delay, source stall, capture-process loss and sustained attention. `capture/setup_store.py` stores encrypted Console connections, runtime assignments and the capture-process heartbeat. `capture/ca_library.py` manages site CA bundles, per-Source transport selections and runtime trust resolution. `capture/supervisor.py` reports current receiver evidence and schedules reconciliation. `capture/credential_delivery.py` owns the private client and immutable material identity. `capture/credential_receiver.py` verifies local worker access and owns installation and retirement on the Connect host. Physical database placement grants no Entity ownership. Recovery follows `docs/business-source-mirrors.md`; cross-domain adapters are composition-bound
- Source Access (`source_access/`): Source Membership persistence and the only resolution of a User's effective level on a Source, the effective Permission set on that Source, and the Source ids where the User holds a Permission
- Connector adapters (PostgreSQL, MSSQL, Oracle, MySQL) consume `SourceEndpoint`; MySQL registration is not real-engine/CDC qualification (`docs/api-contracts-sources.md` §2); outbound invocation shell in `connectors/runtime` binds an already-interpreted endpoint
- Domain facade for structure and join-detection **Jobs** minted via **Scheduled Task** (run-now / Beat) and Source-scoped schedule **facade** (`POST/GET /sources/{id}/schedules`, `owner_ref` withdraw). Does not own the Scheduled Task table
- Source work Job execution shell in `source_job_runner` (`run_source_work_job`: claim, kind check, **Kind execution lock** with memory / Postgres adapters, Source lookup and usability). `source_jobs` mints; kind bodies live in `structure_jobs/service` (`run_structure_job`: collect → Normalized Type → structure refresh) and `join_detection_jobs/` (parse stored DDL → resolve column endpoints → insert missing joins)
- Domain Celery work units (`@shared_task`); discovered by `worker`: structure and join-detection minting in `source_jobs`, site `catalog_embed` schedule and runner in `catalog_embed_jobs`, Job kind dispatch in `tasks.py`. `entity_embed` is not a metadata kind
- Catalog object / semantics / join / controlled query / Catalog Sample services (`catalog/service` owns Current catalog reads + Join Path; Object Semantics in `catalog/semantics`; join list/writes in `catalog/join_writes` (human/MCP adapter: validation, audit, contract errors); directed join-pair admission and insert-if-missing persist in `catalog/join_pair` (`pair_state`, writer mapping, `apply_insert_join`); Join Origin attester constants in `catalog/join_origin`; views/refs internal; HTTP/MCP object projection in `catalog/present`; sample compile+run lives under `query/`; structure refresh orchestration in `catalog/structure_refresh` commits Current catalog and Structure Diff in one catalog write unit, then refreshes Catalog Search embeddings; plan merge in `catalog/structure_merge`; Join Change records in `catalog/join_changes` (adapters persist); Semantics Change in `catalog/semantics_changes`; optional Catalog Search vector rank in `catalog/embedding` / `catalog/search_hybrid` / `catalog/index_embeddings`; persist-plan walk in `catalog/structure_persist` (`apply_structure_plan` / `apply_join_detection_plan`; join step calls `join_pair`; adapters translate records); list predicates in `catalog/list_query` (Memory applies the spec in Python; SQL asks the same module for WHERE via a column protocol); search rank/page in `catalog/search_rank`; catalog store exposes narrow Protocols — `CatalogReadStore` / `CatalogSemanticsStore` / `CatalogJoinStore` / `CatalogStructureStore` (+ `CatalogGraphStore` for Join Path BFS) — while memory/SQL adapters remain one class each)
- Type Mapping registry (global engine + native type → Normalized Type; product seeds via Upgrade)
- `metadata/parameters.py` (Metadata-owned System Parameter specs and typed accessors: `query_timeout_sec`, `query_max_rows`)
- Domain use-case HTTP under `metadata/routers/` and shapes under `metadata/schemas/` (adapters only: auth + transport)
- MCP tool catalog (`mcp_catalog.py`) shared by `GET /mcp/metadata/catalog` (public `GET /api/mcp/metadata/catalog`) and `tools/list`
- MCP tool handlers (`backend/metadata/mcp_server.py`) that delegate to the same services; the stdio process entry assembles System Parameters
- Metadata MCP process (`python -m backend.metadata.mcp_http`): Streamable HTTP at `POST /mcp/metadata`, intranet `GET /readyz`; assembles System Parameters. Both MCP hosts accept a User PAT or a Delegated Access Token for the requested endpoint, not a Session cookie.

Must not contain:

- Owning the platform **Job** table (lives in `backend/jobs/`)
- Generic Settings / engine factories (stay in `core/`)
- Celery app / Beat scheduler ownership (stay in `worker/`)
- Session cookie issuance (stay in `admin/`)
- Importing `worker.app`
- Pre-scaffolded empty subpackages for Data Product catalog
- Importing `entity` domain modules
- Single-language orchestration or persistence at the package root

### 2.6 `backend/entity/`

Responsibilities:

- **Business Entity** definition, **Entity Version**, and attributes
- **Attribute Type** closed set, config, physical column, operators, encode/decode, and config-change class live in `entity/attribute_type`. Callers ask that module for the behavior and must not keep a parallel case
- **Dictionary** definitions referenced by `dictionary` attributes, and the publish snapshot of active codes
- Change classifier: a pure function of two definition shapes (`breaking` / `non_breaking` / `unchanged`); not a write gate
- Stored publish status (`unpublished` / `publishing` / `published`) and Entity deprecate
- Derived `table_present` from the stored attribute-set snapshot and the latest publish **Job**
- Physical Entity Table names and live-table occupancy in `entity/table_name.py`. Publish, drop, and Entity Data resolve physical names through `entity/table_name.py`. `entity/present.py` does not import it. Definition orchestration and drop enqueue pass the physical name and alignment into the projection
- The current-version **Inbound Reference** scan in `entity/inbound.py`. Definition orchestration and drop enqueue pass that read into `entity/present.py`. Delete and deprecate use the scan directly. `entity/present.py` does not import `entity/inbound.py`
- Minting `entity_reconcile` (publish create), `entity_table_drop`, and `entity_access_views` Jobs; own Celery task and kind dispatch (`entity/tasks.py`), discovered by `worker`. Not registered on `metadata.tasks`
- **Entity Data API** core under `entity/data/` (discovery, schema, dictionary codes and row verbs; `docs/api-contracts-entity-data.md`). `entity/routers/data.py` serves `/data/v1` (public `/api/data/v1`, OAuth resource `/api/data`). Entity definitions stay under `/entities` (public `/api/entities`). Reads select from the caller's **Profile View** on the reader connection; the data plane does not assemble its own access predicates
- **Entity Access Control** language unit `entity/access/` (`docs/business-entity-access.md`): presentation ladders, Access Profiles, Access Grants, Access Restrictions, policy revision, and compiled view bindings (ORM and store); row-rule DSL and type checking; the policy compiler; combination computation and the cap; Profile View generation in the entity database; effective-grant resolution, narrowing, and signed-context issuance; write attribution; the Entity Access Log, its `entity_access_hourly` rollup table, and retention; upgrade seeding; access management HTTP. `entity/access/membership.py` keeps data-read membership semantics
- **Entity Membership** language unit `entity/management/` (`docs/business-entity.md` §6.1): membership records, Memory and SQL stores, per-Entity management-capability resolution, and membership HTTP. Subject projection uses `backend.admin.subjects`. The unit does not import Metadata internals
- Entity database bootstrap process entry (`python -m backend.entity.bootstrap`): roles, schemas including `channel_dataset` (the reader role is not granted on it), `pgcrypto`, the `acl` schema, and migration of existing tables, run with admin credentials only
- Published `backend.entity.datasets`: create a dataset table from a query, read a page or a batch by `_ord`, check that the table has a row, and delete it. The module does not own the dataset registry or the lifecycle and does not import `channel`
- `entity/parameters.py` (Entity-owned System Parameter specs: `max_profile_combinations`, `access_log_retention_days`, `entity_query_timeout_sec`, `entity_query_max_rows`)
- Entity definition vectors in `entity_embeddings` and Entity index readiness in `entity_index_state`, both on the metadata database. Definition changes delete the projection row immediately. The package calls the published Model Service embedding API and does not import `metadata`
- Site `entity_embed` schedule and runner under `entity/embed_jobs/`. The kind is dispatched from `entity/tasks.py`
- Entity large queries under `entity/large_queries/` own the private registry, Job admission, worker execution, Parquet publication, expiry and signed downloads. Control tools and the internal download route are exposed by Entity MCP.
- Entity MCP host under `entity/mcp/` (`docs/api-contracts-entity-mcp.md`): Streamable HTTP at `/mcp/entity`, tool catalog including `search_entities`, and process entry `python -m backend.entity.mcp.http`. `search_entities` is not an admission-pool tool and is not a Metadata MCP tool. The process entry may import `worker.parameters`. The package does not import `metadata`
- `GET /mcp/entity/catalog` under `entity/routers/` (public `GET /api/mcp/entity/catalog`). Both MCP catalogs are HTTP reads on the general API, not stream endpoints.
- Domain use-case HTTP under `entity/routers/` (definition, `routers/memberships.py`, `routers/data.py`, `routers/monitoring.py`) and shapes under `entity/schemas/` (including `schemas/memberships.py`, `schemas/data.py`, `schemas/monitoring.py`)
- Entity Monitoring (`entity/monitoring/`) and `entity/liveness.py` (`docs/business-entity-monitoring.md`), plus daily `entity_volume_daily` snapshot (`system:entity-volume-snapshot`)
- Published API listed in `docs/backend-layout.md` §3

Must not contain:

- Owning the platform Job table (lives in `backend/jobs/`)
- An entity-database engine or pool in the Metadata MCP process. The Entity MCP process opens the entity reader pool and the signer pool, and does not open the owner pool. Persistent API opens entity owner and reader pools for the Entity Data API. The worker opens the owner pool for publish, drop, view regeneration, Data Channel SQL, and dataset-table operations against the entity database
- A superuser runtime connection, or an entity database that is the metadata database
- Entity Data API read-path SQL that selects from `entity_data` physical tables or stem views instead of a Profile View
- Duplicating the **Normalized Type** closed set, or importing `metadata` to obtain it. Attribute Type does not use Normalized Type
- Mapping, transform, lineage, or channel write admission (**Data Channel**)
- Importing `worker.app`
- Importing `channel`; the Entity publish confirmation reads incompatible write nodes through a port bound by composition
- Owning the dataset registry, the retention clocks, or the capacity ceiling (**Data Channel** owns those)
- Metadata MCP tools for Business Entity definition, the Entity Data API, Entity SQL, or `search_entities`. The Entity MCP host in `entity/mcp/` is the surface for those tools (`docs/api-contracts-entity-mcp.md`)
- `entity/present.py` importing `entity/table_name.py` or `entity/inbound.py`
- Owning User Group or Subject Attribute storage (lives in `admin/subjects/`)

Entity owns the entity Change Log. While the effective record has recording on, a trigger on each physical table appends an entry in the same transaction as the row write. The **Entity Data API** and Data Channel write nodes keep their own statements. Neither statement appends the log. `backend.entity.changes` is the published forward read: the greatest commit sequence on that stream when it opened, entries at or below it, and the purge mark. `backend.entity.history.service` is the authorized historical read: interactive history for a resolved subject, and incremental consumption as the System Identity. Channel does not read the change-log tables itself.

### 2.7 `backend/channel/`

Rules: `docs/business-data-channel.md`. HTTP: `docs/api-contracts-data-channel.md`.

Responsibilities:

- **Data Channel** definition, draft graph with `draft_revision`, immutable **Channel Version**s, and the activation switch (outside versions)
- Graph validation as a pure function over a graph and a reference resolver
- Keep business fields inside the node editor and business behavior inside its module. Shared configuration and lifecycle policy follow `docs/business-data-channel.md` §2 and §4.2. Source references declare their access level and field path.
- Node type catalog: each node type's configuration schema, ports, and execute function
- Node type modules under `channel/nodes/`. `nodes/spec.py` holds the shared declaration (`NodeType`, `PortSpec`). `nodes/__init__.py` is the only registry: an explicit catalog tuple exporting `list_node_types` and `get_node_type`. Each type is one module, `nodes/<family>/<name>.py`, and that module exports only `NODE_TYPE`. Family packages do not re-export types. Callers outside a node module import the registry or `nodes.spec`, not the node module. A type becomes its own directory (`spec.py` for the declaration, `config.py` for the configuration schema, `execute.py` for execution) when it gains an execute function or no longer fits one module
- Execution engine with n8n v1 semantics; it knows nothing about specific node types, storage, or Celery. With no stop node it runs every node reachable from the entry. With a stop node it runs that node's ancestor closure, including the node
- Expression evaluator and Code node sandbox (one reused subprocess per run; no network; allow-listed modules; time and memory limits)
- **Dataset Reference**s as claim checks. Channel owns the dataset registry and the lifecycle: retention, the capacity ceiling, purge, and cascade with the run record. The physical tables are `backend.entity.datasets`
- Entity writer: modes, match key, mapped attributes only, and head compatibility; writes through Entity's published row-write port. That port does not append the entity Change Log
- **Checkpoint** store: per (channel, node, stream) cursors. `read.changes` and `volume.changes_dataset` own entity streams. A proposal on the run becomes the stored cursor after the run completes with no stop node (or earlier when `state.checkpoint` executes with no stop node), and only forward
- Inbound HTTP admission, event ownership and response delivery belong to Channel. The Job store supplies lifecycle state and unfinished counts. PostgreSQL stores the original HTTP decision and event replay. Notifications carry only a Job id. The API reads the decision after registration, wake, reconnect and timeout. Waiting holds no request thread or pooled connection.
- Run records: node executions (including `container_seq` and `round`), preview storage for a successful execution under a Batch Read, and `failed_node_id` when `on_error` `stop` fails the run. **Channel Run Statistics** (`channel/stats.py`, `channel/stats_store.py`) keep one fact per terminal `channel_run` Job, split by `target` and by whether a retry is still due, and the hour rollups Channel Monitoring reads. `channel/monitoring/` is the published assessment (`docs/business-channel-monitoring.md`)
- **Channel Run** runner and triggers: `channel_run` Job kind, version resolution at start, a pinned version for rerun and `retry`, run-timeout checks between node executions, version supersede of unpinned runs, error workflow, `failure_streak`. User cancel kills the run's child process
- **Webhook** catalog and the `action.webhook` node that POSTs to one saved endpoint
- **Email Account** catalog and the `action.email` node that sends one plain-text message through one saved SMTP account
- **HTTP Account** catalog and the `action.http` node that sends one HTTP request and returns the response
- Schedule sync of Scheduled nodes to `channel_run` **Scheduled Task** rows, and the `channel_run` schedule projection adapter
- **Global Variable**, **Channel Variable**, and **Run Variable** values. The two durable kinds share one variable store. A **Run Variable** lives on that **Channel Run**'s execution.
- `channel/parameters.py` (Data Channel-owned System Parameter specs)
- Domain use-case HTTP under `channel/routers/` and shapes under `channel/schemas/`; own Celery task and kind dispatch (`channel/tasks.py`), discovered by `worker`
- Published API in `docs/backend-layout.md` §3

Must not contain:

- Owning the platform Job table (lives in `backend/jobs/`) or the Scheduled Task table (lives in `backend/worker/`)
- Entity Table DDL, Entity Version publish, or the entity Change Log (live in `backend/entity/`)
- Creating or dropping dataset tables in the entity database (`backend.entity.datasets` does that)
- Catalog, Locator, or Controlled Query internals (live in `backend/metadata/`); use their published modules
- An execution lock for `channel_run`
- Importing `worker.app`
- MCP tools for Data Channel

### 2.8 `backend/domains/`

Rules: `docs/business-domains.md`. HTTP: `docs/api-contracts-domains.md`.

Responsibilities:

- Hierarchical **Business Domain** nodes (`domains` table), name and description rules, tree aggregation, and Business Domain HTTP under `domains/routers/` and shapes under `domains/schemas/`
- Published `domains.api` for `require_domain_exists`, `expand_domain_ids`, `read_domain_refs_batch`, `DomainRef`, `DomainBreadcrumb`, and `DomainNotFound`
- Cross-package usage and panorama ports declared in `domains/service.py`, bound by `backend/domain_composition.py` from `main.py`
- Management audit events for a committed create, update, or delete

Must not contain:

- Importing `entity`, `channel`, or `tags`
- Importing `worker.app`

### 2.9 `backend/tags/`

Rules: `docs/business-tags.md`. HTTP: `docs/api-contracts-tags.md`.

Responsibilities:

- Platform **Tag** vocabulary: display name, comparison form, and optional description
- Tag assignments through the published `tags.api`: resolve-or-create, replace, add, remove, clear, list subject ids, and count by kind
- Tag collection HTTP under `tags/routers/` and shapes under `tags/schemas/`, including the subject page
- The subject-page port in `tags.subjects`, bound by composition to Entity and Channel display reads
- Management audit events for a committed create, update, or delete, and for a committed assignment change

Must not contain:

- Importing `entity` or `channel`
- Importing `worker.app`

### 2.10 `backend/worker/`

Responsibilities:

- Celery application factory and process entry (`celery -A backend.worker.app`)
- `worker/parameters.py` (composition `assemble_system_parameters`, Beat in-code constants, reaper interval derived from lost-detection)
- `worker/channel_links.py` (binds `ChannelEntityLinks` for the API, the Celery worker, and the supervised Job child; Entity MCP keeps `NullEntityChannelLinks`)
- `worker/commitment_fold.py` (upgrade-only: one cron commitment zone becomes the initial `schedule_timezone` row)
- **Scheduled Task** ORM, reaper schedule seed, trait flags (`hidden`, `locked`, `undeletable`, `store_only`), and Postgres-backed Beat scheduler
- Mechanism Scheduled Task HTTP (`worker/routers/`: list/get/patch/delete)
- Platform system tasks (for example stuck **Job** reaper)
- Discover and register domain and platform task modules
- Bind Celery request-id header transfer (not a Job column)

Must not contain:

- Domain collector logic (stay in `metadata/`)
- Interactive Console HTTP routes (pages stay in `frontend/`; mechanism REST is allowed)

Deploy **one** Beat replica. See `docs/env.md` §8.
Schedule Timezone / Instant rules: `docs/conventions-time.md`.

### 2.11 Celery Worker Process

Responsibilities:

- Consume Celery tasks (domain Jobs and platform system tasks) and run collectors/handlers
- Update **Job** status (and later catalog snapshots) in Postgres

Must not serve interactive Console HTTP traffic. Start commands: `docs/env.md` §8.

### 2.12 `backend/alembic/`

Responsibilities:

- Schema migration scripts and Alembic environment
- Read `DATABASE_URL` from settings (or alembic.ini override) and apply revisions

Must not contain:

- Business rules
- Runtime request handling

Alembic must import every domain model module so autogenerate sees the full schema.

### 2.13 `backend/tests/`

Responsibilities:

- Prove route behavior
- Prove auth error semantics
- Lock permission behavior before frontend integration
- Enforce layout/published-API import rules (`test_layout_imports.py` and friends)
- Optional `@pytest.mark.integration` against local Compose Postgres/Redis (isolated `refraq_test` + Redis DB `1`)

Priority:

- API-level tests first (default `memory` Store Backend)
- Domain tests second
- Integration tests third (local only)

## 3. Frontend Modules

### 3.1 `frontend/src/app/`

Responsibilities:

- Route tree
- Layouts
- Thin page entry files (prefer re-exporting from `features/`)

`frontend/src/app/console/layout.tsx` owns the shared protected Console layout. Keep it above all Route Groups. Under `frontend/src/app/console/`, name each workspace Route Group after its workspace id: `(workbench)`, `(data-access)`, `(business-entities)`, `(data-channels)`, `(governance)`, `(operations)`, `(integrations)`, `(identity)` and `(platform)`. They organize files, not URL segments, permission scopes or separate shell layouts. `(utilities)` holds MCP and Account Center pages outside workspaces. Its directory name does not make `account` a navigation utility. The `tokens` identity has no page.

| Page file relative to `frontend/src/app/console/` | Public page URL | Registered action |
| --- | --- | --- |
| `(workbench)/page.tsx` | `/console` | `dashboard.list` |
| `(data-channels)/channels/variables/page.tsx` | `/console/channels/variables` | `channel-variables.list` |
| `(operations)/monitoring/entities/[id]/page.tsx` | `/console/monitoring/entities/:id` | `entity-monitoring.show` |
| `(operations)/monitoring/channels/[id]/page.tsx` | `/console/monitoring/channels/:id` | `channel-monitoring.show` |
| `(data-access)/sources/[id]/schedules/page.tsx` | `/console/sources/:id/schedules` | `schedules.show` |
| `(utilities)/mcp/page.tsx` | `/console/mcp` | `mcp.list` |
| `(utilities)/account/page.tsx` | `/console/account` | `account.show` |

The Source-related schedules page lives with the Source routes but belongs to `schedules` in Operations. Resolve module ownership by the registered action, not the folder or URL prefix. Keep `(utilities)/mcp/layout.tsx` local to the MCP pages.

Must not contain:

- Long-lived API client state
- Raw permission rules duplicated from backend
- Large resource CRUD orchestration (belongs in `features/`)

### 3.2 `frontend/src/features/`

Feature paths follow business ownership, not the sidebar. `metadata/` groups Sources, Catalog, Mirrors and Type Mappings. `entities/` groups definitions, dictionaries and monitoring; `channels/` groups definitions, variables, dataset usage and monitoring. `domains/` and `tags/` remain independent. `operations/` owns Job and Scheduled Task screens. Shared integrations, identity administration and platform configuration live in `integrations/`, `identity/` and `platform/`. `account/tokens/` belongs to Account Center.

`console/navigation/` consumes the authorized navigation response. `console/module-identity/` resolves routes and actions. Neither feature directories nor route groups declare a second navigation catalog.

Responsibilities:

- Resource-scoped UI slices (types, list/create/edit views)
- Page-level orchestration that uses Refine hooks

Must not contain:

- Framework provider wiring (belongs in `providers/`)
- Authoritative permission matrix (backend remains source of truth)

### 3.3 `frontend/src/providers/`

Responsibilities:

- Bridge framework-level concerns into the app
- Auth provider
- Data provider
- Access-control provider
- i18n provider (create the Refine adapter inside a `react-i18next` / `next-i18next` subscriber such as `RefineRoot`; `changeLocale` must use `useChangeLanguage`; do not remount the tree with a locale `key` to refresh UI)
- Notification provider

Providers integrate authentication and permission state with the Console.

### 3.4 `frontend/src/components/`

Responsibilities:

- Reusable UI building blocks
- Shared layout shells and feedback primitives (`PageChrome`, remaining-space `FillColumn`, `ListTable`, `CreateListAction`, `ConfirmActionModal`)
- The Console shell renders `sections` as sidebar workspaces, follows the supplied workspace `route` and shows horizontal module links when the active workspace has more than one visible module. `utilities` supplies the global MCP link. The account menu is separate. The shell does not derive a menu from the full identity catalog.

Must not contain:

- Page-specific orchestration
- Permission truth

### 3.5 `frontend/src/lib/`

Responsibilities:

- Shared API helpers
- `mcp-paths.ts` defines the two public MCP paths. `mcp-proxy.ts` selects the matching upstream and streams the response. These are not `/api` rewrites.
- Small framework-agnostic utility code
- Offset Page types and page-math helpers (`lib/pagination.ts`); paged-list generation / reset / load results live in `lib/paged-list-session.ts`; list status decisions live in `lib/list-state.ts` (`listPresentationOf` returns `{ state, refreshing }`); Console Offset Page fetch state is `hooks/usePagedList.ts`; HTTP Console lists use `hooks/useConsolePagedList.ts`; `components/display/ListTable.tsx` binds the session and composes `ListPager`

Must not contain:

- Page rendering
- Business workflows that belong in providers or pages

### 3.6 `frontend/src/locales/`

Responsibilities:

- Language resources
- Stable translation keys

Locale set is open-ended and owned by `frontend/src/providers/locale-catalog.ts` (code + native label). That catalog feeds i18next `supportedLngs`. The catalog **native label** is for **language identity** only: the top-bar language switcher and Account Center UI-language select. It is not reused for configuration-slot chrome.

When a Console surface labels a **catalog locale as a configuration slot** (for example, Site Branding tabs over `brand_names` / `taglines`), the label follows the **current UI language** via i18n keys `locale.label.<code>` in each `locales/<lng>/common.json`. Do not use the catalog native label there.

Preference persistence uses a **cookie** `refraq.locale` (via `next-i18next` `createProxy` + `useChangeLanguage`). Detection order is **cookie → `NEXT_PUBLIC_DEFAULT_LOCALE` (fallback)**; do **not** use navigator, Accept-Language, query, or localStorage for negotiation. `localStorage` is no longer read after migration; a one-time client bridge may copy a legacy `localStorage` value into the cookie on first load, then clear it.

Integration: `frontend/i18n.config.ts` + `next-i18next` (`createProxy`, `getT` / `getResources`) wrapped by `frontend/src/providers/app-i18n-provider.tsx`. SSR hydrates only the current language via `getResources`; the client injects a custom `I18nProvider` `use` backend (`i18next-resources-to-backend` + dynamic `import` of `locales/<lng>/<ns>.json`, same source as `resourceLoader`) so other locales load on demand when switching. The Refine i18n adapter is still created inside a client subscriber (`RefineRoot`); do not remount the tree with a locale `key` to refresh UI. Locale switching must go through `useChangeLanguage` (cookie + server re-render), not a bare `i18n.changeLanguage`.

To add a locale: add `locales/<code>/common.json`, register it in `i18n.config.ts` `resourceLoader` / `supportedLngs` (via `LOCALE_CATALOG`), append one row to `LOCALE_CATALOG`, and add `locale.label.<code>` to **every** existing `locales/<lng>/common.json` (configuration-slot chrome in each UI language).

## 4. Allowed Dependencies

### 4.1 Backend

See the whitelist in `docs/backend-layout.md` §8. Summary:

- `core` → no business packages except `upgrade` → published `admin` / `worker.api` / `worker.parameters`
- `admin` → `core` (+ own modules)
- `jobs` → `core`; published `admin` (including System Parameter resolver) when needed; process entry `job_child` may import `worker.parameters` and `worker.channel_links`
- `metadata` → `core`; published `admin` / `jobs`; published `worker.api` / `worker.errors` / `worker.schemas` / `worker.schedules`; process entries `mcp_http` / `mcp_server` may import `worker.parameters`
- `entity` → `core`; published `admin` (including `admin.subjects` and the System Parameter resolver) / `jobs`; published `domains.api`; published `tags.api`. Process entry `entity.mcp.http` may import `worker.parameters`. `entity` must not import `metadata`
- `channel` → `core`; published `admin` / `jobs` / `worker.api` / `worker.errors` / `worker.schemas` / `worker.schedules` / `worker.due`; published `metadata` and `entity` modules listed for Data Channel use, including `entity.heads`, `entity.datasets`, and `entity.history.service` (`docs/backend-layout.md` §3); published `domains.api`; published `tags.api`
- `domains` → `core`; published `admin`. Must not import `entity`, `channel`, or `tags`
- `tags` → `core`; published `admin`. Must not import `entity`, `channel`, or `domains`
- `worker` → `core`; published surfaces for assembly, including `entity.tasks` and `channel.tasks`
- `main` → `core` + package routers / bootstrap via published surfaces
- `alembic` → `core` Base + every package `models` module

### 4.2 Frontend

- `app/` → `features/`, `providers/`, `components/`, `lib/`
- `features/` → `providers/` (hooks/types only via Refine), `components/`, `lib/`
- `features/operations/schedules` → `features/operations/jobs` (Job type, cancel, detail modal, trigger presentation); `features/metadata/sources` (`getSource` for related-schedules workbench title only)
- `features/metadata/sources` → `features/operations/jobs` (Structure Diff detail opens Job observe modal only); `features/operations/schedules` (Scheduled Task types)
- `features/operations/jobs` must not import `features/metadata/sources` or `features/operations/schedules`
- `providers/` → `lib/`
- `components/` → `lib/` only for light helpers

## 5. Forbidden Coupling

1. Do not import frontend files into backend
2. Do not let persistence stores shape UI labels or page logic
3. Do not let frontend components define the authoritative permission matrix
4. Do not scatter login/session logic across many pages; keep it in providers and route guards
5. Do not house Job observation UI or `/jobs` HTTP in `features/metadata/sources` (belongs in `features/operations/jobs`)
6. Do not import `worker.app` from domain or HTTP adapters
7. Do not subclass concrete `admin.errors` types from product domains or platform primitives (use `core.errors.AppError`)
8. Do not import `entity` from `metadata`, and do not import `metadata` from `entity`. `metadata` importing an entity job runner would close a package-level cycle.
9. Do not import `channel` from `metadata` or `entity`. The coupling direction is `channel` → published `metadata` / `entity`; reverse needs go through ports bound by composition.
10. Do not import `tags` or `domains` from `admin` or `metadata`. `entity` and `channel` may import published `tags.api` and `domains.api` only. `domains` imports `core` and published `admin` only, and does not import `entity`, `channel`, or `tags`. `tags` imports `core` and published `admin` only, and does not import `entity`, `channel`, or `domains`.

## 6. Foundation and Console Ownership

The **Management Foundation** owns authentication and authorization. The **Management Console** consumes the resulting identities, permissions and navigation:

- Login API contract: `backend/admin/schemas/` + `backend/admin/routers/`
- Credential verification and session issuance: `backend/admin/`
- Session persistence and lookup: `backend/admin/session_store.py` (and related stores)
- Current-user fetch and logout wiring: `frontend/src/providers/`
- Login page UI: `frontend/src/app/login/`
- Protected layout behavior: `frontend/src/app/console/layout.tsx` across all workspaces and utilities
- User resource UI: `frontend/src/features/identity/users/` (including the User record's groups and Subject Attribute values)
- User Group and Subject Attribute UI: `frontend/src/features/identity/subjects/`
- Role resource UI: `frontend/src/features/identity/roles/`
- Entity access control tab, preview, and Entity data page: `frontend/src/features/entities/definitions/`
- `GET /console/navigation` (public `GET /api/console/navigation`): `backend/admin/routers/console.py` calls `build_navigation`. The first module remaining after `actions.list` filtering determines each workspace's landing route. Empty workspaces and sections are omitted.
- `GET /console/module-identities` (public `GET /api/console/module-identities`): the same router passes `CONSOLE_MODULE_CATALOG` to `ModuleIdentitiesResponse.from_catalog` without per-module filtering. `python -m backend.admin.console.codegen` generates `frontend/src/features/console/module-identity/generated-ids.ts` and `generated-catalog.ts` from the same response. Use `python -m backend.admin.console.codegen --check` to check for drift.
- Console route ACL: `frontend/src/components/access/PageCanAccess.tsx` + `frontend/src/features/console/module-identity/adapters.ts` (`matchPath`)
- Platform settings API: `backend/admin/system_parameters/` (mechanism HTTP) + `<package>/parameters.py` declarations
- Settings UI: `frontend/src/features/platform/settings/`
- Site Branding API: `backend/admin/branding/`
- Site Branding resolution, management page, and preview: `frontend/src/features/platform/branding/`
- Model Service API: `backend/admin/model_services/`
- Model Service Console: `frontend/src/features/integrations/model-services/`
- Webhook API: `backend/channel/routers/` and `backend/channel/` Webhook store
- Webhook Console: `frontend/src/features/integrations/webhooks/`
- Email Account API: `backend/channel/routers/` and `backend/channel/` Email Account store
- Email Account Console: `frontend/src/features/integrations/email-accounts/`
- HTTP Account API: `backend/channel/routers/` and `backend/channel/` HTTP Account store
- HTTP Account Console: `frontend/src/features/integrations/http-accounts/`
- Inbound Credential Console: `frontend/src/features/integrations/inbound-credentials/`
- Site Branding framework consumption and theme bridge: `frontend/src/providers/`; server-rendered public branding fetch: `frontend/src/features/platform/branding/server.ts`

## 7. Data, Operations and Platform Console Ownership

- Job observation (list, detail, logs, cancel, trigger presentation): `frontend/src/features/operations/jobs/`
- Scheduled Task definition workbench (platform list, Source related-schedules page `/console/sources/:id/schedules`, run-now, related Jobs HTTP): `frontend/src/features/operations/schedules/`
- Source / Structure Diff: `frontend/src/features/metadata/sources/`; Catalog: `frontend/src/features/metadata/catalog/`. Neither owns Job types or `/jobs` HTTP.
- Source registry HTTP: `frontend/src/features/metadata/sources/api/sources.ts`
- Current catalog HTTP: `frontend/src/features/metadata/catalog/api/catalog.ts`
- Object Semantics HTTP: `frontend/src/features/metadata/catalog/api/semantics.ts`
- Join Path HTTP: `frontend/src/features/metadata/catalog/api/joins.ts`
- Catalog Sample HTTP: `frontend/src/features/metadata/catalog/api/sample.ts`; Console ACL is identity action `sample` (`catalog:sample`)
- Structure Diff HTTP: `frontend/src/features/metadata/sources/api/structure-diffs.ts`
- Catalog Object Console logic: `frontend/src/features/metadata/catalog/detail/` (`sampleFilters`, `columnDrafts`, `joinEdges`, `catalogStatus`)
- Global MCP utility: `frontend/src/features/mcp/` (overview `/console/mcp`, Metadata detail `/console/mcp/metadata`, Entity detail `/console/mcp/entity`). The same-origin stream handlers are `frontend/src/app/mcp/metadata/route.ts` for `/mcp/metadata` and `frontend/src/app/mcp/entity/route.ts` for `/mcp/entity`. The root `/mcp` has no handler, alias or redirect.
- Channel variables: `/console/channels/variables` in `data-channels` reads `GET /channel-variables` (public `GET /api/channel-variables`). This static page takes precedence over `/console/channels/:id`.
- Host screen (`/console/host` in `platform`): `frontend/src/features/platform/host/` and `backend/admin/host/`. The screen reads `GET /host` from the series store. That read is not process `/metrics`, and it does not draw process-capacity gauges
- Service Health screen (`/console/services`), Metadata Service Health detail (`/console/services/metadata`), Call Usage Ledger (`admin.service_health.usage`), and home window (`ops_service_health`, `metadata_mcp_health`): `frontend/src/features/platform/service-health/` and `backend/admin/service_health/` (`docs/business-service-health.md`)
- Entity Monitoring (`/console/monitoring/entities`, `/console/monitoring/entities/:id`) and home window (`entity_serving_health`): `frontend/src/features/entities/monitoring/` and `backend/entity/monitoring/`. The HTTP collection is `GET /entities/monitoring` (public `GET /api/entities/monitoring`); see `docs/api-contracts-entity-monitoring.md`.
- Channel Monitoring (`/console/monitoring/channels`, `/console/monitoring/channels/:id`) and the Channels home windows: `frontend/src/features/channels/monitoring/` and `backend/channel/monitoring/`. The HTTP collection is `GET /channels/monitoring` (public `GET /api/channels/monitoring`); see `docs/api-contracts-channel-monitoring.md`.

## 8. Non-Goals

- Using workspace placement or Route Groups as a second module registry.
- Treating UI action checks as substitutes for backend authorization.
