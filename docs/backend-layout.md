# refraq Backend Layout Contract

## 1. Purpose

This document defines the package tiers, published APIs, placement and allowed dependencies of `backend/`. It does not define page composition or HTTP payloads.

Related boundaries:

- Architecture and module responsibilities: `docs/architecture.md` and `docs/modules.md`.
- Console registration and HTTP responses: `docs/business-management-console.md` and `docs/api-contracts-console.md`.
- Resource boundaries: `docs/api-contracts-oauth.md` and `docs/api-contracts-entity-data.md`.

### 1.1 Package Tiers

Every top-level package belongs to exactly one tier:

| Tier | Meaning | Current members | Add a package when |
|------|---------|-----------------|--------------------|
| **Shared kernel** | Stable infrastructure and cross-package primitives with no product use-case rules | `core` (includes `core.time` as the sole Instant/Clock entry) | Multiple parties need it, and it does not express a business use case |
| **Platform kernel** | Site-enabling capability; product domains may depend on its **published API** | `admin` (Management Foundation) | Independent model/lifecycle; real code; language is people/authz/session/audit, not a product domain |
| **Platform primitive** | Mechanism reusable by domains; **owns mechanism-resource HTTP**; does **not** own domain use-case HTTP | `jobs` (Job lifecycle) | Model is mechanistic (kind + opaque input), not one domain's resource facade |
| **Product domain** | Business-language boundary; vertically coherent | `metadata`, `entity`, `channel` (Data Channel; created with its first real code), `domains` (Business Domain), `tags` (Tag vocabulary) | Distinct business language; real code; mixing into another package keeps causing friction |
| **Runtime** | Process/queue/scheduler assembly; owns **Scheduled Task** | `worker` | Needs its own process entry or Beat; do not invent another product domain for that |

New packages: choose a tier first, then land real code. **No empty shell packages.**

**Scheduled Task ownership (fixed):** `worker` owns the Scheduled Task table and Beat. `jobs` owns only the Job table. No dual ownership.

## 2. Package Tree

Directory shape is illustrative, not a mandate for every filename.

```text
backend/
  main.py                 # composition root: mount published routers; Site Bootstrap
  domain_composition.py   # composition adapters for Business Domain ports
  core/                   # shared kernel: config, DB/Redis, time (Instant/Clock), upgrade, AppError, probes
  admin/                  # platform kernel (Identity / RBAC / Console foundation)
    console/              # module identities, navigation structure, projections and code generation
      catalog.py structure.py projection.py codegen.py
    routers/console.py    # Console HTTP adapter
    schemas/console.py    # Console wire shapes
    principal.py mcp_gate.py
    oauth/                # delegated access and resource discovery
    federation/           # OIDC provider, binding, pending, and provisioning language unit
    branding/             # Site Branding configuration and asset language unit
    model_services/       # Model Service registry, shared embedding call, purpose state, connectivity test
    subjects/             # User Group, membership, Subject Attribute definitions and values, subject resolver
    # published modules listed in §3
    models.py *_store.py permissions.py …
    schemas/ routers/     # this package's HTTP shapes and adapters
  jobs/                   # Job platform primitive
    models.py store.py …
    schemas/ routers/     # mechanism HTTP by Job id (get/cancel); no domain use-case HTTP
  metadata/               # product domain: Source / Catalog / structure and join-detection Job use cases
    models.py errors.py sources/ catalog/ connectors/ structure_jobs/ join_detection_jobs/
    schemas/ routers/     # domain use-case HTTP
    mcp_catalog.py mcp_guidance.py mcp_server.py mcp_http.py tasks.py
  entity/                 # product domain: Business Entity / version / publish and drop Jobs / Entity Data API / access control / Entity MCP
    models.py errors.py tasks.py parameters.py bootstrap.py
    data/                 # Entity Data API core (not HTTP); routers/schemas stay sibling
    access/               # Entity Access Control: policy store, DSL, compiler, views, signed context, access log
    history/              # Historical change read: interactive history and incremental consumption
    large_queries/        # Private query registry, supervised Parquet writer and download tickets
    mcp/                  # Entity MCP host: catalog, tools, HTTP process entry (not imported by metadata)
    schemas/ routers/     # definition + Entity Data API + Entity MCP catalog HTTP (published entity.routers.*)
  channel/                # product domain: Data Channel definition / versions / Channel Run / triggers / checkpoints
    models.py errors.py tasks.py parameters.py
    schemas/ routers/     # Data Channel use-case HTTP
  domains/                # product domain: Business Domain hierarchy and ports
    models.py errors.py names.py records.py ids.py store.py service.py api.py
    schemas/ routers/     # Business Domain HTTP; published domains.api and domains.routers
  tags/                   # product domain: Tag vocabulary
    models.py errors.py names.py store.py service.py
    schemas/ routers/     # Tag collection HTTP; no published module
  worker/                 # runtime: Celery app, Beat, Scheduled Task, system tasks, discovery
    models.py schedules.py scheduler.py …
    schemas/ routers/     # mechanism Scheduled Task HTTP (list/get/patch/delete); no Console pages
  alembic/
  tests/                  # includes dependency / published-API enforcement tests
```

## 3. Published API

Each **platform kernel / platform primitive / product domain** package has an explicit published surface.

