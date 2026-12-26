# refraq Business Rules: Jobs

## 1. Scope

This document defines the platform **Job** mechanism: a durable asynchronous execution record with an observable lifecycle. It is not a Metadata business object and not owned by **Source**.

Related boundaries:

- Terminology: `docs/glossary.md`.
- HTTP: `docs/api-contracts-jobs.md`.
- **Scheduled Task** (the schedule that mints domain Jobs): `docs/business-scheduled-tasks.md`.
- Metadata **structure** / join-detection kinds, Source facade, **Kind execution lock**, and **Structure Diff**: `docs/business-metadata.md`.
- Data Channel runs: `docs/business-data-channel.md`.

## 2. Object Model

Platform durable asynchronous execution. Each product domain interprets `kind` and `input` for its own tasks. Metadata structure collection is one Job `kind`, not the definition of Job.

| Field | Notes |
| --- | --- |
| id | Job id |
| kind | Discriminator; domains add values (`structure` \| `join_detection` \| `catalog_embed` \| `entity_embed` \| `entity_reconcile` \| `entity_table_drop` \| `entity_access_views` \| `channel_run` \| …) |
| status | `queued` \| `running` \| `succeeded` \| `failed` \| `cancelled` |
| input | Generic object; domain interprets per `kind` |
| result | Nullable generic JSON; platform does not interpret. Written only on successful terminal. Other kinds stay `null` (not `{}`) |
| summary | Human-readable enqueue snapshot of the work target; not a domain foreign key |
| trigger | `trigger_kind` / `trigger_ref` — how the Job was started |
| trigger presentation | `trigger_actor_name` (User display name) and `trigger_schedule_name` (**Scheduled Task** name); not identity |
| scheduled_for | Original due Instant consumed for an automatic fire, preserved on delayed recovery; null for operator run-now. Idempotency key with `trigger_ref` when not null |
| is_delayed_recovery | Persisted Boolean creation provenance; true only for a new enabled-cron mint at least 60 seconds after its original due Instant. Default false; independent of execution status |
| created_at / started_at / finished_at | Actual mint / successful execution claim / terminal Instants. `started_at` is null before claim, including cancellation before claim |
| running_timeout_sec | Minted **Running Time Limit** snapshot (nullable positive seconds). Null = reaper does not mark `JOB_RUNNING_TIMEOUT`. Not a live read of the schedule |
| created_by | User id (null when Beat fires; set when an operator run-now fires the schedule) |
| timestamps / error summary / log | Operational visibility |

Rules:

