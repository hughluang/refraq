# refraq API Contracts: Source Mirrors

## 1. Purpose

This document specifies Metadata Mirror management, deployment verification and runtime interfaces, and the Foundation Notification Channel interface. Mandatory unknown evidence keeps capture admission blocked.

Related boundaries:

- Invariants and qualification: `docs/business-source-mirrors.md`
- Sources: `docs/api-contracts-sources.md`
- Errors, pagination and time: `docs/conventions-errors.md`, `docs/conventions-pagination.md`, `docs/conventions-time.md`
- Published modules: `docs/backend-layout.md`

## 2. Management HTTP

All paths are API-relative, authenticated by Session or User PAT. Failures use Problem Details with request ids, and timestamps use UTC Instants. For endpoints with a request schema, unknown fields return `422 REQUEST_INVALID`. There is no public raw connector configuration, secret read, target SQL, source offset mutation or snapshot REST endpoint.

| Method And Path | Permission | Contract |
| --- | --- | --- |
| `PUT /objects/{object_id}/mirror` | `metadata:read` on Source and maintainer access with `sources:write` | Set `{enabled: boolean}` by Catalog id or locator. Returns 200 `{mirror: {enabled, can_enable, can_disable, mirror_id}, operation_id}`. Setting an eligible, unregistered table to off returns a null operation id. |
| `POST /objects/{object_id}/mirror` | `metadata:read` on Source and maintainer access with `sources:write` | Resolve the table by Catalog id or locator. Send no body. Returns 202 after durable acceptance. The caller receives `{mirror: Mirror, operation_id}` |
| `GET /mirrors` | `metadata:read` | Offset Page, `limit` default 100/max 500, `offset` default 0; optional `source_id`, `status`, `q` literal Source/object-name substring, `runtime_id`, `grouped_state`, `published_only`, `cause` and `sort`. Default order is attention, copying, synchronizing, then stopped. Each item includes a nullable `sync` observation. |
| `GET /mirrors/{id}` | `metadata:read` | `{mirror: Mirror}` including redacted evidence, a top-level `can_enable` flag reflecting current table eligibility, and a nullable `sync` observation |
| `PATCH /mirrors/{id}` | `metadata:read` and `sources:write` | `{enabled: boolean}` durable intent. Returns `{mirror: Mirror, operation_id}` |
| `GET /sources` | `sources:read` | Console Source picker for Connection settings, see `docs/api-contracts-sources.md` |
| `GET /mirror-setup/status` | `console:access` | `{configured, sync_ready, capture_source_count, sync_table_count, published_count}`. Counts cover Sources visible to the caller through `metadata:read`. |
| `GET /mirrors/{id}/journal` | `metadata:read` | Newest first. Pass `before` from `next_cursor` and an optional `limit` (1 to 100, default 20). Returns `{items, next_cursor}`. |
| `DELETE /mirrors/{id}` | `metadata:read` and `sources:write` | Delete a disabled Mirror. An optional `expected_control_revision` guards an earlier confirmation. Returns 204 after cleanup or 202 with the pending operation. |
| `DELETE /objects/{object_id}/mirror` | `metadata:read` on Source and maintainer access with `sources:write` | Supply the disabled Catalog setting's opaque `delete_token` as a query parameter. It binds confirmation to the selected enrollment and revision. Returns the same deletion outcome as Mirror detail. |
| `POST /mirrors/{id}/recovery-requests` | `metadata:read` and `sources:write` | `{action: retry\|run_now\|postpone\|manual, expected_history_epoch, reason?}` scoped to the path Mirror. Run now, postpone and manual require a nonblank reason. Returns 202 `{operation_id, state: pending}` |
| `GET /sources/{id}/capture-status` | `sources:read` on Source | `{source_id, profile_id, availability, control, readiness, operations}`; no secrets; availability `disabled\|available\|degraded\|unknown` distinct from Source configuration `capture_state` |

`Mirror` includes `id`, immutable `source_id`/table binding, qualified table name, `enabled`, `status`, `published_generation_id` (nullable), `capture_generation`, `history_epoch`, `retained_lower_bound`, `committed_upper_bound`, `control`, `progress`, `profile`, `readiness`, `fault` (currently null), `operations` and nullable `sync`. Status is `waiting|snapshotting|catching_up|ready|stale|rebuilding|paused|needs_attention|disable_pending|unknown|disabled|source_fault`. A correlated snapshot notification projects `progress` with `stage` (scan or catching_up), `generation_id`, `notification_offset` and nullable `observed_at`. Until the current allocation has a verified notification, progress is null. `profile.qualification` reports `qualified` or `unverified`. Readiness items have `key`, `result` (`pass|fail|unknown|not_applicable`), `expected`, `observed`, `observed_at`, `owner`, `action`. Unknown required items block admission.