- **Form:** the module set listed below, plus each module's export list (`__all__` or equivalent). Other packages import only symbols from these paths.
- **Internal:** stores, ORM, private helpers, and modules not listed here.
- **Forbidden:** re-exporting store/ORM internals through a published module to evade enforcement.
- **Composition / runtime** (`main`, `worker`) may import published APIs and adapter entry modules needed for assembly (routers, task modules). They still must not reach unpublished store internals unless that entry *is* the published adapter.

### 3.1 `admin` Published Modules

| Module | Published for |
|--------|----------------|
| `backend.admin.deps` | Current user, PAT/Bearer resolution, actor token id, session cookie helpers and `bind_resource_surface` for the Entity Data API |
| `backend.admin.user_permissions` | Effective Permission union and Role-source resolution for a User |
| `backend.admin.principal` | Sealed immutable `Principal`, `VerifiedOrigin`, `ResourceSurface`, `current_principal`, `current_actor_token_id`. Resource paths are `/api`, `/api/data`, `/mcp/metadata` and `/mcp/entity` |
| `backend.admin.mcp_gate` | Shared `McpResourceGate` ASGI gate for `/mcp/metadata` and `/mcp/entity` with RFC 9728 `WWW-Authenticate` challenges |
| `backend.admin.lifecycle` | Single User disable/enable/cascade-revocation seam (`disable_user`, `enable_user`) |
| `backend.admin.oauth.router` | OAuth Client admin HTTP, `POST /oauth/token` (public `POST /api/oauth/token`), and RFC 8414 / RFC 9728 `.well-known` metadata (mounted by `main` only) |
| `backend.admin.scim.router` | Per-Identity-Provider SCIM 2.0 `/scim/v2` Service Provider HTTP (mounted by `main` only) |
| `backend.admin.permissions` | Permission catalog helpers used by MCP and deps |
| `backend.admin.errors` | Foundation error types (subclass `core.errors.AppError`) |
| `backend.admin.audit` | `persist_audit_event` |
| `backend.admin.roles` | `ensure_system_role`, `seed_roles`, `effective_permissions`, `SUPER_ADMIN_KEY`, role write helpers used by composition |
| `backend.admin.security` | Password/session id helpers used by composition |
| `backend.admin.user_store` | `UserRecord`, `UserStore`, `get_user_store`, `reset_user_store` (typing + bootstrap) |
| `backend.admin.role_store` | `RoleRecord`, `RoleStore`, `get_role_store`, `reset_role_store` |
| `backend.admin.session_store` | `SessionStore`, `get_session_store`, `reset_session_store` |
| `backend.admin.token_store` | Token store ports used by deps/tokens HTTP |
| `backend.admin.audit_store` | Audit store ports used by audit HTTP / writers |
| `backend.admin.federation` | Identity Provider, OIDC authorization-code flow, External Subject binding, pending identity, and provisioning APIs |
| `backend.admin.model_services` | Shared embedding call and Model Service snapshot for Catalog Search and Entity semantic search (`embed_texts`, `get_embedding_runtime`, `mark_embedding_ready`, bind of the catalog-embed and entity-embed job ports). `embed_texts(texts, *, expected_generation, expected_control_revision=None)` does not return credentials. Processing contract `prefix-1024-l2-v1` |
| `backend.admin.subjects` | `project_subjects` provides bulk, viewer-scoped labels for Entity access and Source memberships. Subject resolution for Entity access: a User's group ids and effective Subject Attribute values, the Subject Attribute definition catalog, User Group and User existence for subject pickers; bind of the dictionary-code validation port (composition injects the adapter so `admin` never imports `entity`). HTTP router mounted by `main` |
| `backend.admin.host` | Host occupancy read (`GET /host`): Prometheus query and series mapping for the `platform` workspace's Host page. Mounted by `main`. This read is the series store. It is not the unpublished process `/metrics` endpoint and does not return process-capacity gauges |
| `backend.admin.service_health` | Service Health telemetry (`service_events` store, 7-day purge, `usage.py` Call Usage Ledger with `summarize_call_usage` / `slo_attainment` / `redact_actors`, `liveness.py` `AdminProcessLiveness.probe`, Prometheus + event aggregation, attention signal provider, and `/console/service-*` HTTP routes). Mounted by `main`; composition binds the `entity_access_logs` correlation port |
| `backend.admin.dashboard` | Console home 12-column free-grid layout catalog, RBAC filter, geometry/config validator, `user_dashboard_layouts` store, and cross-package signal port (`dashboard_composition.py` binds domain signal readers at startup) |
| `backend.admin.system_parameters` | System Parameter mechanism (registry, occupy, `read_stored_parameter` / `resolve_int`, store reset). Does not name domain knobs |
| `backend.admin.parameters` | Admin-owned parameter specs and typed accessors |
| `backend.admin.routers.*` | Foundation HTTP adapters, including `backend.admin.routers.console` for navigation, identities and dashboard operations (mounted by `main` only) |

Import the leaf module that owns the symbol. Do not add a pure re-export facade.

### 3.2 `jobs` Published Modules

