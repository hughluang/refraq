# refraq Business Rules: Metadata Foundation

## 1. Scope

This document defines the **metadata foundation** phase for refraq: Sources (with embedded reachability for database kinds), metadata ingestion, catalog browsing, semantics and join enrichment, controlled read-only query, the Data access workspace in the Management Console, MCP exposure, and the companion system base required to operate that surface safely.

**Job** and **Scheduled Task** are platform mechanisms, not Metadata business objects. Their rules live in `docs/business-jobs.md` and `docs/business-scheduled-tasks.md`. This document keeps only the Source/structure facades that use those mechanisms.

Related boundaries:

- **Management Foundation** (login, Session, Users, Roles) remains the enabling layer; rules live in `docs/business-login-auth.md`.
- **User PAT** rules live in `docs/business-user-tokens.md`.
- Platform **Job**: `docs/business-jobs.md`. Platform **Scheduled Task**: `docs/business-scheduled-tasks.md`.
- Console shell and module registration contract: `docs/business-management-console.md`.
- Terminology: `docs/glossary.md`.
- This phase does **not** define Business Entity, Serving delivery, or Access Contract marketplace workflows.

These rules are the working source of truth for this document.

## 2. Problem And Decision

### 2.1 Gap

Foundation P0 delivered people, permissions, and Console mount contract. Product identity still requires an authoritative in-product path from registered data origins to governed data outputs. Without Source registration, collection, and MCP inside refraq, later Business Entity work has no substrate.

### 2.2 Confirmed Direction

1. **Productize into refraq** — Source registration, ingestion, catalog, MCP, and companion base live in this repository; external `dbmeta` is design reference only.
2. **Empty rebuild** — do not migrate or dual-read legacy `dbmeta` data; operators re-register Sources and re-collect.
3. **Phase north star** — metadata capability face comparable to structure + semantics + join + controlled query, plus companion base (secrets, Celery worker/beat, User PAT, management audit, permissions, Data access). **Job** and **Scheduled Task** remain platform mechanisms. Their Console modules belong to Monitoring & jobs.
4. **Deliver in slices A→B→C→D** with companion base started alongside A — not a single big-bang milestone.
5. **Defer** Entity, Serving, Access marketplace, Client management, and Console P1 cosmetics (scope/search/theme/notifications).
6. **Source is the catalog owner** — not limited to enterprise systems; `kind` leaves room for later non-live origins (for example CSV).

## 3. Principles

1. **Source is the business/catalog identity and, for database kinds, owns live reachability and credentials** — `engine` and a per-engine validated **access** JSON document that carries both connectivity and catalog scope (engine-dialect keys; secrets inside that document), stored as one application-encrypted blob on the Source row. Capture credentials are separate (§4.1.1).
2. **Catalog Object identity is Source-scoped only**.
3. **Long work never blocks the API process** — enqueue **Jobs**; workers execute.
4. **Credentials are secrets** — the whole access document is encrypted at rest in Postgres; read APIs strip `x-secret` fields; write/edit APIs may return the ordinary access tree, never the separate capture credential; never written to a **System Parameter** or logs.
5. **Backend Permission catalog is authoritative** for Console, REST, and MCP.
6. **HTTP MCP authenticates a User** with a User PAT or a Delegated Access Token for the requested MCP endpoint, never a Session cookie or anonymous service key. The HTTP catalogs (`GET /mcp/metadata/catalog` and `GET /mcp/entity/catalog`) accept a Session, User PAT, or delegated token for `api` on the API process.
7. **Write honesty** for semantics and joins — evidence-backed join edges; incomplete understanding stays incomplete (open questions allowed); do not invent business meaning.
8. **Controlled query is read-only** with platform guards, not a general SQL console.
9. **Kind extensibility** — slice A implements Source `kind=database` only; other Source kinds are planned extension points, not delivered in this phase.
10. **Job is an independent durable execution** — discriminated by Job `kind`, carrying a generic `input` payload; not owned by Source. Structure Jobs are minted only by a **Scheduled Task**.

## 4. Object Model

### 4.1 Source

Fields (business meaning):

| Field | Notes |
| --- | --- |
| id | Stable technical identifier |
| key | Stable unique key (e.g. `mes-prod`, `u9-uat`) |
| name | Display name |
| kind | Collection modality; slice A: `database`. Catalog may grow (e.g. `file`) without renaming Source |
| status | `active` / `disabled` |
| description | Optional |
| engine | Required when `kind=database`; registered Metadata protocol family: `postgresql` \| `mssql` \| `oracle` \| `mysql`; registration does not establish runtime or CDC qualification |
| access | Required when `kind=database`; Connector Spec-validated JSON including scope (PostgreSQL/MSSQL: `database` and `schema`; Oracle: `service_name` and `owner`; MySQL: one `database` for both dimensions), credentials and allowed options. PostgreSQL wires full TLS modes; mssql/oracle/mysql accept only `disable`. MySQL rejects certificate fields and nonempty `extra`. Unknown root keys are rejected; store the whole document encrypted |

APIs expose projected `access` (secrets stripped), plus `has_access` / `access_updated_at`. Full decrypted `access` is available only on the write-scoped edit endpoint. Non-database kinds may omit `engine` and `access`.

**Connector Spec:** backend-authored JSON Schema per engine, served via API; drives validation and Console SpecTree. `x-secret` marks fields for read/UI projection only — storage encryption is always whole-document. `x-scope` (`catalog` | `schema`) marks dialect keys that Source access uses to assemble runtime `SourceEndpoint`; it is not a UI projection marker.

Rules:

- Distinct environments or physical instances are **distinct Sources** (separate keys, catalogs, and reachability).
- For `kind=database`, **business/catalog scope** and **live reachability/credentials** both live in ordinary Source `access` — there is no separate Connection entity or credential reuse across Sources, and no fixed top-level `database_name` / `schema_filter` columns.
- Creating a database Source without `engine` and `access` is rejected (`SOURCE_ACCESS_REQUIRED`).
- Creating a database Source also inserts two ordinary **Scheduled Task**s: one structure (product default: daily `0 2 * * *`, enabled, default name `structure · {source_key}`) and one join-detection (product default: daily `0 4 * * *`, enabled, default name `join_detection · {source_key}`). Cron uses the **Schedule Timezone** System Parameter. Create and both seeds succeed or fail together. The inserts are authorized by `sources:write` and do not require `jobs:run`. Source HTTP responses do not include the seeds. The seeds are not **Jobs**.
- Subject to the capture scope guard (§4.1.1), endpoint or ordinary credential change updates the **same Source** (replace full `access`) — not a new Source row. Catalog Objects stay under that Source; the next structure Job uses the updated endpoint.
- Prefer the authoritative / primary endpoint; do not register read replicas as alternate Sources for the same physical server.
- Disabling a Source blocks new ingestion until re-enabled (existing catalog snapshots remain readable unless later retention rules say otherwise).
- A Source may be **hard-deleted** only while `status=disabled` (`DELETE /sources/{id}`); soft delete remains out of scope. Hard-delete calls schedule **withdraw** with the same opaque `owner_ref` the facade wrote at create (e.g. `metadata:source:{id}`). That is not a Source FK cascade and not a scan of schedule kwargs for `source_id`. The scheduler never interprets Source.
- Non-`database` kinds are out of scope for slice A implementation; models and APIs must not hard-code that every Source requires `engine` / `access`. Kind-specific scope fields for non-database kinds arrive with those kinds.
- Pre-0011 rows that used plaintext access plus a separate secret column are **not** auto-migrated; operators re-enter connectivity after cutover.

### 4.1.1 Source Capture Foundation

A database Source owns an optional **capture credential**, separate from ordinary `access`, and an optional daily `snapshot_window`. Capture configuration is not an explicit Mirror enablement request or evidence of engine readiness. The exact write/read shapes and validation errors are in `docs/api-contracts-sources.md` §2.