Mirror detail includes the storage schema, latest source size and row estimate. The `progress` fields `scanned_bytes` and `scan_percent` are nullable. Nullable `bytes_observed_at` and `byte_notification_offset` identify the last accepted byte measurement independently of the lifecycle notification. Missing or regressing counters preserve the prior byte observation. Historical counters without recorded provenance keep these two fields null. A correlated table scan completion receipt sets `scan_complete` and establishes 100% even when the runtime has no byte counter. The Open can remain pending through catch-up. Verified publication establishes the first publicly readable generation and History epoch.

Detail, list items and the list's status filter use the same current lifecycle evidence. The SQL store updates an indexed effective status in the transaction that records its evidence. It uses the same filter for the count and the ordered page. A passing admission for a pending Open requires the current table allocation under the applied Source command, matching the Mirror revision and capture generation. A blocked snapshot correlated to the current Open reports `needs_attention` and failed `incremental_snapshot_blocked` readiness while retaining its snapshot reservation. Capture admission can remain passed alongside that failure.

The Catalog PUT and the compatible enable-only POST each accept one table. The Role permission check runs before Catalog object lookup. A missing permission returns `403 AUTH_FORBIDDEN`. An unknown or inaccessible Catalog object returns `404 CATALOG_OBJECT_NOT_FOUND`. A visible object that fails Mirror table eligibility returns `404 MIRROR_NOT_FOUND`. Concurrent or repeated enables of the same table converge on the same Mirror and accepted Open operation. Reopening a disabled Mirror retains its identity. A 202 records desired state. Snapshot progress and the published pointer depend on subsequent runtime evidence.

`control` exposes `control_revision`, `credential_revision`, `owner_epoch`, `runtime_instance_id`, `applied_revision`, `observed_at` and nullable `stop_ack`. The redacted acknowledgment contains `operation_id` for the Mirror disable, `source_operation_id` for the observed Source stop, and `observed_at`. Confirmation requires a disabled Mirror, matching current and applied revisions and the matching applied disable journal entry. Until current stop evidence is accepted, a requested disable reports `disable_pending`. A qualified runtime may acknowledge the exclusion of an individual table while other tables are active. It binds independent connector exclusion, drained delivery and target fence evidence to the exact table revision. The published generation is retained.

Detail embeds the latest three journal events. Each records its category (request or observation), operation, revision, UTC time and applicable epoch and generation. Request outcomes can refer to a superseding request or the operation that supplied conclusive evidence. Detail exposes `latest_request`, `latest_observation`, `continuity_check`, `blocker`, `can_retry`, `allocated_generation_id` and `published_at`. Unmeasured timestamps are null. A Console Retry supplies both the expected control revision and History epoch. An inconclusive recheck completes that Retry and leaves its Open awaiting evidence.

A never-dispatched Mirror can be removed using durable Management evidence alone. Once a command or allocation may have reached the runtime, deletion requires the matching stop, released snapshot reservation and an available restricted target that can exclude all reader pins. Reapply the administrative Mirror target bootstrap to install the cleanup functions on existing targets. An accepted deletion exposes `deletion_operation_id` until cleanup is complete. Repeating the request resumes the same operation.

Operations include durable id, kind, revision, state (`pending|applied|superseded`), request time, evidence references and safe fault code. Recovery admission compares the expected History epoch and audits accepted intent transactionally. A retry cannot authorize destructive change. Reopening a published generation requires current target pointer, owner, fence, certificate and history observations before its open is applied.

Management reads require `metadata:read` on the Source. Lifecycle actions additionally require `sources:write` and maintainer access. Scope filtering precedes totals, grouping and pagination. Detail returns `mirror.can_write`. User-authorized target reads require `sources:data_read` and viewer-or-higher Source Membership. Hidden data bindings return `MIRROR_NOT_FOUND`. A held Source level without the data permission returns `AUTH_FORBIDDEN`. The HTTP surface exposes management metadata. Deployment verification reads the target rows and committed History through restricted paths.

### 2.1 Sync Observation

List items and Mirror detail include a nullable `sync` object written by the capture runtime. `sync` is null when no observation exists. A present object has `observed_at`, `stale`, nullable `phase` (`waiting|copying|syncing`), copy counts `written`/`received`/`total` with `total_source` (`scan|catalog`), `pending`, nullable `data_through`, `data_through_supported`, `last_change_at`, `last_commit_at`, `changes_24h`, `hours` (24 consecutive UTC hour buckets of `at` and `changes`, ending at the observation hour; missing hours are 0), nullable `row_count`/`row_count_at`, nullable `waiting_for`, `source_stalled`, nullable `source_stall_reason` (`agent_stopped|log_idle|clock_unavailable`) and nullable `remaining_seconds`.