| Module | Published for |
|--------|----------------|
| `backend.jobs.api` | Seam policy only: `present_jobs` (JobRecord→JobOut), `revoke_queued_delivery`, `should_revoke_queued_delivery`, schedule-name port bind (`bind_schedule_name_store` / `get_schedule_name_store`); composition injects the Scheduled Task name adapter so `jobs` never imports `worker` |
| `backend.jobs.admission` | Platform Job admission (`register_admission_kind`, `admit_job`, `sweep_admitted_jobs`, `AdmissionTicket`) |
| `backend.jobs.parameters` | Job-owned parameter specs and typed accessors (`job_lost_detection_sec`, reaper grace) |
| `backend.jobs.store` | Store port used by domain facades and reaper (create/get/status transitions, `JobRecord`, `TERMINAL`, `append_job_log`, `format_job_log_line`; `create` / terminal CAS accept an optional SQLAlchemy session so a caller can join an existing transaction). `register_terminal_observer(kind, fn)` runs `fn(record, session)` only after a compare-and-swap actually changes status. `new_job_id` can allocate the identity before `create_queued_job`. A shared session supports `latest_for_input(kind, key, value, unfinished=True)` for serialized domain enqueue, `get(..., for_update=True)` for ownership checks and `count_unfinished(kind, trigger_kind, trigger_ref)` for a single queued and running count. Domain callers own serialization of their admission decisions. A caller-owned session is passed through and observer errors propagate with that transaction. A store-owned session isolates observer errors in a savepoint so the terminal status still commits |
| `backend.jobs.supervise` | Run a claimed Job under supervision (`supervise`). Domain task modules call it so a cancel kills the worker child. Memory stores stay in-process. Not a store re-export |
| `backend.jobs.errors` | Mechanism Job errors (`JobNotFound`, `JobNotCancellable`, …) |
| `backend.jobs.schemas.*` | Mechanism Job response shapes (shared with domain facades) |
| `backend.jobs.routers.*` | Mechanism-resource HTTP (by Job id); mounted by `main` |

### 3.3 `metadata` Published Modules

| Module | Published for |
|--------|----------------|
| `backend.metadata.errors` | Domain errors (subclass `AppError`, not `admin` concrete types) |
| `backend.metadata.source_access` | Source Membership persistence and resolution of effective level, effective permissions on one Source, and the Source ids where a User holds a Permission. Not the membership HTTP surface |
| `backend.metadata.source_jobs` | Domain minting of structure and join-detection **Jobs** via **Scheduled Task** (due / run-now); Beat Celery entries (`fire_scheduled_structure`, `fire_scheduled_join_detection`). Does not enforce **Kind execution lock** at mint — that is Job execution |
| `backend.metadata.catalog_embed_jobs` | Site embed schedule seed / run-now, active-job probe, index cleanup, latest-job view bound into admin; Job runner |
| `backend.metadata.source_schedules` | Metadata facade onto platform schedules: operator projection (`public_schedule`: work_kind + target), opaque `owner_ref` register/withdraw, per-kind product-default seed on Source create / mutating Source update. Closed work kinds: `structure`, `join_detection`. Not schedule ownership by Source |
| `backend.metadata.type_mappings.seeds` | Product Type Mapping seed occupy (`ensure_product_type_mappings`) for Foundation Upgrade / Site Bootstrap |
| `backend.metadata.parameters` | Metadata-owned parameter specs and typed accessors (`query_timeout_sec`, `query_max_rows`) |
| `backend.metadata.source_writes` | Resolve bound write targets and write projected chunks through Metadata-owned database adapters. Business nodes consume this API under `docs/business-data-channel.md` §2 and §4.2. |
| `backend.metadata.source_statements` | Execute one author statement on a registered Source (`execute_source_statement`, `source_exists`) and return the driver result. Not Controlled Query |
| `backend.metadata.query.service` | Controlled Query and Catalog Sample (`run_controlled_query`, `run_catalog_sample`). A Data Channel live Source query calls `run_controlled_query` as the System Identity |
| `backend.metadata.mcp_catalog` | Metadata MCP public path and tool catalog shared by `GET /mcp/metadata/catalog` and `tools/list` |
| `backend.metadata.mcp_server` | MCP tool host (stdio / in-process handlers). The stdio process entry assembles System Parameters |
| `backend.metadata.mcp_http` | Metadata MCP Streamable HTTP process entry at `POST /mcp/metadata`; assembles System Parameters |
| `backend.metadata.service_health` | Read-only Metadata external service health summary (`GET /metadata/service-health`) and dashboard signal adapter |
| `backend.metadata.collection_health` | Read-only Source collection health summary (`GET /sources/collection-health`) and dashboard signal adapter |
| `backend.metadata.tasks` | Job kind handler dispatch (`run_job`); discovered by `worker` |
| `backend.metadata.routers.*` | Domain use-case HTTP, including `GET /mcp/metadata/catalog`; mounted by `main` |

`backend.metadata.catalog.normalized_type` is an internal catalog module. **Attribute Type** does not import it.

**Source capture placement:** Source capture configuration, encrypted capture credential storage, snapshot-window rules, readiness policy, and connector lifecycle/signaling orchestration belong to a `metadata` language unit, not `core`, `channel`, or the ordinary query connector registry. Source HTTP remains under metadata's adapters. Runtime composition binds scheduling and external adapters; business modules do not import `worker.app`. Capture-to-mirror/applier collaboration uses composition-bound ports, not a reverse import of `entity` or `channel`. Physical placement in the entity database does not change package dependency rules. Published Metadata Mirror APIs include `backend.metadata.mirrors.service` for registry and capture lifecycle and `backend.metadata.mirrors.history` for protected History and invalidation. Row readers and authorization helpers stay inside Metadata. Runtime and deployment interfaces include `backend.metadata.mirrors.application`, `backend.metadata.mirrors.publication`, `backend.metadata.mirrors.bootstrap`, `backend.metadata.capture.runtime`, and the standalone `backend.metadata.capture.credential_receiver` process. Their callable and transaction contracts are in `docs/api-contracts-source-mirrors.md` §3. `backend.metadata.capture.engines` is the registry of Source engines with a conformance-tested capture path; `capture/scope.py` holds the pure scope helpers so the registry never imports `capture/control.py`. Runtime composition binds external adapters. Metadata owns `source_mirror`/`source_mirror_state` even in the entity database. Foundation's `backend.admin.notifications.service` publishes only transactional redacted `enqueue_notification` to product callers. Composition adapters are `router.create_router`, `configuration.EgressPolicy` / `ensure_routes_verified` and `delivery.DeliveryBudget` / `deliver_due`; only composition/runtime imports these entries. Notification ORM/storage remain internal, with no product import back into Foundation adapters. Exact deployer-owned optional target/notification settings and independent process configuration are `docs/env.md` §§1.2-1.4.