- Job is **not** owned by Source. Do not treat `source_id` as a universal Job column — it lives in `input` when required.
- Structure and join-detection **Jobs** are minted only by a **Scheduled Task** (due tick or operator run-now). There is no Source HTTP enqueue and no MCP enqueue in this phase. This phase also has no MCP Job observe (`get_job`, list, logs, or cancel). Platform-wide observe uses `GET /jobs` and `GET /jobs/{id}` / `.../logs` / cancel. Related Jobs for a schedule: `GET /schedules/{id}/jobs`. There is no global `POST /jobs` create.
- `catalog_embed` **Jobs** are minted only by the site **Scheduled Task** (due tick or run-now), including run-now started from Model Service HTTP. Rules: `docs/business-model-services.md`.
- `entity_large_query` Jobs originate in Entity MCP. Public input contains only `query_id`. The Entity registry holds encrypted SQL until publication or cleanup. Admission controls site concurrency. The supervised child publishes the verified file manifest and successful Job state together. The admission sweep reclaims expired results and files left by failed or cancelled Jobs. See `docs/api-contracts-entity-mcp.md` §9.3.
- `entity_embed` **Jobs** are minted only by the site **Scheduled Task** `entity_embed:site` (due tick or run-now), including run-now started from Model Service HTTP. Not by `POST /jobs`. Rules: `docs/business-entity.md`. Result envelope: `docs/api-contracts-jobs.md`.
- `entity_reconcile` and `entity_table_drop` **Jobs** are minted by Entity HTTP (`trigger_kind=user`), not by a **Scheduled Task**. `entity_reconcile` is the Publish create Job. `input` for `entity_reconcile` is `{ "entity_version_id", "dictionary_bindings" }`, where `dictionary_bindings` maps each dictionary attribute name to `{ "dictionary_id", "codes", "deprecated" }` captured at acceptance, or `{}` when the version has no dictionary attribute. `input` for `entity_table_drop` is `{ "entity_version_id" }`. They share one execution lock keyed per **Business Entity** (`entity_table:{entity_id}`), not per kind and not per version, so publish and drop cannot run concurrently against one Entity's tables. A runner that cannot take the lock ends that Job `failed` with `JOB_ALREADY_ACTIVE`. Enqueue is idempotent: an in-flight Job for that version is returned rather than duplicated. HTTP: `docs/api-contracts-entity.md`. Rules: `docs/business-entity.md`.
- `entity_access_views` **Jobs** regenerate one Business Entity's **Profile View**s for its head and current policy revision (`docs/business-entity-access.md` §11). Access management writes mint them with `trigger_kind=user`; an Entity Data API request whose combination has no view mints one with `trigger_kind=system`. `input` is `{ "entity_id", "policy_revision" }`. They take the same per-Entity lock `entity_table:{entity_id}`. Startup reconciliation, Entity MCP and historical reads also request regeneration. Enqueue is idempotent per Entity. Each run compiles the revision at execution and records a successor if the required coverage changed during execution. The Job row is the durable delivery request. Platform admission sends it after commit without a concurrency cap. The 60-second admission sweep picks up unsent Jobs and retries queued handoffs older than 30 seconds, using the same Job id. This requires Beat, the worker and the broker. A failed handoff is logged and keeps the Job queued. Only the execution claim starts work.
- `channel_run` **Jobs** are **Channel Run**s of a **Data Channel**, minted by a manual run (`trigger_kind=user`), by a synced Data Channel **Scheduled Task** (`schedule`), by platform-event and change-arrival dispatch (`system`), or by an accepted call to an **Inbound Trigger** (`inbound`, with `trigger_ref` the path). `input` is `{ "channel_id", "target", "ignore_checkpoints" }` plus optional `stop_at_node_id`; an inbound run also carries `request`. The runner resolves the published version at start. When `stop_at_node_id` is set, the run executes that node's ancestor closure, including the node. They take no platform execution lock (`JOB_ALREADY_ACTIVE` never applies); per-channel `concurrency="forbid"` skips overlapping runs as `succeeded` (`outcome="skipped"`), while cross-channel concurrency is bounded by platform admission (`REFRAQ_CHANNEL_MAX_CONCURRENT_RUNS` / `REFRAQ_CHANNEL_INTERACTIVE_RESERVE`), parking excess root runs as `queued` until a running slot finishes. `subchannel` child runs execute inline inside the parent worker and do not consume a root admission slot. The channel's keeping settings may delete a `channel_run` Job and its run record after the run is terminal. A cancelled run stays. The hourly purge of old run records still leaves Jobs. Success envelope: `channel_run.v1`. Rules: `docs/business-data-channel.md`. HTTP: `docs/api-contracts-data-channel.md`.
- Success `result` envelopes follow the existing kind pattern (`structure.diff.v1`, `join_detection.v1`, `catalog_embed.v1`, `entity_embed.v1`): `entity_reconcile.v1`, `entity_table_drop.v1`, and `entity_access_views.v1` (`policy_revision`, `views_created`, `views_dropped`, `combinations`, `subjects_over_limit`). The `entity_embed.v1` fields are in `docs/api-contracts-jobs.md`. `result` is written only on a successful terminal. Failures leave `result` null and carry `error_code` / `error_message`.
- Log append atomically adds one line and updates the log timestamp. A concurrent log write preserves claims, cancellation, terminal status and results.
- Entering execution requires a `queued → running` claim (CAS). A successful claim records the actual Clock Instant as `started_at`, meaning platform execution ownership, not necessarily the first business operation. Queued Jobs and Jobs cancelled before claim retain null `started_at`; failure or cancellation after claim preserves it. Broker redelivery of a non-queued Job must not re-run domain work; unsuccessful claims and duplicate schedule consumption do not rewrite timestamps.
- Keep three times distinct: `scheduled_for` is the original due identity, `created_at` is actual mint (the Clock Instant sampled after acquiring the schedule row lock for scheduled work), and `started_at` is actual execution claim. Never backdate mint to due or substitute creation/last-run time for start. Execution duration runs from `started_at` to `finished_at` (or now while running), excludes schedule delay and queue wait, and is absent before start.
- `is_delayed_recovery` is set only at a new enabled-cron mint when `now >= due_at + 60 seconds`, with Clock sampled after acquiring the schedule row lock and comparing UTC Instants. +59s is false and +60s is true; 60 seconds is a minute-granularity classification, not a grace period or execution/queue timeout. Interval recovery, run-now, and paused/deleted cancelled mints remain false. Late claim of a normally created Job does not change the flag. Saving, claim, success, failure, cancellation, and uniqueness conflict preserve the original value. Historical rows default to false without inferred backfill: false does not prove that historical work was never late. The flag is not a generic manual backfill or failure-retry classification.
- An unexpected runner abort (the Celery task raises) must terminalize the Job `failed` with `JOB_EXECUTION_FAILED`. Occupancy renews every still-`running` claim for a living worker identity; leaving the row `running` after the task is gone keeps a false `RUNNING` until that worker process dies.
- **Occupancy** (Job primitive; shares Beat with schedules only because the platform has one periodic clock): the worker renews declarations on its running Jobs; a system Scheduled Task marks stale occupancy `JOB_WORKER_LOST`. The stale window is the `job_lost_detection_sec` **System Parameter** (seed 60). Widening is live; tightening waits one old renew interval (`max(5, previous/3)` s) before the reaper cutoff shrinks. Lost-detection SLA assumes Beat is alive: if Beat is down, occupancy reaping stops; bringing up the API alone does not clear a false `RUNNING`. On worker start, abandon leftover running claims for this worker identity immediately (no freshness filter) as `JOB_WORKER_LOST` — not a global reap; a same-identity restart must not treat the previous attempt as still running.
- **Running Time Limit** is defined on the **Scheduled Task**, not as a Job or env primitive. Mint copies `running_timeout_sec` onto the Job. The same system reaper marks a still-occupied run `JOB_RUNNING_TIMEOUT` when that snapshot is not null and `started_at` is older than the snapshot. Null snapshot: skip. Cooperative CAS `running → failed`; not process kill. The structure runner treats a `failed` Job as stop and does not apply a catalog snapshot or persist a **Structure Diff** after that stamp. Collect already in flight may finish after a `failed` stamp. A running Job marked `cancelled` is killed by the worker supervisor; in-flight collect does not finish, and writes that already committed stay. PATCH of the schedule field does not rewrite in-flight Jobs.
- **Kind execution lock** / Source usability are Metadata execution rules on structure and join-detection Jobs, not Job-table ownership by Source and not schedule mint gates.
- Jobs are durable records; queue transport is Redis-backed via Celery.
- Observing Jobs uses public Job fields only. Kind-specific outcome fields stay inside **Job result** (and on domain records such as **Structure Diff**), not as public Job attributes.
- Job lists do not include **Job result** as a column. Job detail may present it as the uninterpreted JSON document and does not unpack kind-specific keys into Job chrome.
- Console Triggered-by is one column: User → display name; schedule → `trigger_schedule_name` (fallback `trigger_ref`). Do not put schedule name into `trigger_actor_name`.
- Observation, including results, logs, facets and related Scheduled Tasks, requires `jobs:read`. Execution, cancellation and editable schedule changes require `jobs:run`. A channel author with `channel:write` can also cancel a channel run. Entity publishers without Job read access track version status and alignment.