Observations expire after 90 seconds. An expired observation sets `stale` true, hides `data_through` and remaining-time estimates, and does not keep a stalled classification. Copy progress counts Kafka messages. After a completed scan, `total` is the scan row count; before that it may be the catalog estimate. Pending is Kafka readable-position distance (`end - applied - 1`) and is not an event count.

`data_through` is the last applied change's source time while pending is positive. When the table is caught up, SQL Server uses the source CDC log time from `cdc.lsn_time_mapping`. MySQL, Oracle and PostgreSQL leave `data_through_supported` false and do not treat pending zero as caught up. A SQL Server source is stalled when the Agent is not running, the CDC log has not advanced for 15 minutes, or the source clock cannot be read. Clock reads use the source clock. Row counts are sampled at most every 10 minutes with a 3-second timeout; a timeout keeps the previous count and time.

These reads require only Source-scoped `metadata:read`. Source data grants are not required. A failed progress write does not interrupt delivery. No public write endpoint accepts observations.

### 2.2 Fleet Reads

All fleet endpoints require Source-scoped `metadata:read`. Fleet Sources own at least one registered Mirror, including stopped Mirrors. Contextual runtime assignments with zero Mirrors do not expand that universe. `source_id` selects one Source; `runtime_id` selects the group's fleet Sources, with `unassigned` identifying Sources without a runtime. Scope applies to counts before Inventory refinements or chart windows.

| Method And Path | Query And Response |
| --- | --- |
| `GET /mirror-fleet` | Optional `source_id`, `runtime_id`. Returns `observed_at`, `mirror_count`, `source_count`, `source_size`, `estimated_rows`, `published_count`, nullable `published_percent`, `attention_count`, `states`, `snapshot` and `runtime` |
| `GET /mirror-fleet/sources` | Scope plus optional literal Source-name/id `q` and Offset Page `limit`/`offset` (default 12, max 100). Returns Source fleet projections ordered by Source ID |
| `GET /mirrors` | Existing Source/status/search parameters plus `runtime_id`, `grouped_state=synchronizing|copying|attention|stopped`, `published_only`, `cause=schema|permission|continuity|pending_stop|source_prerequisite|snapshot_evidence|capture_apply`, `sort=priority|size|rows|table`. Returns the Offset Page envelope, `cause_counts` and each item's nullable `sync`. Console pages contain 12 items. Literal case-insensitive `q` includes qualified table and Mirror ID |

`source_size` and `estimated_rows` have nullable `value`, `sampled` and `missing`; values sum latest collected statistics for registered Mirror tables only. Unknown statistics do not contribute zero. Percentages are null when their denominator is zero. `states` maps each of the four groups to `count` and nullable `percent`. Classification is shared with Inventory predicates. `snapshot` has nullable `scanned_bytes`/`source_size_bytes`, `sampled`, `missing` and `queued`; byte totals include only observed scans/catch-ups and the source sizes of those same tables.

Source projections contain `id`, `name`, nullable `runtime_instance_id`, `mirror_count`, `attention_count`, `source_size` and `estimated_rows`.

`runtime` is the capture-process heartbeat: `online`, nullable `valid_until` and nullable `reason`. The heartbeat is current while the stored runtime validity is unexpired. A synchronizing table whose fresh `sync.source_stalled` is true is classified as Needs attention with cause `source_prerequisite`.

Inventory items add `grouped_state`, nullable `attention_cause`/`attention_since`, nullable `source_size_bytes`, `estimated_rows` and nullable `sync`. `cause_counts` describes scope, search, state and publication predicates before the selected cause. Priority order is attention, copying, synchronizing, stopped. Attention sorts blocked unpublished Mirrors, blocked published Mirrors, then pending stops; blocked groups sort longest wait first. Numeric sorts descend with unknowns last; table sort ascends. Every order has an identity tie-breaker. Filtering, sorting, total and paging apply to the entire set.

### 2.3 Console Connections And Site CDC Configuration

The Console Source picker uses `GET /sources`. `GET /sources/{id}/mirror-setup` returns revision, engine, Source location, capture-login presence, snapshot window, enabled count, Source database CA summary and runtime status. These endpoints and their Source writes require `sources:write` on the Source.

`PATCH /sources/{id}/mirror-setup` requires the current integer `revision` (initially zero). Omission retains values. The only optional field is `identities.source`, which accepts a CA PEM or clears it with null. Stale revisions return 409. Responses omit secrets. Audit records field names and revisions.

Site Kafka and Connect settings live on `GET/PATCH /mirror-setup/site`. The capture runtime pushes credentials to the private receiver described in §2.4. No device enrollment, script download or credential polling endpoints are exposed.