### 3.4 `entity` Published Modules

`entity` is a **product domain** package. It owns Business Entity definition, versioning, publish, the Job kinds that create or drop an Entity Table or regenerate Profile Views, the **Entity Data API**, **Entity Access Control**, **Entity Membership**, and the **Entity MCP endpoint**. Core data-plane logic lives in `entity/data/`; access control is the language unit `entity/access/`; membership and per-Entity management rights are `entity/management/`; the MCP host is `entity/mcp/`; HTTP and request shapes stay in `entity/routers/` and `entity/schemas/` alongside definition (not under `entity/data/`, `entity/access/`, or `entity/management/`). `entity/data/` reaches access control only through `entity/access/` orchestration modules, never its store. `entity/access/membership.py` keeps data-read membership semantics. `entity/management/` uses `backend.admin.subjects` and does not import Metadata internals. `entity` does not import `metadata`.

| Module | Published for |
|--------|----------------|
| `backend.entity.errors` | Domain errors (subclass `AppError`, not `admin` concrete types) |
| `backend.entity.embed_jobs` | Site entity-embed schedule seed / run-now, active-job probe, index cleanup, and the Job runner bound into admin |
| `backend.entity.tasks` | Job kind handler dispatch (`entity_reconcile`, `entity_table_drop`, `entity_access_views`, `entity_embed`), access-log retention purge, and the change-log retention purge that `backend.worker.tasks.purge_change_logs` runs; discovered by `worker`. Not registered on `metadata.tasks` |
| `backend.entity.parameters` | Entity-owned System Parameter specs and typed accessors (`max_profile_combinations`, `access_log_retention_days`, `entity_query_timeout_sec`, `entity_query_max_rows`; groups `entity_access` and `entity`); collected by `worker.parameters` assembly |
| `backend.entity.bootstrap` | Entity database bootstrap process entry (`python -m backend.entity.bootstrap`); uses `ENTITY_ADMIN_DATABASE_URL` only |
| `backend.entity.dictionaries.active_codes` | Active dictionary codes, bound into subject attributes by composition |
| `backend.entity.heads` | Current published head shape by Entity id (`get_entity_head`): attribute name, type, unique, required, and Business Key. Also `resolve_entity_ids_by_table_names` and `resolve_relation_names_by_entity_ids` for stem and physical version relation names. Data Channel validation and SQL reference binding read this and do not import Entity stores |
| `backend.entity.rows` | Head-table row read and batch write by Entity id (`read_rows`, `write_rows`), executed as a given User through Entity Access Control. Data Channel runs pass the System Identity. Does not import `channel` |
| `backend.entity.changes` | Change-log bounds for one Business Entity (`capture_bound`, `purge_mark`, `recording_enabled`, `commit_seq_ready`, `legacy_commit_position`). `capture_bound` is the greatest visible commit sequence. Projected pages are `entity.history.service`. Does not import `channel` |
| `backend.entity.history.service` | Historical change reads for one Business Entity (`read_history`, `read_incremental`, `iter_incremental_dataset_chunks`). `iter_incremental_dataset_chunks` streams projected rows without a `channel_dataset` table. One resolved subject and one current policy per call or page; stored images stay unchanged. Interactive history takes the caller. Incremental consumption loads the System Identity. Does not import `channel` |
| `backend.entity.statements` | Execute one statement on the entity owner connection (`execute_entity_statement`) for Data Channel SQL that selects the entity database. Sets `search_path` to `entity_data` for that transaction. `prepare` loads statement-scoped temporary tables and is rejected when `autocommit` is true. |
| `backend.entity.datasets` | Create, read, and drop run-scoped dataset tables in entity-database schema `channel_dataset` (the reader role is not granted): a query that builds the table, a page or a batch by `_ord`, an existence check, and delete. Streamed query rows use a named server cursor that is closed before the transaction ends. Does not import `channel`. Channel owns the registry and the lifecycle |
| `backend.entity.publish_confirmation` | Port a Data Channel adapter fills with write nodes a candidate head would make incompatible; bound by composition. Entity HTTP calls it and does not import `channel` |
| `backend.entity.channel_links` | Port a Data Channel adapter fills with effective write and read channels for Entity list and detail. Entity HTTP calls it and does not import `channel` |
| `backend.entity.subject_displays` | Short Entity rows (`id`, `name`, `table_name`, `deprecated_at`, `ever_published`) for ids the caller can open. Missing and hidden ids are omitted. Bound by composition into the Tag subject page. Does not import `channel` or `tags` |
| `backend.entity.liveness` | `ProcessLivenessPort` port for Entity MCP readyz + Prometheus `up` liveness, bound by composition (`admin.service_health.liveness`) without `admin` importing `entity` |
| `backend.entity.monitoring` | Deep module for Entity Monitoring Center (`assess_fleet`, `assess_entity`, `assess_entity_mcp`, `viewer_for`, `collect_entity_health_signals`, `entity_access_logs_for_request`) and daily `entity_volume_daily` snapshots (`docs/business-entity-monitoring.md`) |
| `backend.entity.management` | Per-Entity management-capability resolution and Entity Membership reads used by composition, including `GET /users/{user_id}/entity-management`. Does not import `metadata` |
| `backend.entity.routers.*` | Domain use-case HTTP (definition, membership, access management, Entity Data API under `/data/v1`, Entity Monitoring and `GET /mcp/entity/catalog`); mounted by `main` |
| `backend.entity.mcp.http` | Entity MCP Streamable HTTP process entry at `POST /mcp/entity` (`python -m backend.entity.mcp.http`). May import `worker.parameters` to assemble System Parameters. Must not import `metadata` |

