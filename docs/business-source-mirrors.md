# refraq Business Rules: Source Mirrors

## 1. Scope

This document defines Metadata-owned Source capture, shared full-column mirrors, transactional application, publication, authorized deployment verification, recovery and operational notification. The architecture is an approved design contract, not evidence that a runtime, engine version or deployment profile has passed qualification. Unknown mandatory evidence blocks admission, not implementation of these contracts.

Related boundaries:

- Source configuration and access: `docs/business-metadata.md`, `docs/api-contracts-sources.md`
- Mirror management and target interfaces: `docs/api-contracts-source-mirrors.md`
- Package boundaries: `docs/backend-layout.md`, `docs/modules.md`
- Deployment configuration: `docs/env.md`

## 2. Ownership And Deployment

Metadata owns capture admission/control in `backend/metadata/capture/` and mirror registry, application, publication, reads, history and recovery in `backend/metadata/mirrors/`. Mirrors are not Business Entities. Metadata must not import Entity or Channel internals, even when both use the entity database. Composition binds external adapters.

The deployer installs, upgrades and supervises the optional independent Connect/Kafka infrastructure and product-owned capture runtime. API and Beat dispatch durable management intent; neither transports events nor spawns/supervises these processes. The Connect + Kafka reference design, identical for every registered Source engine, uses one keyed topic and one partition per table, ordered per table, with no partition-count change within a capture generation. It makes no cross-table source-transaction atomicity promise. A standard sink is a bounded comparison candidate, not a second production backend.

The management database owns Source configuration, resource bindings, control commands, Mirror operations, recovery requests and history invalidation gates. Dedicated `source_mirror` and `source_mirror_state` schemas in the separate entity database own rows, fences, generations, delivery progress, log counters and reader pins. A Metadata bootstrap entry owns those schemas and guarded functions; it must not call unpublished Entity bootstrap helpers. A dedicated non-superuser owner owns the objects. Restricted applier and read-gateway logins have no unguarded DML or raw row-table grants; ordinary Entity/query roles have no mirror grants. Bootstrap administrative credentials are never used by serving processes.

## 3. Durable Control And Source Safety

| Record | Rule |
| --- | --- |
| `source_id`, immutable resource binding id | Reserve on first capture credential configuration under the Source row lock, before external allocation even when no external resource exists; preserve after uncertain allocation, rotation, clear, disable and last close |
| `capture_revision` | Credential revision only; preserve Source retain/replace/clear semantics |
| `control_revision` | Monotonic executable desired-state revision, independent of credential revision; covers scope, status, credential reference and snapshot configuration |
| `owner_epoch`, runtime instance id | Explicit fenced owner term; not a timed lease |
| `capture_generation` | Capture lineage; changes on actual discontinuity/rebaseline, not ordinary retry/rotation |
| `operation_id` | Durable control/snapshot identity, reused after uncertainty, restart and takeover |
| `applied_revision`, `observed_at`, `stop_ack` | Independently observed evidence stamped with owner, generation, control and credential revisions; HTTP acceptance is not evidence |

Source PATCH, resource allocation and deletion use the same Source lock ordering. Delete checks retained bindings before catalog or schedule destruction and returns `SOURCE_CAPTURE_RESOURCES_RETAINED` while bound, even if disabled. Disabled unbound Sources remain deletable. Retargeting bound resources returns `SOURCE_CAPTURE_SCOPE_LOCKED`. Ordinary lifecycle commands never drop a slot, offsets or delivery history. Explicit safe DBA/deployer release is outside ordinary Source deletion; no automatic release API is implied.

Management commits desired intent, a redacted audit and command outbox together. The capture runtime reads committed commands under a durable command journal and local per-Source execution lock. It sends allowlisted connector settings and protected references to Connect over mutually authenticated HTTPS. Repeated operation ids return the prior outcome; lower epochs/revisions are rejected. Connect REST handles lifecycle only; snapshots use a supported signal channel and separately correlated terminal evidence. Raw user connector settings are forbidden.