| Method And Path | Permission | Contract |
| --- | --- | --- |
| `GET /mirror-setup/cas` | `settings:read` or `settings:write` | Site CA summaries, including disabled and expired entries |
| `GET /sources/{id}/mirror-setup/cas` | `sources:write` on Source | Selectable CA summaries only |
| `POST /mirror-setup/cas` | `settings:write` | Import `{name, pem}`, return 201 with summary |
| `PATCH /mirror-setup/cas/{ca_id}` | `settings:write` | Submit `{revision, name, enabled}`, return updated summary |
| `GET /mirror-setup/cas/{ca_id}/usage` | `settings:read` or `settings:write` | Rows of `{source_id, name, role}` filtered by Source write access before counting, ordered by Source ID then role |

All three GETs return an Offset Page with default `limit` 50, maximum 100. CA lists accept optional `q` for a case-insensitive literal name substring and order by name then ID. Summaries contain `id`, `name`, `revision`, `enabled`, `expired`, earliest `expires_at` and `certificates` with subject, issuer, SHA-256 fingerprint and expiry (`expires_at`). The initial revision is 1. Names are trimmed and contain 1 to 128 characters. Import accepts up to 64 KiB of PEM containing distinct valid CA certificates only. Matching certificate sets are duplicates regardless of order. No response or audit contains PEM or private keys.

Source setup reads include `credential_delivery` with `state` (`saved`, `pending`, `applied`, `failed`, `unknown`), nullable `observed_at` and nullable `error_code`. A current observation may also include `first_at`, `retry_at` and `http_status`. The same read includes nullable `capture_fault` for a current classified fault and `connector_name`. The observation is scoped to capture, Source setup, site and control revisions. A stale observation cannot confirm application. Saved settings without a running task require no credential publication. Source service checks include `credential_store` and `credential_read` without paths or worker credentials. Those checks do not cover Source certificate identity or whether the capture task started.

A Connect reply that is not success is classified before it is stored. Codes are `source_tls_hostname`, `source_tls_untrusted`, `source_login_rejected`, `source_unreachable`, `connect_credential_unreadable`, `credential_receiver_unavailable`, `connect_paths_denied`, `connect_unreachable`, `connector_rejected`, `capture_signal_missing`, `table_prerequisite`, `delivery_blocked`, `mirror_storage_unavailable`, and the existing `credential_store`, `connector_failed`, `capture_profile_unavailable`, `history_tls_identity_required` and `credential_revision_conflict`. `connector_rejected` keeps the HTTP status. A timeout or missing reply stays `unconfirmed`. Raw Connect bodies, paths and accounts are omitted from the database, API and logs. After credentials are `applied`, a later snapshot or delivery fault is stored separately and does not revert the credential observation. When GET shows the current command is not applied, the runtime replays the same command and configuration after 60 seconds. A connector that was already applied and then stopped externally is not resumed automatically.

`GET /mirror-setup/site` accepts settings read or write and returns `configured`, `bound` (addresses locked), the saved endpoints and redacted identities. PATCH and `POST /mirror-setup/site/check` require settings write and accept `revision`, optional `configured`, `bootstrap_servers`, `connect_origin` and `identities` for `kafka`, `connect` and `history`. Optional `rotate_ca` maps a role to exactly one `ca_id` or PEM `ca`, retaining that endpoint's saved client and SASL identity. A role cannot appear in both maps. A full identity replacement uses `identities`. A draft PATCH on an unconfigured site omits `configured` or leaves it unset and stores incomplete settings without probing. PATCH with `configured: true` probes the current draft and saves only when the checks pass. `configured: false` is rejected. A check reports Kafka, Connect, cluster, plugin, runtime, receiver publication, worker reads and storage results without saving. Kafka passes only when the capture identity can read cluster metadata, describe a topic under the generated capture prefix, and use the capture consumer group. A denied topic check still describes the consumer group so both missing grants can appear together. Connect passes only when `/`, `/connector-plugins` and the generated connector `status`, `config` and `offsets` paths are readable; HTTP 404 on a missing connector is allowed. Catalog list and object reads always include table Mirror settings. Starting table synchronization still requires a configured site.

Site reads and checks expose `credential_store` for atomic receiver publication and `credential_read` for all local workers (`pass`, `fail` or `unknown`). On failure, optional `credential_error` distinguishes `credential_receiver_unavailable` from `credential_store`. The check tests the current draft. Its `ready` requires the receiver writer and the other activation checks. `sync_ready` additionally requires worker reads. The optional `shared_history_identity` warns when the Connect public key matches the effective history client key. It does not determine gateway permissions.