### 3.5 `channel` Published Modules

`channel` is the **Data Channel** product domain (`docs/business-data-channel.md`). It owns channel definitions, drafts, **Channel Version**s, the activation switch, validation, the node type catalog, the execution engine, the expression evaluator and code sandbox, **Dataset Reference**s as claim checks (the registry and the lifecycle), the entity writer, **Checkpoint**s, run records, **Global Variable**s, **Channel Variable**s, **Run Variable**s, schedule sync, and the `channel_run` Job kind. The two durable variable kinds share one store. A **Run Variable** lives on that execution. It does not own the Job table, the Scheduled Task table, Entity Tables, dataset tables (`backend.entity.datasets`), the entity Change Log, or the catalog.

| Module | Published for |
|--------|----------------|
| `backend.channel.errors` | Domain errors (subclass `AppError`, not `admin` concrete types) |
| `backend.channel.tasks` | Job kind handler dispatch (`channel_run`) and the run-record retention purge (`purge_run_records`), which also deletes due datasets, cascades datasets with a deleted run record, and drops a dataset table that has no registry row; discovered by `worker`. Not registered on `metadata.tasks` or `entity.tasks` |
| `backend.channel.parameters` | Data Channel-owned System Parameter specs and typed accessors (`channel_run_record_retention_days`, `channel_dataset_retention_days`, `channel_dataset_success_retention_hours`, `channel_http_response_max_bytes`, `inbound_request_max_bytes`, `channel_dataset_max_total_gb`), and the in-code identity of the run-record retention Scheduled Task. Collected by `worker.parameters` assembly |
| `backend.channel.schedule_projection` | `channel_run` schedule `work_kind` / `target` projection adapter, bound by composition into the platform schedule list |
| `backend.channel.schedules` | Publish sync, activation, withdraw, and the due-tick task that mints `channel_run` Jobs |
| `backend.channel.write_targets` | Write-node consumers of a Business Entity, bound by composition into the Entity publish confirmation |
| `backend.channel.entity_refs` | `project_graph` extracts explicit entity ids and entity-database SQL relation names without reading Entity. `resolve` binds those names to entities that exist now. `ChannelEntityLinks` is the adapter composition binds to `entity.channel_links`. `channel:read` is decided here before a Channel is named. Explicit `write.entity` edges alone carry schedule cadence |
| `backend.channel.subject_displays` | Short Channel rows (`id`, `name`, `active`) for ids that still exist. Missing ids are omitted. Bound by composition into the Tag subject page. Does not import `entity` or `tags` |
| `backend.channel.monitoring` | Channel Monitoring (`assess_fleet`, `assess_channel`, `evaluate_runs_unhealthy`, `collect_channel_monitoring_signals`). Home signals register `collect_channel_monitoring_signals`. Rules: `docs/business-channel-monitoring.md` |
| `backend.channel.routers.*` | Domain use-case HTTP; mounted by `main` |

No module is created empty. `channel.errors`, `channel.routers`, `channel.tasks`, `channel.parameters`, `channel.write_targets`, `channel.entity_refs`, `channel.subject_displays`, `channel.monitoring`, `channel.schedules`, and `channel.schedule_projection` are published.

**Consumed published surfaces.** `channel` consumes, through published modules only:

- `jobs`: Job create, status transitions, cancel request, run log.
- `worker`: schedule store port and seam (`worker.api`, `worker.schedules`, `worker.errors`, `worker.schemas`, `worker.due`) for publish sync, activation, withdraw, and due consumption.
- `admin`: deps and permissions, audit, and the System Parameter resolver.
- `metadata`: Locator parsing and resolution, Catalog Object and column reads, Controlled Query guards and execution, Source statement execution, and Normalized Type.
- `entity`: head resolution and head shape by Entity id (`entity.heads`), the head-table row read and batch write port (`entity.rows`), the forward change-log read (`entity.changes`), historical change reads (`entity.history.service`), dataset tables (`entity.datasets`), the Entity channel-link shapes (`entity.channel_links`) returned by `ChannelEntityLinks`, and head-switch events. Row writes go through Entity Access Control as the System Identity. Dataset table calls do not import `channel`. The console reads an entity Change Log through the entity HTTP list (`docs/api-contracts-entity.md` §4.9). `read.changes` and `volume.changes_dataset` both read through `entity.history.service` as the System Identity. `entity.changes` keeps the recording switch, purge mark, and commit-sequence bound those reads open against. `entity.history.service` is the authorized historical read.