## 3. Console

- The Jobs module (`jobs`, `/console/jobs`) follows Schedules in Monitoring & jobs (`operations`). The global Job list, logs, and details require `jobs:read`.
- Global Job lists, schedule-related Job lists, and Channel Run lists show a visible **Delayed recovery** badge beside Job information only when `is_delayed_recovery=true`, independently of status (including queued, failed, and cancelled). Badge explanation is keyboard-focusable as well as hoverable: "This job was created to recover a delayed scheduled trigger. See job details for the scheduled and actual start times." Do not expose commitment internals or speculate about Beat downtime versus worker backlog.
- Lists use one Time column with separate labeled Created and Started lines, not a second time column or a planned-time column. Null start shows "Not started", never creation time as a fallback. Keep status and actions accessible at narrow widths. Job and Channel Run details show Scheduled, Created, Started, and Finished separately, with a placeholder for null scheduled time. A recent-runs tooltip shows the same recovery label, these times, and execution duration; it is accessible by mouse and keyboard.
- Format Instants in the User **Display Timezone**, not Schedule Timezone. Preserve existing list ordering by creation time and id; no recovery filter, sort, metric, or edit switch. Shared `jobs.*` locale keys provide the badge and time labels.
- Structure minting lives on **Scheduled Task**. The Source-specific schedule page (`schedules.show`, `/console/sources/:id/schedules`) creates schedules and can edit (including enabled), delete, run-now, and open related Jobs; `schedules.list` (`/console/schedules`) is the platform-wide list with the same management actions and no global create. Both lists display enabled and do not change it there. Not on the global Jobs page and not as Source “Run structure”.

## 4. Non-Goals

- Treating Job as a Metadata domain entity or placing the Jobs module in Data access
- Global `POST /jobs` as the only create path
- Promoting domain foreign keys onto universal Job fields
- A `schedules:*` permission key (schedule management shares `jobs:run`)
- Source-scoped Job list HTTP (`GET /sources/{id}/jobs`)