Site and progress reads report `sync_ready` only for a configured site with both passes observed by the live runtime for the saved revision within 45 seconds. An ordinary heartbeat cannot extend credential evidence. Stale or missing observations become `unknown`. A new enable or resume with an unconfigured site returns 422 `MIRROR_ENDPOINT_REQUIRED`. Missing credential readiness returns 422 `MIRROR_CREDENTIALS_NOT_READY`, or the same code per rejected batch item. Disabling and idempotent repeats remain available.

Failed Kafka or Connect observations may include `causes.kafka` or `causes.connect`. Kafka `code` is `tls`, `timeout`, `unreachable`, `authentication` or `permission_denied`. A `permission_denied` cause includes `missing` (`topic`, `group` or both), the grant prefixes `topic_prefix` (`refraq_`) and `group_prefix` (`refraq-`), and `principal` as `CN=` plus the capture client certificate common name when that certificate is present. A present certificate that cannot be parsed sets `principal_unreadable` true and omits `principal`. Connect `code` is `tls`, `timeout`, `unreachable`, `client_rejected`, `connector_paths_denied` or `invalid_response`. `client_rejected` and `connector_paths_denied` include the observed HTTP `status`. `connector_paths_denied` also lists the denied `paths` among `status`, `config` and `offsets`. Causes omit credentials, raw errors, topic inventory and cluster IDs. When the capture process is offline, site reads and checks include `runtime_reason`: `never_seen` when no heartbeat has been recorded, or `stale` when a previous heartbeat has expired. A failed storage probe includes `storage_reason`: `not_provisioned` when the API has no installer-owned mirror connection files, or `unreachable` when those files exist but the target connection, schema or privilege check fails. These reason codes omit paths, connection strings and exception details. Site reads include the pinned Debezium `connector_version`. Site checks may include `unverified` keys for inconclusive observations. Plugin discovery covers the responding Connect worker only.

- `POST /sources/{id}/mirror-setup/check` requires Source `sources:write` and no body. It returns `{checked_at, connector_version, ready, items}` with `{key, status, reason, action}` per observation. Status is `pass`, `fail` or `unknown`. The read-only check evaluates the selected engine's plugin and applicable history transport without returning site addresses or credentials.
- When a plan is available, `POST /sources/{id}/capture-prepare` includes `table_count` across the planned capture scope and `impacts` drawn from `signal`, `postgresql`, `mssql`, `oracle`, `login` and `grants`. Preview precedes explicit confirmation of changes.
- `POST /sources/{id}/mirror-batch` requires Source `sources:write` and `metadata:read`. Send `{object_ids, enabled}` with 1 to 100 IDs and a boolean. The response contains `items` in first occurrence order, each either `{object_id, ok: true, mirror_id, operation_id}` or `{object_id, ok: false, code}`.
- `POST /sources/{id}/mirror-batch/progress` requires Source `metadata:read`. Send `items` containing 1 to 100 enable-operation references of the form `{object_id, mirror_id, operation_id}`. Returned `items` include each reference plus `state`, `published`, `status`, `scan_percent` and `waiting_for`. Mismatched references return 404. Publication requires evidence for the requested operation.

### 2.4 Private Credential Receiver

The gateway at the site Connect origin requires mTLS and authorizes the following private paths under `/refraq/v1/credentials`. These are separate from Management HTTP and Kafka Connect REST. Responses exclude credentials, digests, filesystem paths and worker bodies. The caller must reject redirects and unconfirmed responses.

| Request | Contract |
| --- | --- |
| `GET /health` | Internal cluster ID, `credential_store` and `credential_read` |
| `GET /{connector}` | `cluster_id` identifies the target and `revisions` lists tracked versions for scoped retirement |
| `PUT /{connector}/{revision}` | `{cluster_id, authority, engine, files}` with base64 values. Returns `{state: "installed", revision, authority, receipt}` after atomic persistence and read-back |
| `GET /{connector}/{revision}` | Current installation receipt or `{state: "absent"}`. A missing route is a failure |
| `POST /{connector}/retire` | `{cluster_id, authority, keep, revisions}` names the current version to retain and the complete list of superseded versions. Stop uses null and removes all tracked versions. Returns `{state: "retired", authority, keep, receipt}` |

The connector is Source-derived. A revision is its name followed by an underscore and 32 lowercase hexadecimal digits. Authority contains `source_id`, `binding_id`, `runtime_instance_id`, `owner_epoch`, `control_revision`, `credential_revision`, `capture_generation`, `operation_id` and `kind` (`reconcile` or `stop`). The receiver fences older commands and contradictory same-revision authority. Receipts are opaque and bound to the operation. A repeated successful retirement may supply the original list or an empty list.