Takeover records pending intent, proves exclusion of the old task/runtime (termination or demonstrated source/broker/network authority exclusion), installs the target fence, starts the authorized owner, then acknowledges applied state. Incrementing an integer alone does not exclude an old producer. Missing exclusion proof remains blocked/unknown. Every target application and publication transaction locks and verifies the installed fence. Credential authority applies to the running command/applier; accepted durable pre-rotation events remain replayable by a new authorized owner.

Management encrypts credentials at rest. The runtime publishes revision-scoped protected files on a dedicated shared volume. Only trusted Connect workers have read access. Credential values are excluded from projections, audit, argv and errors. Rotation acknowledgment requires installation and revocation checks, not REST success. A matching stop acknowledgment proves rejection of retired commands, stopped task/source session, no retired in-flight application, and the installed target fence. No timeout, reconnect or accepted disable substitutes for proof. Unreachable clear/disable stays pending with urgent deployer guidance.

Existing capture may continue through management loss only while credential/revocation validity, exclusive ownership, source pressure measurements and safe bounded delivery remain independently enforceable. Missing/stale mandatory measurements block locally. Pausing capture does not halt WAL/binlog growth; clearing a buffer does not reclaim source history.

The DBA and deployer approve a redacted profile sheet containing exact engine/connector/transport/target versions and artifacts, topology, scope, privileges, key/type mappings, ordering and barrier capabilities, workload, source-log/disk/scan/buffer warning and stop limits, observation freshness, intervention budgets and responsible primary/fallback alarm routes. There are no universal numeric defaults or outage-duration guarantees. Missing inspection rights mean `unknown`, not pass or failed prerequisites. Each readiness item records `pass|fail|unknown|not_applicable`, expected/observed values, observation Instant and remediation owner/action. Mandatory unknowns block admission. An independent actionable alarm must reach on-call during management outage before production capture; management notifications cannot replace that drill.

## 4. One Transactional Target Writer

Transport identity is `(runtime_cluster_id, topic_incarnation_id, partition, offset)` plus decoded Source/table/capture lineage. Topic recreation or repartitioning is an explicit discontinuity, never an offset reset in place. Keys, LSNs, timestamps and transaction ids are evidence, not unique delivery ids. Target delivery progress is authoritative; Kafka group offsets are restart hints, not consumer checkpoints.

One ordered microbatch transaction must:

1. Lock owner/control fence, generation state, per-partition progress and stream state in a stable order; reject unauthorized owners and generations.
2. Reject committed offsets before effects and require contiguous coverage, including explicitly classified control/tombstone records. Never skip a failed record.
3. Apply parameterized absolute upserts/deletes with quoted generated identifiers, supported typed/composite keys and qualified table identity. Preserve unchanged large-value placeholders; never write them as literal values.
4. Compare actual old/new values. Append one before/after record per effective live mutation. No-op upserts, absent-row deletes, baseline/recovery materialization and publication markers are non-dispatchable.
5. Commit rows, log entries, locked per-stream commit counter and delivery coverage atomically, then acknowledge transport.

A crash after commit before acknowledgment must replay without effects. Replayed source events at new transport offsets must also be harmless under qualified ordering, absolute application and effective-value comparison, including supported key changes. Unsupported envelopes block admission. A sequence allocation alone is not a committed visible prefix; the stream-state lock remains held through commit. Issue-independent writers, polling reconstruction and separate log transactions are forbidden.

## 5. Generations, Publication And Pins

There is one logical mirror per `(source_id, stable table identity)` with immutable mirror id. Generated table names encode mirror/generation ids. Preserve legal source column names within PostgreSQL's 63-byte limit, otherwise persist stable ordinal mappings. Persist schema fingerprint, native precision/Normalized Type mapping and admitted key specification. Declared keys need proven non-null uniqueness and usable update/delete identity; declarations alone do not admit a table.

Generation states are `requested -> building -> catching_up -> complete -> published -> retired`. Persist capture lineage separately from target generation, baseline operation id, source terminal evidence, expected partition set and target-applied boundary vector. Build first and replacement generations from empty isolated rows. Faults never move the published pointer.

Publication requires a quiesced, fenced handoff certificate: correlated successful table snapshot completion; connector-supported source/delivery checkpoint proof covering snapshot and preceding live records; controlled producer quiescence and durable source-checkpoint reconciliation; sealed end-offset vector for every expected partition; target commit through that vector; compatible schema/key, empty-table completion and current owner proof. Atomically switch the pointer under the target state locks, then resume capture with preserved positions. Quiescence consumes the approved source-history budget.