`metadata` and `entity` publish those capabilities as named leaf modules in their own §3 tables when the consuming code lands. Neither imports `channel`; where they need channel facts (the Entity publish confirmation listing incompatible write nodes, the platform schedule list projecting `channel_run` rows) they define a port that composition binds to a `channel` adapter.

### 3.6 `domains` Published Modules

`domains` is the **Business Domain** product domain (`docs/business-domains.md`). It owns the `domains` table, hierarchy, and Business Domain HTTP. It publishes `domains.api` for `require_domain_exists`, `expand_domain_ids`, `read_domain_refs_batch`, `DomainRef`, `DomainBreadcrumb`, and `DomainNotFound`, and `domains.routers` for composition mount. Cross-package reads (usage counts, tree counts, panorama/relations) are ports declared in `domains.service` and bound by `domain_composition.py` from `main.py`. Alembic imports `backend.domains.models`. `entity` and `channel` may import `domains.api` only. `domains` imports `core` and published `admin` only. It does not import `entity`, `channel`, or `tags`.

### 3.7 `tags` Published Modules

`tags` is the **Tag** product domain (`docs/business-tags.md`). It owns the platform Tag vocabulary, Tag assignments, and the Tag collection HTTP, including `GET /tags/{id}/subjects`. It publishes `tags.api` for resolve-or-create, replace, add, remove, clear, listing subject ids by Tag id, and counting subjects by kind. `tags.subjects` is the subject-page port. Composition (`main`) mounts `backend.tags.routers` and binds that port to `entity.subject_displays` and `channel.subject_displays`. Alembic imports `backend.tags.models`. `entity` and `channel` may import `tags.api` only. `admin` must not import `tags`. `tags` imports `core` and published `admin` only. It does not import `entity` or `channel`.

### 3.8 `worker` Published Modules