Every installation contains `login.properties` and `source.ca`. Engines other than PostgreSQL also use `source.properties`, `source.p12`, `history.properties`, `history.p12` and optionally `identity.p12` for schema history. Each decoded file is limited to 1 MiB. Reject unknown files and malformed requests with 400, authority or content conflicts with 409, bodies larger than 10 MiB with 413 and unavailable storage with 503.

### 2.5 Independent Evidence

Independent services accept mTLS POST requests under `/v1/capture/` and return `{signature}` as an EdDSA JWT with exact authority, scope, operation ID and purpose, pinned issuer, audience and key ID, jti, iat, nbf and exp (at most one hour). Each request supplies `authority`, `scope` and `operation_id`.

| Route | Signed purpose and additional claims |
| --- | --- |
| `checks` | Each observer signs `observation:check` with `verified: true` for Source ID and scope including role, instance, revision tuple, engine, Source location, transport, endpoints, signal table, cluster ID and dispatch tables |
| `installations` | Gateway signs `observation:installation` for current capture authority and the check scope without role, plus generated history references where applicable. Claims include `profile`, `tables`, `cluster_id`, `limits` and `max_age_seconds` (1..60). See `docs/env.md` §1.4 |
| `assignment-authorizations` | Gateway signs `owner_allocation` for the proposed authority, profile and published scope, including the submitted `previous_authority` |
| `replacement-authorizations` | Gateway signs `replacement_owner` with the submitted `previous_authority` and replacement scope bound to the recovery operation |

Authorization retries must return the identical signed token for the same operation and request. The separate owner observation still has to prove exclusion and target fencing.

## 3. Management And Runtime Interfaces

The following entry points serve Metadata, runtime and deployment verification. Cross-package imports follow `docs/backend-layout.md`. Data transfer objects are immutable values; credentials are excluded. Composition binds external delivery, secret, target and notification adapters.

| Module | Callable Contract And Transaction Boundary |
| --- | --- |
| `backend.metadata.mirrors.service` | `enable_for_object(object_id, *, actor_user_id, actor_token_id=None)` accepts the already authorized canonical Catalog id and commits registry, Open operation and audit. `read_published_scope(session, source_id)` reads the registry under the caller’s Source lock |
| `backend.metadata.mirrors.history` | `capture_bound(*, mirror_id, execution_user_id)` returns epoch and bounds. `read_incremental(*, mirror_id, execution_user_id, after, through, limit)` checks current authorization and the gate and returns a bounded page. `invalidate_history(session, *, mirror_ids, reason, operation_id)` closes gates and enqueues target invalidation before target mutation |
| `backend.metadata.mirrors.application` | Runtime-only `apply_batch(*, authority, generation_id, partition_identity, records)` uses the sole fenced target transaction; returns committed coverage after commit |
| `backend.metadata.mirrors.publication` | Runtime/recovery `publish_generation(*, operation_id, authority, generation_id, certificate)` validates persisted complete certificate and atomically switches target pointer; reconciliation reports observed commit, not accepted intent |
| `backend.metadata.mirrors.bootstrap` | Administrative process `python -m backend.metadata.mirrors.bootstrap` idempotently installs Metadata-owned target schemas, roles, restricted functions and version marker; serving startup validates marker/roles and refuses mismatches rather than doing DDL |
| `backend.metadata.capture.runtime` | Independent product process entry `python -m backend.metadata.capture.runtime`, assembled with allowlisted Connect/signal/Kafka/secret/target adapters; durable command consumer and applier, not a Job or API child |
| `backend.admin.notifications.service` | `enqueue_notification(session, *, event_id, event_type, scope, evidence, severity, responder, safe_action)` writes redacted deduplicated notification intent within caller management transaction; Foundation never imports product packages |

Bootstrap identities are `refraq_mirror_owner` (`NOLOGIN NOSUPERUSER NOBYPASSRLS`, object/function owner), `refraq_mirror_applier` (restricted LOGIN, guarded apply/publication execution only) and `refraq_mirror_gateway` (restricted LOGIN for authorized read/pin functions, no direct row-table grants). None inherits Entity/query owner privileges. Guarded functions use a fixed safe search path and revoke PUBLIC execution. Administrative bootstrap alone may assume the owner role; the applier cannot assume it. Gateway authorization is established by the product service after current Source grant checks, not a caller-supplied User/Source id passed directly to arbitrary SQL. The target pool and secret settings in `docs/env.md` preserve these distinct identities.

`authority` contains Source/resource binding, owner epoch/runtime instance, control/credential revision and capture generation. `partition_identity` contains runtime cluster id, topic incarnation id and partition; records contain offset, typed key/schema mapping, operation origin and table/capture lineage. Offsets are contiguous coverage, including classified non-row records. Supported operations are absolute upsert/delete; unsupported key/type/envelope blocks before progress. Batch rollback rolls back rows/log/progress together. Only current installed task authority is accepted; historical record credential age is not a replay rejection rule.