Paused REST status, a Kafka high-water mark, an out-of-band notification, a saved source offset or zero lag alone is insufficient. The profile must prove their ordering relation, including late data after a notification. Missing certificate capability keeps publication blocked; no timer or zero-lag fallback is allowed. Persist the certificate so takeover finishes or abandons the same operation idempotently.

Target `reader_pins` bind a reader id to a Mirror's published generation under the pointer and generation locks. An exact retry reuses the pin and cleanup closes an unpinned retired generation to new pins before dropping it. Release requires explicit terminal proof. Pins freeze generation identity. Live application can still change row contents between keyset pages. A reachable complete generation can serve stale rows during replacement.

## 6. Enablement And Mirror Management

From a supported table in Catalog, a User with `metadata:read` on the table's Source and maintainer access with `sources:write` can set **Mirror synchronization** on or off. Metadata resolves the Source and stable table identity, then commits one logical Mirror, a durable Open operation and redacted audit in the management transaction. Repeat or concurrent requests for the same enabled table return the same Mirror and accepted Open operation. Re-enabling a disabled Mirror retains its identity and requests a new Open.

In Catalog, select **Choose table** to browse tables across authorized Sources. Filter by Source or search for a substring of the qualified table name. The CDC data sync module (`mirrors`) in Data access (`data-access`) offers the same picker. Each page contains up to ten visible tables. The synchronization action in a Catalog Object's Overview opens the same table drawer. Review the storage destination, last collected source size and estimated rows, then enable synchronization. The drawer identifies the accepted Open request immediately, including for a writer whose role grants lifecycle changes only. A reader can follow the Mirror from this drawer, including after synchronization has stopped.

Mirror detail shows the first-copy phase beside copy availability. Check the reported prerequisite or Source snapshot window when a table is waiting. Returning restores the waiting table, and returning to the picker restores its filters, page and position. While the runtime scans, byte and percentage observations appear when measured. A completed scan can show 100% while the isolated generation is catching up and Open still awaits publication. The verified publication receipt establishes the first History epoch and makes the generation readable.

The Source owns capture credentials and the snapshot window. Explicitly enabled Mirrors define the desired table scope independently of Data Channels. Source enablement, credentials, profile readiness and proof of runtime authority still gate capture. Admission for a particular Open requires an allocation for that table revision under the applied Source authority. Catalog refresh records discovery. A supported table can be eligible to request enablement while capture is still blocked. The operator can enable a newly qualified table while another table continues delivery from its published copy.

Source-scoped `metadata:read` authorizes Mirror metadata reads and a link from Catalog for callers who can see the table. The CDC data sync module shows desired state, the durable operation journal, a published generation when available and correlated snapshot progress when observed. Freshness stays unknown without an end-to-end measurement. The Mirror fault field remains null until there is durable evidence bound to the Mirror. Deployment verification uses restricted target access to check rows in the published generation and the corresponding committed live entry in `source_mirror_state.live_log`. User-authorized internal row and History reads check the active User's `sources:data_read` Role capability and viewer-or-higher Source Membership against the immutable Mirror binding.

Disable excludes the Mirror from desired scope and records a pending disable operation. A published copy can remain visible. The Mirror detail page shows a confirmed stop after a signed Source stop or a table-specific exclusion under the current owner. The evidence identifies the exact excluded Mirror revision. Reconciliation that keeps capture running for other Mirrors leaves this stop pending when it lacks exclusion evidence for the disabled table. Superseding Source authority retires the confirmation. A later enable can supersede a pending disable. Missing upstream tables remain eligible for disable. Reopening requires a present table of a Source engine with a registered capture path.

Reopening restores the current source rows. Verified continuous table coverage permits a retained resume. A proven interval of missed capture starts a new History epoch and an empty replacement at the qualified partition boundary. The previous published copy remains available while the replacement builds. Snapshot rows carry baseline origin. Unknown coverage requires more evidence. Switching one table preserves other tables' identities and history.