| Module | Published for |
|--------|----------------|
| `backend.worker.parameters` | `assemble_system_parameters` (composition collects every package's published spec list and occupies seeds), Beat in-code constants, and the reaper interval derived from lost-detection |
| `backend.worker.api` | Schedule seam policy (`schedule_out` mechanism fields only — no Source / structure shape — cadence / NotFound / locked and undeletable, `ensure_system_schedules`, schedule timezone read `current_schedule_timezone`); not a store re-export |
| `backend.worker.due` | Due-tick consumption helpers (commitment → mint decision); used by domain Beat tasks |
| `backend.worker.duties` | System-duty lease runner (`execute_system_duty`) for store-only platform schedules |
| `backend.worker.schedules` | Store port (`ScheduledTaskRecord`, get/list/upsert; `upsert` / `list` accept an optional SQLAlchemy session so a caller can join an existing transaction) used by the API seam and domain facades |
| `backend.worker.errors` | Mechanism Scheduled Task errors |
| `backend.worker.schemas.*` | Scheduled Task response shapes (shared with domain facades) |
| `backend.worker.routers.*` | Mechanism-resource HTTP (by Scheduled Task id / platform list); mounted by `main` |
| `backend.worker.app` | Celery app entry (`celery -A backend.worker.app`); composition may bind it for producers |
| `backend.worker.tasks` | Platform system tasks (discovered by the app) |

### 3.9 Cross-Package Errors

- `backend.core.errors.AppError` carries `code` + `http_status` (+ message). HTTP mapping serializes RFC 9457 Problem Details (`code` is Problem Code; `message` becomes `detail`).
- Foundation and federation errors subclass `AppError`.
- Product domains and platform primitives **must not** subclass concrete `admin.errors` types.
- HTTP mapping in composition recognizes `AppError`, validation errors, Starlette `HTTPException`, and unhandled exceptions. Contract: `docs/conventions-errors.md`.

## 4. Placement by Ownership

| Kind | Lives in |
|------|----------|
| ORM / store | Package that **owns** the data |
| Domain rules, authz policy, use-case facade | Package that owns that language |
| Request/response shapes and HTTP/MCP adapters for a use case | Package that **owns that use case** |
| Console identities, workspace structure and navigation projection | `admin/console/`; HTTP adapters and wire shapes stay in `admin/routers/console.py` and `admin/schemas/console.py` |
| Mechanism-resource HTTP (get/cancel Job by id) | `jobs` |
| Mechanism-resource HTTP (list/get/patch/delete Scheduled Task) | `worker` |
| Domain use-case HTTP (Source, Catalog, Source schedule facade, schedule run-now / related Jobs) | product domain (`metadata`) |
| Domain use-case HTTP (Data Channel definitions, drafts, versions, activation, manual runs, run lists, Webhooks, Email Accounts, HTTP Accounts) | product domain (`channel`) |
| Outbound adapter families | Owning product domain (e.g. `metadata/connectors`: engine adapters + `runtime` invocation shell that binds an already-interpreted `SourceEndpoint`) |
| Domain error types | That product domain (base in `core`) |
| Site Branding singleton, assets, validation, cache policy, and HTTP | `admin/branding` language unit |
| Config, engine, secrets crypto, Instant/Clock (`core.time`), shared IANA zone catalog (`core.time_zones`), Offset Page (`core.pagination`), process-local single-flight TTL memo (`core.memo`), upgrade orchestration, `AppError` / Problem Details, request-id helpers, process probes, runtime capacity (pool / limiter / admission / `/metrics`), HTTP & MCP boundary telemetry (`core.telemetry`, `ServiceTelemetryMiddleware`, `loop_heartbeat`) | `core` (upgrade may call platform-kernel published API); time contract in `docs/conventions-time.md`; errors in `docs/conventions-errors.md`; pagination in `docs/conventions-pagination.md`; capacity in `docs/env.md` |
| Source native type and Normalized Type folded to a PostgreSQL staging column (`core.staging_types`): canonical name, temporal kind and fractional precision, staging DDL, `format_type` fold-back, and temporal conflict facts | `core`. Pure calculation. It does not persist Type Mapping and it does not choose Attribute Type physical SQL |
| Celery app, Beat, **Scheduled Task**, system tasks, task registration | `worker` |
| Domain async work units (`@shared_task` or equivalent) | Owning product domain; **discovered and registered by `worker`** |
| Process probes (health/ready) | `core` (thin); not inside a product domain |

**Use-case ownership:** follow the business language of the operation. Structure collection, SQL join detection, Catalog, Source-scoped schedule facades and schedule run-now → `metadata`. Data Channel definitions, publish, schedule sync for `channel_run`, manual runs, and run lists → `channel`. User/Role/Session/PAT/Console foundation → `admin`. Job-id mechanism read/write → `jobs`. Scheduled Task mechanism HTTP → `worker` (not Console pages). Console nav may aggregate routes from multiple packages; that does **not** put all HTTP into `jobs`.

### 4.1 Console Registration

`backend.admin.console` is internal to the Management Foundation. Its package exports are `CONSOLE_MODULE_CATALOG` and `build_navigation`. They are not a cross-domain registration API. The Console router resolves the caller's permissions and passes the navigation projection and complete catalog through the response schemas. Product domains neither register themselves at startup nor import the Console registry.

| File under `backend/admin/console/` | Responsibility |
| --- | --- |
| `catalog.py` | `CONSOLE_MODULE_CATALOG` contains immutable `ModuleIdentity` records: id, label key, optional icon, `ModuleRoutes` (including `RouteAlias` entries) and `ModuleActions`. No workspace or ordering metadata. |
| `structure.py` | `CONSOLE_STRUCTURE` declares ordered `Section` and `Workspace` records referencing module ids, plus `utilities` and `identity_only`. `validate_structure` runs on import. |
| `projection.py` | `build_navigation` applies `requirement_satisfied` to `actions.list`, preserves placement order, drops empty workspaces and sections, and takes each workspace route from its first visible module. |
| `codegen.py` | Serializes the complete catalog through `ModuleIdentitiesResponse.from_catalog` to generate TypeScript ids and the catalog. It does not generate a permission-filtered menu or run on the HTTP request path. |

Module, section and workspace ids must match `[a-z][a-z0-9]*(?:-[a-z0-9]+)*` and be unique within each kind. Workspace ids are unique across all sections. A section must have workspaces; a workspace must have a nonblank icon and at least one module. Each catalog id must appear exactly once across all workspace memberships, utilities and identity-only placements. Unknown, duplicate or unplaced ids fail validation. Workspace members and utilities require a nonempty list route; identity-only modules require `routes.list` to be `None`.

### 4.2 HTTP and MCP Boundaries

The API process mounts `entity/routers/data.py` at `/data/v1` (public `/api/data/v1`) and binds `ResourceSurface.DATA_API` before authentication. Its OAuth resource is `/api/data`, without the version. Entity definitions under `/entities`, both MCP catalogs and Console HTTP use the general `/api` resource.

The MCP hosts are separate processes, not API routers. Each uses its own `ResourceSurface` and the shared gate. Protected resource metadata uses `/.well-known/oauth-protected-resource/mcp/metadata` and `/.well-known/oauth-protected-resource/mcp/entity`. There is no host or discovery resource at `/mcp`.

## 5. Structure Inside a Package

A package's modules are of two kinds:

- A **language unit** carries one sub-language of the package: its use-case
  orchestration and its persistence.
- A **cross-cutting module** serves the package as a whole (models, error types,
  identifiers, task entry, adapter host).

Rules:

- A language unit lives in a subpackage named after that language; inside it,
  modules are named by role (`service.py`, `store.py`, replaceable adapter families).
- `admin/branding/` is the Site Branding language unit. Persistence adapters stay
  inside the unit. Composition mounts `backend.admin.branding.router` the same
  way it mounts other language-unit adapters such as federation. Packaged seed
  files are read at presentation time when no operator overlay row exists;
  composition does not occupy seed bytes into storage.
- Cross-cutting modules stay at the package root.
- All language units in a package take the same shape, whatever their size.
  Elevate by language boundary, not by file count.
- Consequently, a package root carries no module belonging to a single sub-language.
- Do not add empty technical-layer directories (`domain/`, `application/`,
  `infrastructure/`) inside a tier.
- Within a language unit, persistence (`*store*` / adapters) exposes persistence
  only. Orchestration and use-case modules may import the store; the store must
  not import orchestration (no re-export, no orchestration entry points on the
  store). Callers import orchestration from the orchestration module directly.

## 6. Naming

- `*store*`: persistence only; no HTTP; no permission decisions; no orchestration
  (see §5).
- Published modules: cross-package entry (see §3); do not mythologize a single filename.
- `service.py` / use-case-named modules: in-package orchestration.
- `models.py`, `errors.py`, `tasks.py`, `router(s)`, `schemas/`: as named.
- Top-level directory names express **tier and language**, not “bucket of all routers”.

## 7. Import Placement

Default: **all imports live at module top level** (after module docstring / `from __future__`, before other code), matching PEP 8.

**Forbidden in production code** (`backend/` excluding `tests/` and `alembic/`): `import` / `from … import` inside a function or method body.

**Allowed exceptions:**

1. **`if TYPE_CHECKING:`** blocks (typing-only imports).
2. **Optional process entry** dependencies that must not load when the module is imported for non-serve paths — currently only `uvicorn` inside `backend.core.entry.main`. Register each case in `backend/tests/test_no_inline_imports.py` (`INLINE_IMPORT_ALLOWLIST`).
3. **`backend/tests/**`** — not enforced (tests may import inside fixtures/helpers).

Enforcement: `backend/tests/test_no_inline_imports.py`.

## 8. Allowed Dependencies

Forward rules:

1. `core` depends on no platform kernel / primitive / product-domain business package (upgrade may import **published** `admin`, `worker.api`, `worker.parameters`, and `metadata.type_mappings.seeds` only for orchestration). Entity access seed is an Alembic data migration, not a Foundation Upgrade call.
2. **Product domain ↔ product domain:** no direct imports. Collaborate via shared-kernel protocols or composition binding—extend this contract with an explicit edge when needed. `entity` does not import `metadata`. `metadata` must not import `entity`. The one explicit edge is `channel` → published `metadata` and published `entity` (§3 `channel`); `metadata` and `entity` must not import `channel`. A second explicit edge is `entity` and `channel` → published `tags.api` and `domains.api` only. `domains` does not import `entity`, `channel`, or `tags`. `tags` does not import `entity`, `channel`, or `domains`. `admin` does not import `tags` or `domains`.
3. **Product domain → platform kernel / primitive:** published API only (Conformist).
4. Platform primitive → platform kernel: default none; if needed, add an explicit whitelist edge via published API.
5. Drivers (router/MCP) → own-package domain logic → published APIs / `core`. Domain and HTTP **must not** import `worker.app`. Delivery goes through `jobs` published API (or an agreed async published surface). Tasks use `@shared_task` (or equivalent); `worker` assembles.
6. No frontend ↔ backend source imports.

Concrete edges:

| From | May import |
|------|------------|
| `main` (composition) | `core`, published `admin` / `jobs` / `metadata` / `entity` / `channel` / `worker` (including their `routers.*` for mount), `domains.routers` for mount, `tags.routers` for mount, `tags.subjects` to bind the subject-page port, Site Bootstrap helpers |
| `domain_composition` (composition) | `core`, published `admin`, `domains.service`, and `entity` / `channel` internals needed to bind Business Domain cross-package ports |
| `core` | stdlib, third parties, Alembic; `admin.roles` published symbols from `upgrade` only; `worker.api` / `worker.parameters` from `upgrade` only; `metadata.type_mappings.seeds` from `upgrade` only |
| `admin` | `core`; own stores/schemas/routers / `system_parameters` / `parameters` / `model_services` / `subjects`. Must not import `entity`, `domains`, or `tags` |
| `jobs` | `core`; own store/schemas/routers / `parameters`; published `admin` (audit, System Parameter resolver); process entry `job_child` may import `worker.parameters` and `worker.channel_links` (binds the Entity channel-link port before the claimed handler) |
| `metadata` | `core`; published `admin`; published `jobs`; published `worker.api` / `worker.errors` / `worker.schemas` / `worker.schedules`; process entries `mcp_http` / `mcp_server` may import `worker.parameters`; own modules. Must not import `entity`, `channel`, or `domains` |
| `entity` | `core`; published `admin` (including `admin.subjects`); published `jobs`; published `domains.api`; published `tags.api`; own modules. Process entry `entity.mcp.http` may import `worker.parameters`. Must not import `channel` or `metadata` |
| `channel` | `core`; published `admin`; published `jobs`; published `worker.api` / `worker.errors` / `worker.schemas` / `worker.schedules` / `worker.due`; published `metadata` and `entity` modules listed for Data Channel use; published `domains.api`; published `tags.api`; own modules |
| `domains` | `core`; published `admin`. Must not import `entity`, `channel`, or `tags` |
| `tags` | `core`; published `admin`. Must not import `entity`, `channel`, or `domains` |
| `worker` | `core`; published `admin` / `jobs` / `metadata` / `entity` / `channel` for assembly and system tasks |
| `alembic` | `core` Base + every package `models` module |
| `tests` | any backend module (enforcement tests assert production edges) |

## 9. Enforcement

- The dependency rules here and in `docs/modules.md` §4 must agree with the code.
- Automated checks: packages must not import another package's unpublished modules; `core` must not import business packages except the upgrade→published `admin` / `worker.api` / `worker.parameters` / `metadata.type_mappings.seeds` edges; business code must not import `worker.app`; production modules must not use function-body imports except the Import placement allowlist.
- Import checks live in `backend/tests/test_layout_imports.py` and `backend/tests/test_no_inline_imports.py`.
- Console checks live in `backend/tests/test_console_structure.py`, `backend/tests/test_console_navigation.py`, `backend/tests/test_console_module_identities.py` and `backend/tests/test_console_module_catalog_codegen.py`.

## 10. Repository Root Under `backend/`

Only: composition (`main.py`), tiered packages, `alembic/`, `tests/`, dependency and env files. No scattered business `service.py` / stores at the `backend/` root.

## 11. Non-Goals

- Using Console workspace membership to define backend package boundaries or authorize imports.
- Duplicating domain HTTP contracts or frontend page layout rules in the package tree.