`certificate` contains operation/table/capture/target generation ids, owner/control stamps, successful correlated source completion evidence, producer quiescence/exclusion evidence, reconciled durable source checkpoint, exact expected partition set/end-offset vector, target applied coverage, schema/key fingerprint and empty-table proof when applicable. Persist it before pointer change and recover it by operation id. If the selected profile cannot prove ordered source-to-delivery coverage, reject publication; never synthesize a certificate from lag or elapsed time.

The guarded first switch requires target coverage at the exact certified boundary. An exact retry under the current fence confirms publication while the pointer still names that published generation and target coverage is at or beyond the certified boundary. A superseded pointer or contradictory publication state blocks reconciliation.

Initial open reconciliation requires the committed target pointer, matching certificate and current history epoch under a target observation guard. The guard stays held through the Management transaction that records the generation, initializes the history gate and marks the open applied. An exact retry can confirm its durable Management receipt after the pointer or epoch changes. A historical receipt provides no current pointer or readiness guarantee.

Qualified writers serialize changes to the target pointer, history epoch, and authority against the same Management Source and history fences through target commit. This serialization also covers loss of the target observation session, which releases its database locks. A deployment with independent writers requires a durable target barrier that stays in force through the matching Management commit.

Management consumes `history_loss` receipts through `invalidate_lost_history(text,jsonb,boolean)` on the restricted target applier. The target commits the epoch reset, per-Mirror capture lineage exclusion, and an immutable receipt together under the same stream locks used by allocation, apply, certificate persistence, and publication. An exact replay acknowledges the original transition after a lost reply. The legacy `invalidate_history(text,jsonb)` entry point continues to handle ordinary retention and preserves existing exclusions.

Upgrade requires rerunning the administrative target bootstrap and replacing old Management receipt consumers before loss processing resumes. A missing loss function leaves a pending Management gate invalidating. An existing unfenced target receipt cannot acknowledge a loss. Previously applied legacy losses require explicit qualification of the target epoch and old writer exclusion, or remediation, before reuse. An applied Management receipt alone cannot establish a clean epoch.

A position serializes as `{mirror_id, history_epoch, commit_seq, entry_seq}`. `commit_seq` is a locked committed-prefix counter, not a database sequence reservation; `entry_seq` orders entries within that commit. An entry includes position, source/capture/target lineage, `origin: live`, operation, typed key, before/after images. Only effective live entries appear in incremental pages. `through` fixes an upper committed bound; each page checks retained lower bound and matching gate/target epoch. Cursor tokens cannot bypass authorization.

## 4. Signed Capture Scope

The internal signed `published_scope` contains each registered Mirror’s immutable table binding, `mirror_id`, `mirror_revision`, and `included` from its explicit desired state. A disabled entry remains in scope with `included: false` so the runtime can prove exclusion for that revision. Source admission and runtime evidence govern execution. The deployment profile lists the tables the DBA has qualified. The connector and applier run the enabled subset of that inventory. The registry includes a newly enabled sibling as soon as Open is accepted. When the current connector is completing an in-flight first copy, it keeps its existing signed command through publication. The runtime then expands the connector scope to include the queued table. An exclusion or revision change to a configured table takes effect immediately. An ordinary takeover reserves and signs the desired registry at the time of reservation. A lost gateway response can be retried with that request while the previous authority still matches. Promotion requires exclusion and target-fence verification for the reserved inventory. If the registry changed during takeover, the promotion transaction also writes the superseding command for the current inventory. Only an active snapshot bound to that excluded authority and a verified target fence can release its reservation during takeover.

The private scope-fence observation binds the current Source command, scope and per-table target fence receipts. A running observation may carry `table_exclusions` with the excluded scope entry and the connector exclusion, delivery drain and target fence references. The runtime verifies signatures, freshness and the exact revisions before recording exclusions.

An interrupted first-copy scope fence may carry `inconclusive_tables`, keyed by Mirror ID with a signed evidence reference per table. This holds the first Open at its current revision until the observer supplies a verified partition in `table_boundaries`. A new Open also waits for an abandoned snapshot reservation on the same Source. The runtime accepts the original scan's authenticated terminal notifications, a matching terminal Source stop, or proven takeover exclusion as release evidence.

Retained resume decisions bind the original published generation and current Source scope. A continuous decision requires authorization for the current target fence. A gap decision identifies the qualified data partition and last skipped offset for an empty replacement. Unknown continuity leaves that table pending. Table-gap invalidation advances only the affected history epoch and retires its old writers before the new generation receives records. The normal capture loop reconciles publication after the independent deployment verifier stores a completion certificate in the target.