Open the Mirror journal to follow a request across runtime checks. It groups entries by UTC day with the latest three visible. **Requests and receipts** shows the latest observation, continuity check, slot or window wait and available generation identifiers. A superseding enable or disable identifies the preceding request it replaced. If a reopened table still owns the slot through its abandoned scan, wait for the runtime to verify release before starting another copy.

An operator with `sources:write` can retry a blocked check once a published History epoch exists. Each Retry records the result of its own check at the current control revision. An inconclusive result permits another Retry. Later proof for the same interrupted interval can resolve that check and a subsequent outstanding Retry. The Open completes when the retained copy is verified for resume or the replacement is published. An unpublished table can receive prerequisite rechecks directly. Its first Open awaits verified publication throughout.

To remove an incorrect or obsolete Mirror, turn off synchronization and select **Delete Mirror** in Catalog or Mirror detail. Review the Source and table before confirming. A Mirror proven never dispatched or allocated can be removed immediately. For a dispatched Mirror, wait for the matching stop receipt and release of its snapshot reservation and reader pins. A reader pin can refer to a retired generation. Deletion removes the Mirror's copies, change history and registration and records a deletion audit event. The upstream table and shared Source capture remain available. A new enrollment of the same table receives a new Mirror identity and first-copy Open.

### 6.1 Sync Progress

The capture runtime records one latest observation per Mirror and 24 consecutive hourly change buckets. Missing hours are stored and shown as zero. Copy observations carry written, received and total message counts. After a completed scan, the total is the scan row count; before that it may be the catalog estimate. Remaining time is estimated from the last two written counts when both are present. Live observations carry pending Kafka readable-position distance, the last applied change source time, the last target commit time and 24-hour change counts. Pending is not an event count.

Data through is the last applied change source time while pending is positive. When a SQL Server table is caught up, data through is the source CDC log time. Log age uses the source clock. MySQL, Oracle and PostgreSQL do not report data through and do not treat pending zero as caught up. A SQL Server source is stalled when SQL Server Agent is not running or the CDC log has not advanced for 15 minutes. Replica row counts are sampled at most every 10 minutes with a 3-second timeout; a timeout keeps the previous count and time. A failed progress write does not interrupt delivery.

Observations expire after 90 seconds. An expired observation is shown as stale and does not keep a previous data-through time or a stalled classification. Data through is not a row-by-row comparison with the source table. Copy counts can differ from source rows when the source table changes during the copy; publication remains the authority for the readable copy.

### 6.2 Sync Status And Detail

The CDC data sync module opens on Sync status (`/console/mirrors`). `/console/mirrors/inventory` and `/console/mirrors/diagnostics` redirect to Sync status and keep the query string. Connection settings (`/console/mirrors/setup`) remains a `mirrors.list` alias. Mirror detail uses `mirrors.show` (`/console/mirrors/:id`). The module stays in navigation whenever the caller has a listed permission. Site configuration does not hide menus, tabs, columns or drawers.

When no Mirror exists, Sync status shows the four-step guide: connection settings, Source capture login, table selection, and sync status. Each step names the responsible role and the next action. Counts in `GET /mirror-setup/status` cover Sources visible to the caller. After every step is complete, the guide collapses to one line.

Sync status can filter to one Source from the list toolbar below the view tabs. Connection settings selects one Source on the page. The page shows four mutually exclusive lifecycle counts, and a table of Source, status, progress, data through and 24-hour changes. Clicking a lifecycle count filters the table. Needs-attention rows show the cause. Schema, permission, continuity and pending-stop causes also show how long the condition has lasted. A cause filter with counts appears while the table shows all states or Needs attention. When the capture-process heartbeat is missing or stale, Sync status shows that cause and the next step. A Connection settings link appears when the caller can open that view. The page refreshes every 5 seconds while a table is copying and every 15 seconds otherwise, and pauses while the page is hidden.

Confirmed disabled Mirrors are Stopped; pending stop confirmation and actionable table, Source prerequisite, capture-application or snapshot-evidence blockers are Needs attention. A current classified capture fault, including a fault after credentials are applied, is Needs attention with cause `capture_apply`. A fresh SQL Server source stall is Needs attention with cause `source_prerequisite`. Normal admission, snapshot-window, snapshot-slot and resume-check waits remain Copying. Established synchronization without a lifecycle blocker is Synchronizing. A retained published copy still counts as published.