- The credential is exactly a username/password pair, application-encrypted separately from `access`. Omission retains it, an object replaces it, and explicit null clears it. The password is write-only. Source views and full-access edit omit both members. SQL Server Capture Precheck can name the selected capture username in reference grants and the Console readiness specification. Ordinary connection usernames must never be substituted for capture logins. Errors, logs, audit, and connector-configuration projections must not contain plaintext. Ordinary `access` editing does not fetch or replace capture credentials.
- Full authorized Source views expose `capture_credential_set`, `capture_credential_updated_at`, and configuration `capture_state` (`disabled` without a credential, `configured` with one), plus `snapshot_window` and the live `schedule_timezone`. Identity-only views omit all of them. `configured` does not assert running, available, or ready; Source status independently gates use. Source write authorization (§6.1) governs capture replacement and clear; access management alone grants neither write nor presence visibility.
- Source detail also exposes optional `capture_transport` settings for the deployment guide. Source writers can save those four non-secret fields independently of capture credentials. Testing the settings also requires `mirror:read`. Neither action changes the deployed runtime or implies readiness.
- Every replacement increments durable internal `capture_revision`, even when values match. Effective clear increments it too; initially the revision is zero and the update timestamp null. Credential change, revision, and last-change Instant commit together. Re-clearing an absent credential is a no-op. Rotation must not reset Source-id-derived capture identity or offsets.
- First capture credential configuration conservatively reserves a durable binding in the Source transaction before external allocation, even if no connector, slot or topic exists. A credential or retained binding locks engine and endpoint/scope changes: every `access` property except ordinary username and Connector Spec secret fields is guarded, including TLS and `extra`. Reject changes with `SOURCE_CAPTURE_SCOPE_LOCKED`. Clear (including a separate request), disable and confirmed stop never release this reservation; there is no automatic release or ordinary Source release endpoint. Safe explicit reconciliation/release needs a separately authorized protocol. Ordinary access credential rotation and unchanged resubmission remain allowed.
- Clear disables desired capture use, preserves continuity and existing mirror data, and must be reconciled before restart. Reconciliation must fence stale credential revisions. Source disable likewise stops capture use without silently deleting offsets or slots. Source delete and last Mirror disable are not destructive capture-resource cleanup: resources and continuity must be retained under a durable identity or deletion must be refused until an explicit safe release. Ordinary disabled Sources without capture resources retain the hard-delete rule above. No Source cascade may silently erase capture continuity, and no lifecycle operation silently drops a replication slot.
- The snapshot window is null (any time) or distinct strict `HH:mm` endpoints, start-inclusive and end-exclusive, including midnight crossing. Its timezone is the live site Schedule Timezone, not the User's Display Timezone, a process zone, or a stored per-Source zone. Membership is evaluated at the actual Instant; both repeated DST occurrences count normally and skipped clock times create no extra Instant. The window gates dispatch, not completion. Startup/recovery starts use the same gate; only an explicit audited run-now override bypasses it. Window configuration is not a promise of scheduler execution.
- A catalog scope does not establish a supported CDC database/container scope. Ordinary PostgreSQL/MSSQL/Oracle structure support is not a CDC version or topology matrix. Automatic onboarding requires an explicitly supported profile and evidence-backed readiness; absent inspection privileges mean unknown, not failed prerequisites or success. Configuration storage alone asserts neither readiness nor component health. Component availability is a separate concept: disabled means the optional CDC capability is not enabled; available requires required components/plugins and task/stream progress, not container liveness alone; configured but unreachable or faulty components are degraded, never silently reported as disabled.

Connector lifecycle reconciliation and snapshot signaling are separate responsibilities. A manager uses Connect REST for lifecycle, generated allowlisted settings, stable per-Source identities, durable revisions, and convergent retry; it must not assume a snapshot REST endpoint. Signals require an explicitly configured supported channel, durable request identity, and independent completion/failure observation; successful submission is not completion. Private authenticated TLS and protected internal state/signal access are required at the selected deployment boundary; database encryption alone is insufficient. No version matrix, deployment profile, readiness endpoint, or manager status API is implied by the configuration projection.

An operator with `sources:write` can run a **Capture Precheck** on a draft or stored Source (`docs/api-contracts-sources.md`). The check reads engine catalogs through the selected login and reports four stages: connection and catalog scope, capture account, server and change log, and table capture. The result is advisory and is not stored. It does not admit capture, qualify a version or topology, or replace the runtime profile. Facts a profile pins, including the exact server version and a minimum retention, are reported as observed values and are not judged. A fact the login cannot read is fail, and its action names the missing grant. A fact skipped because an earlier fact failed is blocked. The check never enables CDC, publications, supplemental logging, grants, or signal tables.

An operator with Catalog read access on the Source and global `mirror:write` sets **Mirror synchronization** for each supported table in Catalog. Enabled Mirrors define desired table scope. Source configuration and admission govern capture. Mirror application, history and recovery belong to Metadata. Their approved rules and interfaces are `docs/business-source-mirrors.md` and `docs/api-contracts-source-mirrors.md`; configuration alone is not runtime qualification. Retained bindings refuse Source deletion with `SOURCE_CAPTURE_RESOURCES_RETAINED` before catalog/schedule destruction. Source mutations and resource allocation share the Source row lock. Incremental signals do not guarantee recovery from expired positions; dispatch/rebaselining follow the explicit mirror contract.

### 4.2 Structure Job and schedule facades

Platform **Job** and **Scheduled Task** rules live in `docs/business-jobs.md` and `docs/business-scheduled-tasks.md`. Those mechanisms are **not** Metadata objects and are **not** owned by Source.

Metadata owns the **facades** that use them for structure collection and SQL join detection:

| Facade | Role |
| --- | --- |
| `POST/GET /sources/{id}/schedules` | Register / list Source-targeted schedules (`work_kind=structure` or `join_detection`) |
| Seed / ensure on Source create or mutating update | Insert each missing product-default schedule kind (`sources:write`). Presence is per kind; a schedule of one kind does not satisfy the other |
| Hard-delete Source | **Withdraw** schedules by opaque `owner_ref` (same literal written at create). Scheduler does not know Source |
| `POST /schedules/{id}/run`, Beat tick | Mint the **Job** kind that matches the schedule (`structure` or `join_detection`). Domain constraints run at Job execution |

Rules:

- Structure and join-detection **Jobs** are minted only by a **Scheduled Task** (run-now or Beat). Slice A database `input` is `{ "source_id": "…" }` only. There is no `POST /sources/{id}/jobs` and no MCP enqueue.
- Enqueue writes `summary` (`structure · {source_key}` or `join_detection · {source_key}`) and `trigger_kind=schedule` / `trigger_ref` = schedule id. Operator run-now also sets `created_by`. Minting does **not** enforce the **Kind execution lock** or Source usable status; those fail on the Job during execution (`JOB_ALREADY_ACTIVE` / `JOB_SOURCE_DISABLED`).
- Creating a Source-targeted schedule via the facade requires `jobs:run` and a database Source with an access blob (registration gate). The schedule row still carries only opaque `owner_ref` (literal such as `metadata:source:{id}`) — not a Source FK. Product HTTP cannot set `owner_ref`.
- Workers load reachability from the Source identified in Job `input`; `input` does not carry endpoint material.
- Successful structure Jobs write/refresh **Catalog Objects** on that Source and produce at most one **Structure Diff**. **Job result** envelope: `{ "schema": "structure.diff.v1", "class", "counts", "structure_diff_id" }`. Failed or cancelled Jobs write neither result nor Diff. An unexpected runner abort (including catalog persist) ends the Job `failed` with `JOB_EXECUTION_FAILED` so occupancy does not keep a false `RUNNING`. The structure runner honors a cooperative terminal stamp (`JOB_RUNNING_TIMEOUT`, `JOB_WORKER_LOST`) before applying a catalog snapshot. A `cancelled` Job is stopped by killing its child process, so the snapshot is not applied.
- Successful join-detection Jobs parse stored SQL definitions and insert missing join edges for that Source (first attester `sql_lineage` on **Join Change** when this Job inserts the row). **Job result** envelope: `{ "schema": "join_detection.v1", "objects_eligible", "objects_parsed", "objects_parse_failed", "joins_upserted", "joins_deleted_stale", "joins_skipped_unresolved", "joins_skipped_unresolved_alias", "joins_skipped_unresolved_external", "joins_skipped_unresolved_object", "joins_skipped_unresolved_column", "joins_skipped_protected", "joins_skipped_rejected" }`. `joins_upserted` is the number of join rows this Job actually inserted (equal to **Join Change** create events it appended), not the count of pairs planned after the join-graph baseline. `joins_deleted_stale` is always `0`. `joins_skipped_unresolved` equals the sum of the four attribution counters. Failed or cancelled Jobs write neither result nor join-graph mutation (success-only commit). Joins are read from queries inside each stored definition. A query starts at SELECT, WITH, UPDATE, DELETE, or MERGE; DDL wrappers and other procedural text are not parsed as statements. Single-quoted string contents are read with the same rules, so dynamic SQL is included; double-quoted identifiers are not. A query that fails to tokenize, fails to parse, is accepted only as an opaque command, or stops on a token that can only continue that query counts as a tokenize or parse failure. Those per-object counts and unresolved endpoints are counters, not Job failure. Joins from queries that did parse are still committed. Stored definitions are left unchanged. The Job run log records one WARN per such object with tokenize/parse type counts (no SQL text) and an info line of eligible / parsed / parse_failed / upserted / unresolved attribution counts when the Job succeeds. Catalog persist failure, an unusable Source, an unusable access secret (`JOB_SECRET_MISSING`), and errors other than tokenize/parse still fail the Job with no graph mutation. The runner honors the same cooperative `failed` stamp before applying a join-detection plan. A `cancelled` Job is stopped by killing its child process, so the plan is not applied.
- Related Jobs hang on the **schedule** (`GET /schedules/{id}/jobs`), not on Source. The Source list opens the Structure Diff tab on the Source record at `/console/sources/:id?tab=diffs`. Reading the data requires `metadata:read` on that Source. Monitoring & jobs contains the global Job list and the Source-specific schedule page (`/console/sources/:id/schedules`), which creates and manages schedules rather than listing Source Jobs.
- Facade create/list: closed `work_kind` catalog is `structure` \| `join_detection`; several schedules of each kind may target one Source. Default names `structure · {source_key}` and `join_detection · {source_key}` (not unique); keys `structure:{source_id}:{schedule_id}` and `join_detection:{source_id}:{schedule_id}` (facade convention). Patch / delete / run-now are by schedule id on `/schedules/{id}` (mechanism HTTP). Run-now mints the Job kind stored on that schedule.
- Creating a database Source seeds one schedule of each kind (product default cadences). Operators may add more, disable, or delete including the last one of a kind; zero schedules of a kind is allowed until the next mutating Source update, which inserts the product-default schedule for each missing kind (disabled schedules of that kind count as present). That ensure writes `schedule.create` for the PATCH User; `PATCH /sources/{id}` includes inserted rows as `schedules` only when it actually inserted. Create and GET still omit them. It is not a process-start scan and not **Foundation Upgrade**.
- Create writes `last_run_at=now` and stores `next_run_at` as the next legal commitment (or null if created disabled). Run-now does not move those fields.
- Breaking **Structure Diff** does not pause the schedule or block the next structure or join-detection Job (§9).
- **Kind execution lock** (at most one executing `structure` Job and at most one executing `join_detection` Job per Source, on separate locks) is Metadata runner control, enforced after claim for the whole run, not a Scheduled Task mutex and not a schedule mint / HTTP conflict.

### 4.3 Catalog Object And Columns

Collected structure includes object identity **under Source**, object type (`table` \| `view` \| `materialized_view` \| `procedure` \| `function`), name, columns (name, full type string with precision/length when available, **Normalized Type**, nullable, default value, native comment), primary key column list, foreign keys, unique constraints, indexes, object-level native comment, and DDL when available.
`procedure` and `function` are collected as DDL-only Catalog Objects (empty columns, no parameters, no PK/FK/indexes). Missing, encrypted, or privileged definitions store `ddl=null`. Oracle packages are out of scope. PostgreSQL overloaded routines disambiguate `name` with the identity argument list.
Object `name` is the identity string (PostgreSQL may include the identity argument list) and is stored in full; `locator_key` is derived from that string and is stored in full.
Optional provenance may record collection timestamp; provenance is not part of identity.
Semantics and join edges attach to these objects/columns (see §10).

### 4.3.1 Locator keys

Every Source, Catalog Object, and column carries a stable readable **locator key** (stored, unique), derived from natural keys:

| Kind | Format |
| --- | --- |
| Source | `src/{engine}/{source_key}` (non-database: `src/{kind}/{source_key}`) |
| Object | `obj/{engine}/{source_key}/{schema}/{object_type}/{name}` |
| Column | `col/{engine}/{source_key}/{schema}/{object_type}/{name}/column/{column_name}` |

Rules:

- Segment-internal `/` is percent-encoded.
- The `column` field_kind segment is reserved; only `column` is used in this phase.
- Locators are recomputed when Source `key`/`engine` or object/column natural keys change.
- **MCP** is locator-first (tool args resolve by locator). **HTTP** path params remain surrogate ids; responses always include `locator_key`.

### 4.3.2 Type Mapping

Global assignment of **Normalized Type** for one `engine` + canonical native type. Not owned by a Source.

| Field | Notes |
| --- | --- |
| id | Stable technical identifier |
| engine | Wire/protocol family (`postgresql` \| `mssql` \| `oracle` in Slice A) |
| native_type | Canonical parameter-free type name (lowercase, whitespace folded, every `(…)` group removed). `varchar(50)` and `varchar(100)` share one row; `varchar` and `character varying` do not. `TIMESTAMP(6) WITH TIME ZONE` → `timestamp with time zone` |
| normalized_type | Closed 13-value **Normalized Type** (`decimal` included; `number` stays approximate) |
| origin | **Type Mapping Origin**: `product` (seed), `job` (structure Job recorded `unknown`), `user` (Console PATCH) |

Rules:

- Unique on `(engine, native_type)`. Product seeds occupy that key on Upgrade (no second row). If a `job`/`user` row already exists for a seeded key, Upgrade takes it over (`origin=product` and the seed target).
- Product seed rows are immutable. Console has no CREATE / DELETE. Operators may PATCH a non-seed row to any closed value except `unknown`; PATCH sets `origin=user`.
- A structure **Job** canonicalizes collected `data_type`, looks up the row, and if missing inserts `unknown` with `origin=job`. It never replaces an existing row. Empty/blank `data_type` assigns column `unknown` and does **not** insert a mapping (no identity key).
- Column **Normalized Type** is the snapshot from that Job, not a live lookup. Patching a mapping does not rewrite existing columns until the next successful structure Job.
- Console PATCH writes a **Management Audit Event** (`resource_type=type_mapping`, `action=type_mapping.patch`). Job-recorded `unknown` does not.
- MCP catalog tools omit `normalized_type` and do not expose Type Mapping; agents use native `data_type`.

### 4.4 Future foresight — non-database Source kinds (not delivered in A–D)

Planned shape only; no Attachment APIs, ORM, or Console flows in this phase:

- A later Source `kind` (for example `file`) remains a **Source** with Catalog Objects under it — not a parallel identity.
- Live reachability fields stay optional (often zero). File bytes or external URI are expected to use a distinct **Attachment** (or equivalent) concept.
- Structure refresh is still a **Job** with `kind=structure`; domain targets (Source, Attachment id/URI, format hints) live in Job `input`, via a Source (or kind-specific) facade.
- Do not force file/static origins through database-style `engine` / `access`; do not promote Attachment fields onto universal Job columns.
- Full Attachment cardinality, versioning, blob storage, and reference-data governance remain out of scope until that phase is grilled and documented.

## 5. Delivery Slices

| Slice | Business delivery |
| --- | --- |
| **Companion base** (with A) | User PAT; Source access-blob encryption; Celery worker/beat; Permission catalog extensions; Data access workspace; management-plane audit. **Job** / **Scheduled Task** are platform mechanisms delivered alongside (see `docs/business-jobs.md`, `docs/business-scheduled-tasks.md`); their Console modules belong to Monitoring & jobs. |
| **A** | Source CRUD for `kind=database` (embedded reachability); PostgreSQL + MSSQL + Oracle structure collection; Console browse; MCP read-only structure tools |
| **B** | Object/column business name and description read/write via API and MCP |
| **C** | Join graph with evidence threshold for writes |
| **D** | Controlled read-only query (`run_sql`) with guards and audit |
| **Depth** | Locator addressing; deep structure (PK/FK/indexes/comments/defaults); full semantics model + provenance; catalog search; join path + batch upsert |