Capture engines are registered in `backend.metadata.capture.engines`. Each registration supplies the profile, decoder, topic name, publication checkpoint confirmer and replacement baseline keys of one Source engine. The runtime selects the engine from the single `<engine>_profile` key of a Source entry. Replacement candidate baselines carry exactly the engine's baseline keys plus `connect`, `kafka` and `task_running`. The per-engine log position and checkpoint evidence are defined in `docs/business-source-mirrors.md` §10 and validated by `backend.metadata.capture.checkpoints`. `Mirror` responses include `source_engine`, the registered engine code of the Source.

## 5. Foundation Notification HTTP

| Method And Path | Permission | Contract |
| --- | --- | --- |
| `GET /settings/notification-channel` | `settings:read` | `{channel: {configured, primary_configured, fallback_configured, responder, delivery_state, last_test_at, last_fault_code}}`; no URLs/credentials |
| `PUT /settings/notification-channel` | `settings:write` | `{primary: {https_url, credential}, fallback: {https_url, credential}, responder}`; credentials write-only, whole route stored encrypted; returns redacted channel projection; routes must be distinct and approved for independent failure handling |
| `POST /settings/notification-channel/test` | `settings:write` | Enqueue explicit redacted route test, return 202 `{operation_id, state: pending}`; eventual primary/fallback outcomes visible in `delivery_state`, never report queued as delivered |

Credential is `{header_name, secret}` used only for authenticated HTTPS delivery; reject hop-by-hop/reserved header names, insecure destinations and redirects outside approved egress policy. Updates replace full route configuration and write redacted audit atomically. Delivery uses event id as an idempotency key and records attempts/next-attempt/final failure; bounded profile-approved retry/fallback is independent from workflow actions. A route test must exercise both paths before production admission. Endpoint tests never contain source data. Notification errors use `NOTIFICATION_ROUTE_INVALID` (422), `NOTIFICATION_DELIVERY_UNCONFIRMED` (409) for attempted admission without verified routes; asynchronous delivery failure is visible state, not a false HTTP success certificate.

## 6. Errors And Audit

| Code | HTTP | Meaning |
| --- | --- | --- |
| `MIRROR_NOT_FOUND` | 404 | Unknown id or hidden data binding |
| `AUTH_FORBIDDEN` | 403 | Missing capability, missing current data grant or inactive User |
| `MIRROR_READ_UNAVAILABLE` | 503 | Target unreachable or no complete eligible generation; retryable, no rows/progress |
| `MIRROR_HISTORY_INVALID` | 409 | Epoch, retained bound or management/target gate mismatch; no implicit reset |
| `MIRROR_CA_INVALID` | 422 | Invalid, out-of-date, repeated or non-CA certificate in the import |
| `MIRROR_CA_DUPLICATE` | 409 | The same CA set already exists |
| `MIRROR_CA_NOT_FOUND` | 404 | CA ID does not exist |
| `MIRROR_CA_UNAVAILABLE` | 422 | Selected CA disabled or expired, or attempted reactivation after expiry |
| `MIRROR_HISTORY_UNSUPPORTED` | 422 | PostgreSQL has no schema history connection |
| `MIRROR_CONTROL_CONFLICT` | 409 | Stale expected epoch/control, contradictory command or unproven owner exclusion |
| `MIRROR_PUBLICATION_BLOCKED` | 409 | Missing/invalid completion certificate, schema/key or coverage proof |
| `MIRROR_IN_USE` | 409 | Disable synchronization before deleting the Mirror |
| `MIRROR_STOP_UNCONFIRMED` | 409 | The current stop or target fence remains unverified |
| `MIRROR_SNAPSHOT_IN_USE` | 409 | The snapshot reservation still needs to be released |
| `MIRROR_READERS_IN_USE` | 409 | A reader retains a pin on this Mirror |
| `MIRROR_RECOVERY_AUTHORIZATION_REQUIRED` | 409 | Unsafe/unknown schema or non-allowlisted recovery requires explicit decision |
| `SOURCE_CAPTURE_RESOURCES_RETAINED` | 409 | Source has retained capture binding; delete refused before cascades |

Audit `mirror.enable`, `mirror.disable`, `mirror.delete`, `mirror.recovery_request` and `notification_channel.replace|test` with actor, Instant, operation and scope ids, reason and allowlisted state. Automatic events use typed notification envelopes.

## 7. Non-Goals

- Public row SQL, raw connector settings, credential fetch, automatic resource release, mirror MCP or per-table ACL APIs.
- A second cursor authority, distributed-transaction assumption, automatic workflow external dispatch or a qualified version matrix inferred from these contracts.