The table uses pages of twelve and case-insensitive search across qualified table, Source name and Mirror ID. Default order is attention, copying, synchronizing, then stopped. Capture faults name the owner, the setup step and the automatic retry.

Mirror detail shows one status line, copy or live progress, the 24-hour hourly change chart, the problem and next step when a problem exists, data preview, the event journal, and collapsed technical identifiers. An idle window still draws all 24 hours and states that there were no changes. Immediate run, postpone and manual recovery appear only when a blocking or pending operation requires them. Direct links and browser Back and Forward preserve the Source filter, other filters, search, page, scroll and focused control. Narrow layouts keep status, progress and data through readable without a separate diagnostics topology.

### 6.3 Connection Settings

Infrastructure administrators configure worker trust, plugins, the credential volume and its read group once. Software administrators use Console permissions for routine account, certificate and table changes on the bound cluster. Saving a confirmed credential change triggers automatic reconciliation. Affected tasks may pause during rotation. Keep old files until the old task has stopped and the new configuration and running tasks are observed. Local file retirement does not revoke an account at the database or a certificate at its issuer. Failed or uncertain changes retain recovery material. The runtime checks publication independently of the worker read path. Installation verification covers every worker.

The first synchronization guide follows site services, Source checks, table selection and publication. Existing installations keep the operations overview and can start another synchronization. The guide checks the selected engine and pinned plugin version on the responding worker. MySQL, SQL Server and Oracle require TLS access to the same brokers for schema history. A Kafka SASL login cannot serve as the history identity. These checks guide setup while existing Catalog registration rules and runtime evidence requirements still apply. A previous publication cannot complete a new request.

Settings writers configure the site Kafka and Connect service at `/console/mirrors/setup`. A draft save stores incomplete settings. **Test and save** runs the current checks and, when they pass, records the site as `configured`. Completing that save is what starts the site service. There is no separate site enable or disable switch. Stopping synchronization is a per-table action. Until the site is configured, table enablement stays blocked and the Console disables those actions with a reason and a settings link, or asks the caller to contact a system administrator. Source maintainers with `sources:write` then select one Source on the same page. The site owns broker and Connect endpoints and transport identities. Each Source owns its capture login, snapshot window and database CA. Connector names and topic prefixes are derived from the Source id. The runtime consumes Kafka changes and manages connectors over the Connect HTTPS API. For MySQL, SQL Server and Oracle, Debezium also reads and writes the schema history topic on the same brokers. A maintainer can copy the currently entered Kafka client certificate, key and key password with its CA to Connect. SASL accounts and saved private material are never copied.

The site CA library holds encrypted, immutable trust bundles for these three runtime connections. Settings readers and writers can inspect the library. Writers import, rename, disable and re-enable bundles. Source maintainers can choose enabled, unexpired bundles on their writable Sources without access to site settings. Usage details and counts include only Sources the caller may maintain. The earliest certificate expiry governs bundle availability. A disabled bundle remains bound to existing connections. TLS verification still applies. The library has independent revisions. Library edits never change a Source, the site setup revision or a running assignment.

Rotation requires importing a distinct bundle and explicitly saving a new selection on each affected connection. A CA-only change retains the client identity and SASL credentials on the same endpoint. A full replacement supplies all required material. The Source database, observers, target and API probe identities have separate trust settings. The deployment owns signing keys and client certificate issuance.

API checks use the current draft. Runtime checks use the saved revision and execute on an allowed instance. Both are read-only against the services. A forbidden Connect root can coexist with a verified TLS connection and a successful plugin query. Cluster agreement remains unknown without both identifiers. A missing named connector is `notApplicable`. A visible topic beginning with the prefix and a dot is `prefixSeen`. When no matching topic is visible, the topic observation is `notApplicable` until that connector exists and `prefixMissing` after it exists. After the named connector exists, the check also reports its task state.