Slice B–D must not ship before A’s structure substrate exists for the same Source.
Non-database Source kinds (e.g. CSV) are **not** in slices A–D.
Depth builds on A–D; deliver locator → structure depth → semantics → search → join graph in that order.

## 6. Permission Catalog (Metadata)

Fixed catalog additions (exact strings are normative for Roles UI):

| Permission | Meaning |
| --- | --- |
| `sources:read` | List and view Sources the caller can open (projected `access`, Connector Spec). `GET /sources` also admits `sources:access_manage` for identity rows |
| `sources:write` | Create/update/disable Sources; hard-delete disabled Sources subject to capture continuity; replace/clear capture credentials and configure snapshot windows; replace full ordinary `access`; fetch full access for edit; run Source reachability tests; creating a database Source, or a mutating update of one with a missing product-default schedule kind, also inserts the matching product-default **Scheduled Task** |
| `sources:data_read` | Read all columns of all admitted mirror tables/history in a Source; Role capability intersected with viewer-or-higher membership; not granted by catalog visibility or mirror administration |
| `mirror:read` | Read global Source Mirror metadata, not rows |
| `mirror:write` | Manage mirror lifecycle/recovery, not rows |
| `sources:access_manage` | Manage **Source Membership**s and **Source Access Level**s. Not a level. Not implied by `sources:read`, `sources:write`, or `metadata:*`. Not seeded onto `operator`. A Role that effectively holds it cannot be an Identity Provider default Role |
| `metadata:read` | Browse Catalog Objects, columns, DDL, semantics, and joins on Sources the caller can read, and read global **Type Mapping** |
| `metadata:write` | Write semantics and join edges; PATCH non-seed **Type Mapping** |
| `query:run` | Execute controlled read-only SQL against a Source |
| `catalog:sample` | Run Catalog Sample (structured live peek) on a Catalog Object |
| `tokens:read` | List own User PAT metadata (never full token after creation) |
| `tokens:write` | Create/deactivate/restore/soft-delete (deactivated only) own User PATs |
| `audit:read` | Read management audit events |

Rules:

- Structure facades (`POST/GET /sources/{id}/schedules`, `POST /schedules/{id}/run`, `GET /schedules/{id}/jobs`) require `jobs:run`, defined in `docs/business-jobs.md` (not a Metadata-owned permission), and `jobs:run` on that Source (§6.1).
- Seeded `super_admin` receives the full current catalog **by identity**; Foundation Upgrade ensures the System Role row exists but does not grant access by rewriting a stored permission list. `super_admin` is `maintainer` on every Source by identity and has no stored **Source Membership**.
- Seeded `operator` does **not** receive `sources:write`, `sources:access_manage`, `metadata:write`, `jobs:run`, `query:run`, `catalog:sample`, `tokens:*`, or `audit:read` by default.
- Console Navigation uses each module’s `actions.list` requirement. Either `sources:read` or `sources:access_manage` makes Sources visible and permits the list and show pages (§7).

### 6.1 Source Access

**Role** is the site-wide capability bundle: a User has at most one Role, stored as `users.role_id`. A **Source Membership** at a **Source Access Level** is instance access to one Source.

A membership names one subject (`user`, `role`, or `group`), one target (one Source id, or every Source), and one level. One subject has at most one membership per target. The ladder is `viewer`, then `steward`, then `maintainer`.

| Level | Allows |
| --- | --- |
| `viewer` | `sources:read`, `metadata:read`, `catalog:sample`, `query:run`, `sources:data_read` |
| `steward` | `viewer` plus `metadata:write` |
| `maintainer` | `steward` plus `sources:write`, `jobs:run` |

The effective level is the highest match among the User, the User's Role, and each User Group the User belongs to, on that Source or on every Source. No match means no level. Effective permissions on that Source are the Role's effective permissions intersected with the level's keys. The level never adds a key the Role lacks. A membership whose subject no longer exists grants nothing. The next request sees a membership change, a group change, or a Role change. `sources:access_manage` does not grant a level and does not skip an instance check.

The Role check on a route stays first. A missing Role key is forbidden even when the id is unknown. The instance check runs after the row is known to exist. No level uses that resource's existing not-found code. A level that does not include the needed key is `403` `AUTH_FORBIDDEN`, except the Job and schedule reads in the next paragraph.

`POST /sources` and draft `POST /sources/test` require only the Role key `sources:write`. `GET /sources/access-schema/{engine}` requires only the Role key `sources:read`. A successful create writes a `user` membership for the creator at `maintainer` in the same transaction as the Source and its seed schedules, and writes `source_membership.create` for that User. Hard-delete of a Source deletes memberships whose target is that Source and leaves every-Source memberships.

`GET /sources` returns Sources on which the caller holds `sources:read`, and every Source for a holder of `sources:access_manage`. A row with no level is an identity projection: `id`, `key`, `name`, `kind`, `engine`, `status`. It omits `access` and the non-secret access projection. An empty visible set is an empty page.

Catalog reads and writes, **Structure Diff**, **Controlled Query**, **Catalog Sample**, Catalog Search, and the Source schedule facade use the same check on the Source those records resolve to. Catalog Search ranks only over Sources where the caller holds `metadata:read`, in both ranking paths. An empty visible set is an empty page before any scan. HTTP Catalog Search of a `source_id` the caller cannot read is an empty page. An explicit **Join Path** target the caller cannot read is the unknown-object code, and an open-ended path stays inside the start Source's graph.

The global Job and schedule lists in Monitoring & jobs include a Source-bound row when the caller holds `jobs:run` on that row's Source. A row with no Source stamp keeps the Role rule. The stamp is opaque, is not a Source foreign key, and is distinct from `owner_ref`. Get, logs, and cancel of a stamped Job are `404` `JOB_NOT_FOUND` when the stamp is outside the caller's `jobs:run` set, including when the caller has a level that does not include `jobs:run`. `GET` of a stamped schedule the caller cannot `jobs:run` is that schedule's not-found code, including when a level is held without that key. Update, delete, and run-now when the caller has a level and lacks `jobs:run` are `403` `AUTH_FORBIDDEN`.

**Type Mapping** stays global: `metadata:read` and `metadata:write` on the Role, with no Source check. The audit list is not filtered by Source. Source capture configuration does not add a Source Mirror list (§4.1.1). MCP `search_sources` returns Sources where the caller holds `sources:read` and does not add identity rows for `sources:access_manage`. New data/mirror permissions are not automatically granted to existing custom Roles or `operator`.

The membership migration inserts one every-Source `maintainer` membership for each Role, other than `super_admin`, whose stored permissions at that migration include `sources:read` or `metadata:read`. A Role created afterwards receives no membership from that migration or from Foundation Upgrade. Identity Provider auto-provisioning creates no membership.

HTTP shapes and codes: `docs/api-contracts-sources.md`, `docs/api-contracts-metadata.md`, `docs/api-contracts-metadata-mcp.md`, `docs/api-contracts-jobs.md`, `docs/api-contracts-schedules.md`.

## 7. Console Modules in Data Access

The Data access workspace (`data-access`) in Data products (`data-products`) presents these modules in order. The first visible module supplies the workspace's landing route.

| Module id | List route | Purpose | List permission |
| --- | --- | --- | --- |
| `sources` | `/console/sources` | Source registration, reachability, members, and **Structure Diff** on the record | `sources:read` or `sources:access_manage` |
| `catalog` | `/console/catalog` | Browse Catalog Objects and columns; open object detail at `/console/catalog/:id` | `metadata:read` |
| `mirrors` | `/console/mirrors` | Inspect **Source Mirror** state and evidence (`docs/business-source-mirrors.md`) | `mirror:read` |
| `type-mappings` | `/console/type-mappings` | Global **Type Mapping** list; PATCH non-seed target only (no create/delete) with `metadata:write` | `metadata:read` |

The catalog object detail page is the Console semantics maintenance surface: it exposes the admitted object/column semantics model (§10), structure facts (PK/FK/indexes/comments), **Catalog Sample** when the actor has `catalog:sample` on that Source, and join graph / path exploration. List remains the Source-scoped browse entry; deep links use the `show` route so readers with `metadata:read` on that Source can open detail without needing `metadata:write`.

Source routes are create `/console/sources/new`, show `/console/sources/:id`, and edit `/console/sources/:id/edit`. Show and edit are a record form (`docs/ui-console-record-form.md`). Tabs on the record are `record` (default, no query) and `diffs`. The diffs list URL `/console/sources/:id/structure-diffs` redirects to show `?tab=diffs`. `/console/sources/:id/structure-diffs/:diffId` stays a show alias. The structure-diff HTTP API still requires `metadata:read` on that Source, so a show actor whose Role lacks `metadata:read` can open the diffs tab and still be refused by the API. Every level includes `metadata:read`; the refusal is the Role intersection. Delete stays on the list row and on the record header. The header delete control is enabled only when status is `disabled`. Schedules are not a tab.

The Source form groups the engine-specific endpoint, catalog scope, authentication and supported advanced settings. An editor can test the saved connection directly. Editing the connection explicitly loads its full access document. A change to Source details or capture configuration sends only the changed fields. Testing an edited connection checks the draft independently of saving. The separate capture credential and snapshot window follow the rules in section 4.1.1.

Both **Structure Diff** paths are `sources.show` aliases, not separate modules. Classification is read on **Structure Diff**, not on Job list/detail chrome.

The Source link to related schedules opens `/console/sources/:id/schedules`. This is `schedules.show` in Monitoring & jobs (`operations`), not `sources.show`. It requires `jobs:run` on that Source and adds toolbar create to the row actions available on the global **Scheduled Task** list. The same workspace contains the global **Job** list (`docs/business-jobs.md`, `docs/business-scheduled-tasks.md`).

The Source record has a Members tab. `sources:access_manage` can edit it. A `maintainer` on that Source sees it read-only. The level control is `viewer`, `steward`, or `maintainer` and is not a Role selector. The Source list page header has an every-Source membership action for `sources:access_manage`. The User record shows that User's effective Source access read-only (`users:read`). The same alternatives that admit the Source list also admit show and its structure-diff aliases. Create, edit, and delete stay `sources:write`. An identity row stays in display mode so an edit does not submit an empty access document. An empty Source list with no active search or engine filter states that a fresh site leaves Sources to `super_admin` until an administrator assigns a membership or someone registers a Source.

**Account Center** embeds User PAT management through the identity-only module `tokens` (`docs/business-user-tokens.md`, `docs/business-account.md`). The global MCP utility is independent of Data access and Account Center.

## 8. Access Blob Storage

- The whole Source `access` JSON document (including passwords and other `x-secret` fields) is stored encrypted in Postgres using an application master key from environment (`REFRAQ_SECRETS_MASTER_KEY`).
- Decryption occurs in worker/API paths that open a live endpoint, and on write-scoped edit fetch.
- List/get return projected access (secrets stripped) plus `has_access` / `access_updated_at`.
- Capture credentials use a distinct encrypted document and never the full-access read path (§4.1.1). Their replacement/clear and window-only changes count as mutating Source updates for default-schedule ensure.
- External Vault/KMS is out of scope for this phase.

## 9. Structure Job Runtime (database)

- Source facade validates and enqueues; worker processes execute connectors.
- Slice A connectors: **PostgreSQL**, **MSSQL**, **Oracle**.
- Structure collection persists, keyed by Source:
  - objects: type (`table` \| `view` \| `materialized_view` \| `procedure` \| `function`), schema, name, native comment, DDL when obtainable
  - columns: name, full type string (precision/length when the engine exposes it), **Normalized Type** (snapshot from **Type Mapping** for that engine + canonical native type), nullable, default value, native comment, ordinal
  - primary key column names; foreign keys (name, from/to columns); unique constraints; indexes
- A structure Job never writes Object Semantics or Column Semantics. Those fields belong to
  human/agent patch surfaces; refresh must not overwrite them.
- **Current catalog** is authoritative (not a per-Job version history). Natural key:
  `(source_id, schema_name, name, object_type)`. Surrogate ids are preserved across successful refreshes.
- **Success-only commit:** only a Job that reaches a complete successful collect may mutate catalog.
  Failed, cancelled, or aborted collects leave the prior successful catalog unchanged (no absent marks).
  A complete collect first proves that the declared catalog scope (`access.schema` / `access.owner`)
  exists on the live endpoint, then lists objects in that scope. A missing scope is an incomplete
  collect (`JOB_ENDPOINT_FAILED`), not an empty catalog. A proven scope with zero objects is a
  complete collect and commits (including in-scope absent marks).
- **In-scope absent:** after a complete collect, objects previously present within the Job's schema
  scope (`access.schema` / `access.owner`; resolved at runtime) that are missing from the collect are marked `is_present=false`
  (tombstone). Out-of-scope objects are not bulk-absent when the filter shrinks. Same tombstone rules
  apply to columns, foreign keys, and indexes under present objects.
- **Structure Diff (detect, do not act):** a successful structure refresh loads a
  baseline and ends that read before the merge, then commits **Current catalog** and a
  **Structure Diff** computed from that same baseline (same identity and `schema_scope`
  as merge; do not reverse-engineer the touched-object plan) in one write. The one write
  is that commit. The merge does not hold the catalog transaction. The Diff belongs to
  the Source and is associated with the Job. The Job runner
  then writes **Job result**
  `{ "schema": "structure.diff.v1", "class", "counts", "structure_diff_id" }`. Do not change Job
  status, pause a **Scheduled Task**, or block the next structure Job when `class=breaking`.
  Do not put outcome into enqueue **summary**.
  - `class` is derived: `breaking` if any breaking count > 0; else `non_breaking` if any
    non-breaking count > 0; else `unchanged`. First collect (all adds) is `non_breaking`.
  - Breaking: removed object, removed column, native `data_type` string change, PK set change,
    nullable tighten. `varchar(50)→varchar(100)` and `integer→bigint` are type changes.
    Rename is drop+add (no rename detection). FK/index/unique changes are recorded on the Diff
    but do not raise `class`.
  - Full locators live on the Diff; Job result holds counts only.
- **Normalized Type** values: `string` \| `integer` \| `number` \| `decimal` \| `boolean` \| `date` \|
  `timestamp` \| `time` \| `interval` \| `binary` \| `json` \| `array` \| `unknown`.
  `number` is approximate; `decimal` is exact. Precision stays in native `data_type` and is not
  part of the Type Mapping identity. Product seeds map exact natives to `decimal`: PostgreSQL
  `numeric`, `decimal`, and `money`; SQL Server `numeric`, `decimal`, `money`, and `smallmoney`;
  Oracle `number`. Approximate natives stay `number` (`real`, `double precision`, `float`,
  `binary_float`, `binary_double`, and the aliases already seeded beside them).
  Native `data_type` remains the engine string. Assignment is a **Type Mapping** lookup
  (§4.3.2): canonicalize, look up `(engine, native type)`, insert `unknown` (`origin=job`)
  if missing, never overwrite an existing row. Product seeds are Upgrade-occupied and
  immutable. Upgrade takes over an existing row on a seeded key. `type_changed` compares
  native `data_type` strings (exact inequality; not Normalized Type). A column already
  snapshotted as `number` stays `number` until the next successful structure Job. Columns with `unknown` stay visible (Console Badge; one Job `WARN`
  with count and up to 10 locators). Job result / Structure Diff do not grow unknown counters.
- **Semantics preservation:** structure upserts whitelist structural columns only; never overwrite
  semantics fields. Structure never updates or deletes join rows.
- **FK → join derivation:** each collected foreign key that has no join row for the directed
  column pair inserts one (`evidence` names the FK constraint). First attester on **Join Change**
  is `foreign_key`. Automatic Jobs never write `created_by_user_id`. If the pair already has a
  row, structure skips it (does not change evidence, expression, or rejection). When a collected
  FK disappears, structure updates Current catalog `foreign_keys` and Structure Diff
  (`fk_removed`) only — it does not mutate `catalog_joins`. **Join Rejection** does not block FK
  collection or Diff classification.