Only Catalog table switches express synchronization intent. Runtime assignment uses online capacity. Registration expiry cannot authorize taking over an existing installation. The runtime verifies the signed installation, source identity, table inventory and broker cluster before owner authorization. Separate fenced evidence gates start, snapshot, publication and recovery. The Console reports pending, offline, blocked and applied state separately. Credential rotation preserves the binding and offsets.

Settings readers inspect the site target and signer metadata. Settings writers configure and test the restricted target and manage independent signer pins. These permissions alone grant no Source visibility. The site administrator and DBA provision the independent services and database prerequisites described in `docs/env.md` §§1.2 and 1.4.

## 7. History Gates

Mirror position is `(mirror_id, history_epoch, commit_seq, entry_seq)` with retained lower and committed upper bounds. Capture lineage and reader target generation are separate metadata.

The management database owns a per-stream history gate containing epoch, retained lower bound and `available|invalidating` status. This is invalidation authority, not a cursor store. Every gap, destructive history break or purge locks the affected gates in sorted order and commits invalidating/new epoch/bounds before touching target history. A durable outbox idempotently completes target invalidation/cleanup; uncertainty leaves the gate closed. Multi-table loss closes every affected gate before replacements become eligible. Physical cleanup cannot bypass this protocol; retention can conservatively invalidate an epoch rather than silently accept a lost cursor.

For confirmed capture history loss, the target records the excluded capture lineages for each affected Mirror in the transaction that resets its history epoch. The fence covers the installed lineage and all generations allocated before the reset. Authority revision changes and later retention resets preserve the exclusion. Existing complete pointers and pins still serve stale rows. Unaffected Mirrors can continue writing, and a distinct capture lineage can write after normal admission and allocation.

Every incremental page checks the management gate and target epoch and bounds. Disagreement denies the read. Only effective live changes are returned. A gap requires explicit recovery.

## 8. Conservative Recovery

Persist bounded transient attempts/next-attempt and jittered backoff within the approved capacity budget. Proven retained positions resume without identity reset; uncertain validity blocks/unknown, not an invented gap. Actual loss invalidates affected gates, allocates a new capture generation and builds an isolated empty replacement through the same writer/publication path. Empty replacement removes vanished rows on switch without visible mark-and-sweep or synthetic deletes. Preserve stale complete generations and pins.

Actual snapshot starts use the live Schedule Timezone/window, one table per Source and deduplicated operation ids. Persist postpone/manual mode. Audited run-now bypasses the window only, never ownership, readiness or resource gates. A timer does not promise to interrupt an uninterruptible scan.

Automatically resume verified unchanged schemas. Automatic add/widen requires explicitly qualified mapping, schema detection and backfill evidence. Unknown DDL, key changes, rename, drop/narrow and TRUNCATE block readiness pending authorization. No text fallback. Row events of any engine do not prove schema-only observation: require a DBA-approved fingerprint path with fresh evidence or block.

Recovery requests are audited against the current Mirror History epoch. The supported actions are retry, run now, postpone and manual.

## 9. Foundation Notifications

Foundation owns `backend/admin/notifications/`: one site Notification Channel with authenticated HTTPS primary and independently reachable fallback route, protected credential references, designated responder, tested delivery, outbox, bounded retries and visible delivery failure. Settings changes and test actions require `settings:write`; read requires `settings:read`. Redact endpoint URLs/credentials and enforce deployment-approved egress destinations, TLS verification and redirect restrictions. No provider ecosystem, user notification center or reuse of workflow Webhooks is implied. Foundation does not import Metadata or Channel.

Metadata emits typed redacted events after committed state transitions: `cdc.prerequisite_blocked`, `cdc.source_pressure`, `cdc.buffer_blocked`, `cdc.read_unavailable`, `cdc.disable_unconfirmed`, `cdc.history_gap`, `cdc.recovery_blocked`, `cdc.generation_published`. A Beat duty checks sync delay, source stall, capture-process loss and sustained attention every minute. Data delay over 15 minutes is `cdc.sync_lag` at warning. A SQL Server CDC log idle over 15 minutes or a stopped Agent is `cdc.source_stall` at critical. A capture process offline over 5 minutes is `cdc.runtime_offline` at critical. Sync failure or Needs attention lasting over 5 minutes is `cdc.sync_attention` at warning. Include event id, scope/profile ids, owner/control/generation/epoch, observation Instant, expected/observed safe evidence, severity, pending/blocked state, responder and immediate action. Exclude rows, keys, source SQL, connection strings, secrets and raw connector exceptions. Publication means observed committed target pointer. Deduplicate by fault episode/type/scope, notify once when the episode starts and once when it recovers, and do not notify polling ticks. An unconfigured notification channel still leaves the Console problem visible.