- **SQL join detection:** a join-detection Job parses stored `ddl` on present `view`,
  `materialized_view`, `procedure`, and `function` objects. It inserts an edge only when both
  endpoints resolve to present columns in the same Source and the pair has no join row. Evidence
  names the SQL-host Catalog Object. First attester on **Join Change** is `sql_lineage` only when
  this Job inserts the row. The Job does not update existing rows and does not delete joins
  (`joins_deleted_stale` is always `0`). An existing non-rejected row on the join-graph baseline is
  counted (`joins_skipped_protected`). An existing rejected row on that baseline is counted
  (`joins_skipped_rejected`) and not rewritten. `joins_upserted` is the number of rows this Job
  actually inserted. If another writer inserts the same directed pair after the baseline and before
  this Job's persist, this Job does not insert a row, does not append **Join Change**, and does not
  count that pair in `joins_upserted` or in the baseline skip counters. Name similarity and
  value-overlap probes are not detection. Parse failures and unresolved endpoints are counted, not
  Job failure. Unresolved endpoints are attributed as alias (derived-table/CTE qualifier not
  expanded, or an equi-join whose columns cannot be attributed to a base table), external
  (catalog/database segment outside this Source), object (missing from catalog), or column (object
  present, column missing). A same-column self-join is dropped and is not unresolved. A three-part
  name whose catalog equals this Source's database is same-catalog and may resolve; a differing
  catalog is not treated as a same-Source endpoint. If the Source access blob cannot be decrypted or
  assembled, the Job fails with `JOB_SECRET_MISSING` and does not treat catalog-qualified names
  as same-Source. If the endpoint has no database name, a catalog segment alone is not a miss. Views that face consumers with a complete result set often have no join edges; that
  is expected and is not a detection gap. Listing joins for an object returns edges that touch
  the object's own columns (a SQL host is not required to appear as an endpoint).
- **Kind execution lock:** after claim, the runner try-acquires a lock keyed
  `structure:{source_id}` or `join_detection:{source_id}` for the whole collect/parse/persist
  run. Same-kind contention → this Job `failed` with `JOB_ALREADY_ACTIVE` and a log naming
  kind and Source. Cross-kind may run together. Authority is the lock, not the Job table
  and not a **Scheduled Task** mutex. The schedule always mints; Beat does not swallow;
  run-now does not HTTP-409 for this reason. Re-run = new Job after the lock is free
  (§4.2).
- Collectors read **Source `engine` / decrypted `access`** (scope and credentials together). Introspection uses
  engine-native catalogs (`pg_catalog`, `sys.*`, `ALL_`/`DBA_`).
- Oracle schema scope is `access.owner` (required; same role as `schema` on PostgreSQL/MSSQL).
- Collection account guidance: prefer least privilege (PostgreSQL schema `USAGE` + catalog read;
  MSSQL `VIEW DEFINITION`; Oracle `SELECT_CATALOG_ROLE` or equivalent).
- Engine parity notes (explicit, not silent): when an engine cannot supply a field (e.g. some
  type-precision shapes), store null/best-effort string and document the gap in connector comments.

## 10. Semantics And Joins

### 10.1 Object semantics

| Field | Notes |
| --- | --- |
| `business_name` | Short display name |
| `business_description` | Natural-language role / grain summary |
| `object_category` | `transaction_fact` \| `master_data` \| `dimension` \| `reference` \| `event` |
| `grain_description` | Prefer “one row means …” |
| `business_primary_key` | List of column names; names must exist on the object (`SEMANTIC_COLUMN_UNKNOWN`) |
| `evidence_summary` | List of short evidence phrases |
| `open_questions` | List of unresolved questions (persisted; never audit-only) |
| `semantic_source` | Provenance of the last write: `mcp` \| `user_input` |
| `business_semantics_ready` | Stored boolean; true when name+description present and open_questions empty |
| `semantics_updated_at` | Last semantics write timestamp |

`object_category` decision rules (so two writers reach the same value):

- `transaction_fact` — one row is one business transaction, carries a business time axis, references master data
- `event` — one row is one state change or system/user event; append-only, not updated in place
- `master_data` — one row is a business entity referenced by transactions, with its own lifecycle
- `dimension` — descriptive table built for analysis, typically derived from master data
- `reference` — code/dictionary table: small, stable, carrying `code → label`

Tie-breaks: source-system business entity → `master_data`, analytical derivative → `dimension`;
rows carrying only `code → label` → `reference`.

`model_routing_hint` is outside this semantics model.
`time_semantics`, `status_semantics`, `relation_summary`, and `confidence` are not semantics fields;
time and status meaning live on the relevant columns via `business_description` (and optional
free-text `semantic_type` / `enum_catalog`), object
relationships in join edges, and write certainty in `evidence_summary` / `open_questions` /
`business_semantics_ready`. Business Domain is outside this model.

### 10.2 Column semantics

| Field | Notes |
| --- | --- |
| `business_name` / `business_description` | Same write rules as object |
| `column_semantics` | `{ semantic_type, value_pattern, unit }` only; `semantic_type` is free text in this phase |
| `enum_catalog` | List of `{ code, label, description }` when discrete enums are evidenced |
| `semantic_source` | Same provenance values as object |
| `field_kind` | Default `column`; held by structure collection; **not** writable via semantics APIs |

`semantic_type` remains nullable free text. A closed vocabulary and derived `semantic_gaps` are
outside this model. Unclassified columns leave the field null
and explain roles in `business_description`. Several columns may each describe a time axis; there
is no elected primary axis at object level.

### 10.3 Write rules

- **HTTP** semantics PATCH: omitted keys leave fields unchanged; a present JSON `null`,
  blank string (after trim), or empty list/object **clears** the field.
- **MCP** adapters strip `null`, blank strings, and empty collections before writing — agents
  cannot clear via MCP in this phase (fill gaps only).
- An applied object or column semantics write appends **Semantics Change** (field, old value,
  new value, actor, `semantic_source`). Last write still wins; the ledger does not skip or lock.
- Incomplete understanding stays incomplete — record `open_questions`, do not invent meaning.
- Column-name references in semantics payloads (`business_primary_key`) must resolve to columns on
  the object; unknown names are rejected with `SEMANTIC_COLUMN_UNKNOWN`.
- Adding a semantics field requires passing these admission criteria — carrier ownership,
  objective unique answer, falsifiability, structure paying for itself, and layer ownership.
  Object-level fields that elect one "primary" column out of several of the same kind, and free
  text read only by humans or agents, do not qualify.
- `semantic_source` records the **last write** provenance. Field-level protection against MCP
  overwrite is deferred; Console and MCP
  both write submitted non-empty fields (HTTP may also clear via present-null).
- MCP column writes are **batch** per object (see MCP contract); batch reports
  `skipped_columns` for `invalid_column_name` (missing/blank names) or no-op payloads.
- Structure Jobs never mutate semantics columns.
- `field_kind` may be set/refreshed by structure collection, but semantics write endpoints
  (HTTP PATCH and MCP `set_*_semantics`) must not accept or change it.

### 10.4 Joins

Join edge fields:

| Field | Notes |
| --- | --- |
| from/to column | Single-column endpoints (composite FKs become multiple edges) |
| `evidence` | Required non-empty text |
| `join_kind` | Default `INNER` |
| `join_expression` | Optional; when omitted, server generates equality on the column pair |
| created_by / created_at | `created_by_user_id` is set for human/MCP **create** only; automatic Jobs leave it null; amend does not write it |
| `rejected_at` / `rejected_by_user_id` | **Join Rejection**; empty means asserted |
| `is_rejected` | Computed from `rejected_at` |

**Join Origin** is not a live-row field. First attester lives on **Join Change** create (`foreign_key` \| `sql_lineage` \| `human` \| `mcp`). **Join Change** is persisted on create / human-or-MCP amend / reject / restore. Public join HTTP, **Join Path**, and MCP do not read it. There is no Join Change resource. Human/MCP writes still also write a **Management Audit Event**; automatic lineage writes do not.

Rules:

- A directed column pair has at most one join definition. Duplicate single create is `JOIN_ALREADY_DEFINED`; single create on a rejected pair is `JOIN_REJECTED`. Amend is `PATCH /joins/{id}` (evidence / kind / expression only) and does not write `created_by_user_id`. An automatic edge stays automatic after amend; keeping the directed pair out still requires **Join Rejection**. Restore is explicit.
- Evidence required; name-similarity alone is insufficient (`JOIN_EVIDENCE_REQUIRED`).
- Human and MCP writes may create cross-Source edges; automatic SQL join detection remains same-Source only. Self-loop is still invalid (`JOIN_INVALID`).
- Batch create may span Sources. Asserted known pairs are skipped (`already_known_count`), not overwritten. Rejected pairs are reported (`rejected_count`), not overwritten and not restored; `items` include those rows (`is_rejected`, with `id`). Batch is not create-or-fail for rejection.
- Object join lists include rejected rows by default (no filter in this slice). **Join Path** omits rejected rows. Path walks a join when endpoint columns are present and the pair is not rejected.
- **Join Rejection** refuses single HTTP/MCP create and amend on the pair. Batch / MCP `upsert_joins` report rejected pairs without restoring. Automatic Jobs skip an existing row (including rejected). It does not affect FK collection, object `foreign_keys`, or Structure Diff `fk_added` / `fk_removed`. A later collected FK does not restore.
- Console, HTTP, and MCP delete are limited to non-rejected rows with `created_by_user_id` set. Automatic edges (`created_by_user_id` null) refuse delete with `JOIN_DELETE_AUTOMATIC` (reject instead), checked before rejection so a rejected automatic row still returns `JOIN_DELETE_AUTOMATIC`. Rejected human-created rows refuse delete with `JOIN_REJECTED` (restore first). Delete removes the edge only; it does not stop a later automatic Job from inserting the same directed pair again.
- **FK resolution during structure Jobs:** if a collected foreign key cannot be resolved
  (missing referenced object/columns), has unequal local/ref column counts, or matches
  ambiguous referenced targets, the structure Job **fails** and the prior successful catalog
  snapshot is left unchanged (same success-only commit as §9).
- **Join path:** BFS over asserted (non-rejected) edges (max hops 1–5) from object or column locator; modes are
  explicit target locator, **query text** (candidates are objects reachable
  within `max_hops`; the question ranks that set), or graph
  exploration (the same reachable set, one shortest path per object, then
  `top_targets` by hop count). `max_hops` always means at most that many hops.
  Returns path summary and per-hop join
  expressions; responses may include a `reason` when no usable path is available
  (e.g. unreachable target). A start that cannot expand (`NO_START_COLUMNS`) is
  `JOIN_PATH_UNAVAILABLE` in every mode, including query text. HTTP `q` and MCP
  `query_text` are the same mode. When start is a column and `max_hops=1`,
  `direct_joins` is the start's asserted neighbors (query text does not omit them).
  Query-text mode ranks columns of the reachable set; the path
  envelope includes `rank_mode` (`vector` | `lexical`) when `q` / `query_text`
  is set and no explicit target is present, and `null` otherwise. A serving-time embed or neighbor failure is the
  same Problem Code as Catalog Search. An explicit target the caller has no level on is the unknown-object code (§6.1). An explicit target may be on another
  Source when the caller can read both ends. An open-ended path and `query_text` mode stay inside the start Source's graph.

## 10.5 Catalog search

- Ranking runs over Sources on which the caller holds `metadata:read` (§6.1). Both the lexical path and the vector neighbor query receive that set. An empty set is an empty page before a scan. A `source_id` the caller cannot read is an empty page.
- Cross-Source object and column search by **non-empty** query text (locator, name, schema,
  business_name, business_description) with optional `source_id` / `object_type` filters and
  `limit`/`offset`. Empty, omitted, or whitespace-only query is rejected for both object
  and column search with `CATALOG_SEARCH_QUERY_REQUIRED` (HTTP and MCP share that code).
- Ranking is one declared path per request, shared by HTTP Catalog Search
  and MCP `search_objects` / `search_columns`. When an embedding
  **Model Service** is in use, the purpose is not closed, and ready is true, the path is
  vector nearest-neighbor (complete state). Otherwise the path is the portable lexical
  ladder (process state): exact locator/name → prefix → name substring →
  business name/description substring. The SQL adapter executes that ladder in SQL;
  it does not change the tiers or same-tier item order (SQL tie-break uses `COLLATE "C"`).
  `source_id` and `object_type` constrain the lexical set and the neighbor query.
  Each page names the path (`rank_mode`: `vector` or `lexical`).
  If the query embedding call fails or exceeds the model API timeout, the request
  is `CATALOG_SEARCH_EMBED_FAILED`.
  Neighbor-score failure other than `PLATFORM_TIMEOUT` is `CATALOG_SEARCH_NEIGHBOR_FAILED`.
  Those errors do not page the lexical store
  (`refraq_catalog_search_vector_errors_total{reason=embed_failed|no_vectors|neighbor_failed}`).
  An empty neighbor list is a successful empty vector page.
  Serving-time path rate is `refraq_catalog_search_hybrid_total{outcome=vector|lexical}`.
  Semantic nearest-neighbor is `k` rows from the store (SQL `<=>` on `vector`; memory cosine),
  not a full-table load into the API process. Index and query vectors share
  `EMBEDDING_OUTPUT_DIM` (1024). One request holds one query vector; there is no
  process cache of query embeddings. Neighbor time is
  `refraq_catalog_neighbor_seconds` on `/metrics`. Catalog Search is a **Top-K Read**:
  `{ items, limit, offset, rank_mode, truncated }`, no `total`. `offset` past the
  window may be empty. Exact locator resolve is `GET /catalog/objects/resolve?ref=…` (or `GET /objects/{id}` by surrogate id), not Search.
  Per-Source list `q` is not this ranking. Model Service rules: `docs/business-model-services.md`.
- Concurrent Catalog Search and other platform short reads are bounded by the runtime
  capacity contract (`docs/env.md`). Excess in-flight work, a full platform pool, or the
  platform database refusing a new connection returns `PLATFORM_CAPACITY_EXCEEDED`
  (HTTP 503 + `Retry-After`). A platform short read or short write canceled by
  `statement_timeout` returns `PLATFORM_TIMEOUT` (HTTP 504, no `Retry-After`) — not
  `QUERY_TIMEOUT`, and not a silent lexical page when vector Search was on. Work that
  waits on an external system (Controlled Query, Catalog Sample, MCP `run_sql`, Source
  probe, vector query embed, Model Service probe, OIDC start/callback) uses one admission
  pool: pool full → `ADMISSION_CAPACITY_EXCEEDED` (503 + `Retry-After`); this actor's
  share full → `ADMISSION_ACTOR_LIMIT_EXCEEDED` (429 + `Retry-After`). A peek that exceeds
  `query_timeout_sec` remains `QUERY_TIMEOUT` (504). Slot and share sizes are deployment env,
  not a **System Parameter**.
- Per-Source object list pages **Current catalog** under one Source. Pagination uses
  `limit`/`offset`. Filters: `include_absent` (default include tombstones), `object_type`,
  optional `business_semantics_ready` (`true` | `false`; omit for no readiness filter).
  List `q` is optional; when present it is a literal case-insensitive substring of schema,
  technical name, or **Object Semantics** business name (not **Locator**, not business
  description; `%` and `_` are literal). Search endpoints require a non-empty query and
  use ranking, including locator and description. List items are summaries: empty
  `columns` / `foreign_keys` / `indexes` and empty `ddl`. Currently present objects as a
  structure graph (**Structure Diff**, **Join Path**) are not this list.

## 11. Controlled Query (Slice D)

Console, MCP, Catalog Sample, and a Data Channel live Source query use this guard. A Data Channel SQL node does not (`docs/business-data-channel.md`).

- Allowed: single read-only statement (SELECT, UNION/INTERSECT/EXCEPT, or `WITH … SELECT`).
- Reject: DDL, DML, multi-statement batches, row locking (`FOR UPDATE`), dangerous functions (for example `pg_sleep`, `xp_cmdshell`), and anything the platform cannot classify as read-only.
- L4 uses a dialect-aware SQL AST (sqlglot) keyed by Source `engine` (`postgresql` / `mssql` / `oracle`); parse failures and unclassified statements fail closed.
- Enforce timeout and maximum row count.
- Execute through the Source's embedded reachability; audit every attempt (statement summary or hash, User, Source, outcome). The caller needs `query:run` on that Source (§6.1). No level is `SOURCE_NOT_FOUND`. A level without `query:run` is `403` `AUTH_FORBIDDEN`.
- Prefer a database user that is itself read-only as defense in depth; platform guards remain mandatory.