A freshness measurement requires timestamped Source, delivery and target observations within the approved staleness limit. The management-independent safety alarm remains a separate deployment obligation.

## 10. Engine Capture Contracts

A Source engine can be mirrored when `backend/metadata/capture/engines.py` registers it. Registration needs a pinned capture profile, a Debezium envelope decoder, topic naming, a publication hand-off checkpoint confirmer and replacement baseline keys, all passing the shared conformance suite. Management code asks only whether a table is mirror-eligible and whether a Source holds the capture credential under consideration. It never names an engine. Registration is a contract of this repository, not qualification of any database version or topology. The registered engines are PostgreSQL, MySQL, SQL Server and Oracle.

Everything downstream of the decoder is engine-neutral: the `Record` contract, the single transactional target writer, generations, publication and History. A profile pins one explicit, DBA-approved scope, observes prerequisites through the capture identity and never creates publications, CDC instances, supplemental logging, signal tables or grants. A prerequisite that cannot be observed is unknown and blocks. An observed failure for one table blocks only that table's Open.

The Console **Capture Precheck** uses these observation queries and does not construct a pinned profile. It groups them into connection and catalog scope, capture account, server and change log, and table capture. Comparisons that need a pinned value, including the exact server version and `minimum_retention_seconds`, stay unjudged and return the observed value. An unreadable fact is fail, and its action names the missing grant. A fact skipped because an earlier fact failed is blocked. The precheck does not admit capture.

| Engine | Source log position | Prerequisites a profile observes | Data collection id |
| --- | --- | --- | --- |
| PostgreSQL | WAL position and replication slot | Logical replication, slot, publication, replica identity and table read rights | `schema.table` |
| MySQL | Binlog file and position, plus the GTID set in GTID lineage mode, bound to the pinned server UUID | Row binlog with full row image, retention, replication privileges and keys | `database.table` |
| SQL Server | Commit and change LSN of the CDC log | Database CDC enabled, one capture instance per table covering every live column, agent running, cleanup retention and read rights | `database.schema.table` |
| Oracle | SCN and commit SCN of the mined redo, bounded by the flushed SCN | ARCHIVELOG mode, supplemental logging, archived redo retention, mining privileges and read rights | `pdb.schema.table` |

Every engine proves publication hand-off with a durable source checkpoint in a dedicated Kafka partition separate from data and notification partitions, bound to the connector name and topic prefix. The checkpoint carries the engine's log position and a witness that orders it after the previous checkpoint. The producer exclusion proves a source position at or beyond the witness. The signed evidence gateway (`/v1/capture/*`) is deployed outside this repository. This repository defines and validates the evidence. Missing or contradictory evidence keeps capture blocked, and no timer or lag estimate substitutes for it.

The delivery manifest `native_types` use the mirror target type vocabulary (`bigint`, `integer`, `smallint`, `boolean`, `text`, `uuid`, `date`, `bytea`, `jsonb`, `timestamp`, `timestamptz`). The deployer maps each engine's native column types into that vocabulary when generating the manifest. Temporal values of nanosecond precision are admitted only when exactly representable in microseconds. Any unmapped or lossy type blocks the table. MySQL and Oracle names are carried verbatim; Oracle identifiers are upper case.

Metadata registration, Connector Spec, introspection and type seeds for each engine remain prerequisites owned by `docs/business-metadata.md`; they are not created by capture.

## 11. Non-Goals

- Every intermediate source event, cross-table source transaction preservation, universal freshness/throughput/outage guarantees or automatic history sacrifice.
- Parallel production sink backends, per-table/row/column ACL machinery, mirror MCP tools or vendor configuration authoring.
- Data Channel consumption and workflow replay, Source-detail mirror tabs, notification provider ecosystems or runtime supervision by Beat.