## 11.1 Catalog Sample

- **Catalog Sample** is for tabular Catalog Objects (`table`, `view`, `materialized_view`). `procedure` and `function` are rejected (`SAMPLE_OBJECT_TYPE_UNSUPPORTED`).
- Permission: `catalog:sample` on the object's Source (distinct from `query:run`). No level is `CATALOG_OBJECT_NOT_FOUND`. A level without `catalog:sample` is `403` `AUTH_FORBIDDEN`. Seeded `operator` does **not** receive the Role key by default.
- HTTP: `POST /objects/{id}/sample`. MCP does **not** expose a sample tool; agents use `run_sql` for ad-hoc peek.
- v1 filter ops: `eq`, `neq`, `contains`, `is_null` (AND of filter list). Pagination: `offset` + `limit` with hard cap `offset + limit ≤` the `query_max_rows` **System Parameter** (seed **1000**, range 100–10000); response echoes `offset` / `limit` and `has_more` (heuristic); no default `total_count` / `COUNT(*)`. `order_by` is optional; without it, pagination order is unstable. Platform timeout is `query_timeout_sec` (seed **30**, range 5–3600).
- Optional `include_sql` returns the compiled statement for transparency; default responses omit SQL.
- Mid-term (versioned): may add single-table ops such as comparisons / `in` / `is_not_null` and richer `order_by` UX. Never joins, aggregates, or arbitrary expressions. Never default `COUNT(*)`.

## 12. MCP

- MCP tools use the same domain services and Permissions as HTTP APIs. They apply the authenticated User's **Source Access** (§6.1). `search_sources` lists Sources where that User holds `sources:read` and does not add identity rows for `sources:access_manage`. A locator on a Source the caller cannot open uses the same not-found code as an unknown locator.
- Metadata MCP is the agent **inquiry and living-registry** face (catalog, admitted semantics, joins, controlled query). Server `instructions` and scene `prompts` are product surface. It is not a system-operations face: Job and Scheduled Task observe/mutate stay Console / HTTP.
- `get_object` is the aggregate read (columns + DDL + object semantics). Cheaper projections `get_object_semantics`, `get_object_columns`, and `get_object_ddl` are admitted. HTTP object detail stays one page.
- Last-write-wins on semantics. Each applied object or column semantics write appends **Semantics Change** (old/new values) visible on the Catalog Object. Agents cannot clear via MCP; HTTP present-null still clears and still appends.
- Metadata MCP serves `POST /mcp/metadata` on the Console origin through an independent process. `Authorization: Bearer` accepts a **User PAT** or a **Delegated Access Token** bound to `{origin}/mcp/metadata` (`docs/business-oauth-delegation.md`). The root `/mcp` is not served.
- Agent `tools/list` and `GET /mcp/metadata/catalog` use the same catalog, filtered by Permission. Delegated scopes can narrow the tool list. The global MCP utility (`mcp`, `/console/mcp`) links to the Metadata endpoint page at `/console/mcp/metadata`.
- Contract detail: `docs/api-contracts-metadata-mcp.md`. Topology: `docs/architecture.md`, `docs/env.md`.

## 13. Management Audit

Persist management-plane events for at least:

- Source create/update/disable and ordinary access replace; capture replacement/clear and snapshot-window changes use the same Source events. Detail is allowlisted field names and credential retain/replace/clear intent, never username, password, ciphertext, connector configuration, or raw validation/driver errors
- Source reachability test (`source.test`) — success and failure; no secrets in detail
- Job cancel / terminal failure (summary); structure minting via `schedule.run` / Beat (no Source Job enqueue)
- Semantics and join writes
- User PAT create / deactivate / restore / soft-delete
- Controlled query execution
- Catalog Sample execution (`catalog.sample`)
- Scheduled Task create / patch / delete / run (`schedule.create` / `schedule.patch` / `schedule.delete` / `schedule.run`; no secrets)
- Source Membership create / level change / delete (`source_membership.create` / `source_membership.update` / `source_membership.delete`; resource type `source_membership`). Detail holds `subject` (`type`, `id`), `target`, `old_level`, and `new_level`. `old_level` is null on create. `new_level` is null on delete. A failed create (duplicate, unknown subject, unknown level) writes no event. Source create writes the creator's `maintainer` membership event for the same User as `source.create`

Each event: actor User id, timestamp, resource type/id, action, result (`success` / `failure`), optional detail payload without secrets. The audit list is not filtered by Source. A caller with `audit:read` can read a Source event for a Source they cannot open.
A mutating Source update that inserts a missing product-default schedule kind writes `schedule.create` for the same User as `source.update`. Source create writes `source.create` and `schedule.create` for each seed, attributed to the same User. Automatic lineage writes (FK sync and `sql_lineage` persist) produce no per-edge Management Audit Event; HTTP/MCP join writes still do.
Full platform audit of every login/Settings/Users path is out of scope for this phase (Foundation login paths may remain hook-ready only).

## 14. Success Criteria (Phase)

1. An authorized User can register database Sources (with embedded reachability) for PostgreSQL, MSSQL, and Oracle in the Data access workspace; registration seeds structure and join-detection **Scheduled Task**s; they can create additional Source-targeted **Scheduled Task**s and run-now **Jobs**, and browse Catalog Objects under each Source.
2. MCP clients using a User PAT or a Metadata MCP Delegated Access Token can invoke permitted tools; mutating calls are attributable to that User in audit.
3. Source access blobs are never stored or logged in plaintext; long-running Jobs do not block the API process.
4. Roles can grant read-only metadata access without granting Source write, query, or PAT management.
5. Documentation under `docs/` matches behavior; refraq is the sole authoritative registry (no `dbmeta` dual-read).
6. MCP addresses Sources/objects/columns by locator key; HTTP responses include `locator_key`.
7. Structure Jobs collect PK/FK/indexes/comments/defaults (engine parity documented); FK-derived joins insert when the pair is missing.
8. Object/column semantics persist across the admitted field set (including `open_questions`); every field passes §10.3 admission criteria, column `semantic_type` is vocabulary-checked, and `semantic_source` records last-write provenance (field-level MCP protection deferred).
9. Cross-Source object/column search with pagination works; join path lookup returns reachable hop chains.

## 15. Non-Goals

- Business Entity model and UI
- Serving / delivery layers
- Access request and contract approval workflows
- Client / machine-token management APIs
- Console P1: scope switcher implementation, global search implementation, theme workshops, notification center
- Access below the Source (per Catalog Object, schema, column, or row) and data masking on Controlled Query or Catalog Sample
- Filtering the audit list by Source
- Source Mirror details are defined separately in `docs/business-source-mirrors.md`; Source detail does not host a mirror list
- Per-Source **Type Mapping**
- Write SQL / unrestricted SQL consoles
- Migrating or dual-reading legacy `dbmeta` datasets
- Pre-creating empty domain packages before implementation code arrives
- A separate reusable Connection entity or credential sharing across Sources
- Treating read replicas as alternate Source targets for the same physical server
- Delivering non-database Source kinds (CSV/file import, Attachment APIs, etc.) in this phase — foresight only in §4.4
- Source soft delete and versioned credential history; capture replacement/clear still writes secret-free Source audit, and hard-delete respects capture continuity (§4.1.1)
- Query result type normalization / continuation tokens / data masking (deferred past depth)
- Full-text search engines or PG-only FTS as the ranking authority (vector complete state is defined in §10.5)
- Historical slot backfill / RRule; the platform's single stored-commitment recovery remains governed by `docs/business-scheduled-tasks.md`
- Treating **Job** or **Scheduled Task** as Metadata domain entities (platform rules: `docs/business-jobs.md`, `docs/business-scheduled-tasks.md`)

## 16. References

- `docs/business-user-tokens.md`
- `docs/business-jobs.md`
- `docs/business-scheduled-tasks.md`
- `docs/business-management-console.md`
- `docs/api-contracts-sources.md`
- `docs/api-contracts-jobs.md`
- `docs/api-contracts-schedules.md`
- `docs/api-contracts-metadata.md`
- `docs/api-contracts-tokens.md`
- `docs/api-contracts-audit.md`
- `docs/api-contracts-metadata-mcp.md`
