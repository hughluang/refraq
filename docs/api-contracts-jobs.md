# refraq API Contracts: Jobs

## 1. Purpose

Contracts for observing platform **Jobs** (list/get/logs/cancel) and presenting trigger fields. Structure and join-detection Jobs are minted only via **Scheduled Task** (`docs/api-contracts-schedules.md`).

Business rules: `docs/business-jobs.md` (platform Job) and `docs/business-metadata.md` §4.2 (structure and join detection via schedules).
Auth: Session or User PAT. Permissions: `jobs:read` unless noted.
Instants: [`docs/conventions-time.md`](conventions-time.md) (UTC `Z` on the wire).
HTTP protocol failures: [`docs/conventions-errors.md`](conventions-errors.md). Job `error_code` / `error_message` remain resource fields on a successful GET, not Problem Details.
List envelopes: [`docs/conventions-pagination.md`](conventions-pagination.md).

## 2. Job Shape

```json
{
  "id": "job_01HZX",
  "kind": "structure",
  "status": "queued",
  "input": {
    "source_id": "src_mes_prod"
  },
  "summary": "structure · mes-prod",
  "result": null,
  "trigger_kind": "schedule",
  "trigger_ref": "sched_01HZX",
  "trigger_actor_name": null,
  "trigger_schedule_name": "structure · mes-prod",
  "scheduled_for": "2026-08-05T02:00:00Z",
  "is_delayed_recovery": false,
  "running_timeout_sec": null,
  "created_by_user_id": null,
  "created_at": "2026-08-05T02:00:00Z",
  "started_at": null,
  "finished_at": null,
  "error_code": null,
  "error_message": null,
  "log_updated_at": "2026-08-05T02:00:00Z"
}
```

Status: `queued` | `running` | `succeeded` | `failed` | `cancelled`.

Rules:

- **Job** is a durable asynchronous execution record. It is not owned by Source.
- Public Job fields are lifecycle + `kind` + generic **`input`** + observation fields **`summary`**, **`trigger_kind`**, **`trigger_ref`**, and nullable generic **`result`**.
- **`summary`** is a human-readable snapshot written at enqueue (structure: `structure · {source_key}`; join detection: `join_detection · {source_key}`). It is not a Source foreign key and must not be confused with the **Source** entity. Do not overwrite it with outcome.
- **`result`** is kind-interpreted structured outcome, written only when the Job reaches **succeeded**. Failed and cancelled Jobs leave `result` `null` (never `{}`). Platform list/get do not interpret the document. Structure envelope:

```json
{
  "schema": "structure.diff.v1",
  "class": "breaking",
  "counts": {
    "objects_added": 0,
    "objects_removed": 1,
    "columns_added": 0,
    "columns_removed": 1,
    "type_changed": 0,
    "pk_changed": 0,
    "nullable_tightened": 0,
    "nullable_widened": 0,
    "comments_or_defaults": 0
  },
  "structure_diff_id": "sdiff_01"
}
```

`class` is `breaking` | `non_breaking` | `unchanged`. Full locators live on the **Structure Diff** (`docs/api-contracts-metadata.md`), not in `result`. Join-detection envelope:

```json
{
  "schema": "join_detection.v1",
  "objects_eligible": 12,
  "objects_parsed": 10,
  "objects_parse_failed": 1,
  "joins_upserted": 4,
  "joins_deleted_stale": 0,
  "joins_skipped_unresolved": 2,
  "joins_skipped_unresolved_alias": 0,
  "joins_skipped_unresolved_external": 1,
  "joins_skipped_unresolved_object": 1,
  "joins_skipped_unresolved_column": 0,
  "joins_skipped_protected": 1,
  "joins_skipped_rejected": 0
}
```

`joins_upserted` is the number of join rows this Job actually inserted (equal to **Join Change** create events this Job appended). It may be less than the count of directed pairs that were absent from the join-graph baseline after load when another writer inserted the same pair before this Job's persist; those no-op persists are not counted in `joins_skipped_protected` or `joins_skipped_rejected`. `joins_skipped_protected` / `joins_skipped_rejected` count only pairs that already had a row on that baseline. `joins_skipped_unresolved` is the sum of the four attribution counters (`alias` = derived-table/CTE qualifier not expanded, or an equi-join whose columns cannot be attributed to a base table; `external` = catalog/database segment outside this Source; `object` = table/view not in catalog; `column` = object present but column missing). A same-column self-join is not an edge and is not counted as unresolved.
`catalog_embed` success envelope: `{ "schema": "catalog_embed.v1", "outcome", "reason", "objects", "columns", "objects_written", "columns_written", "objects_failed", "columns_failed", "objects_skipped", "columns_skipped", "objects_attempted", "columns_attempted", "generation", "failure_reasons", "orphans_deleted" }`. `outcome` is `completed` or `skipped`. `reason` is null on a completed sweep and a short token on a skip (`no_service`, `closed`, `already_active`, `aborted`, `generation_changed`). `objects` / `columns` equal the written counts. `failure_reasons` is `{ "message", "count" }` per distinct embed error (empty when none). A skipped success does not set the Catalog index ready bit.

`entity_embed` success envelope: `{ "schema": "entity_embed.v1", "outcome", "reason", "written", "failed", "attempted", "generation" }`. `outcome` is `completed` or `skipped`. `reason` is null on a completed sweep and a short token on a skip (`no_service`, `closed`, `already_active`, `aborted`, `generation_changed`). A completed sweep with `failed` greater than zero is the gap after the Entity index is already ready; it does not clear that ready bit. A skipped success does not set the Entity ready bit. An initial sweep that still has a failed current target ends `failed` with `result` null and does not set ready.

Other kinds keep `result` null.
- **`trigger_kind`** / **`trigger_ref`** describe how the Job was started (`user` | `schedule` | `mcp` | `system` | `inbound`, plus optional id). Structure, join-detection, `catalog_embed`, and `entity_embed` minting is `schedule` with `trigger_ref` = Scheduled Task id. An accepted **Inbound Trigger** call is `inbound` with `trigger_ref` the path. Run-now sets **`created_by_user_id`** to the acting User. Coexist with that field. A `channel_run` Job may be deleted by that Data Channel's keeping settings after the run is terminal. A cancelled run stays. Other kinds are not deleted by those settings (`docs/business-data-channel.md` §6.9).
- **`scheduled_for`** is a required nullable Instant: the original due identity consumed for an automatic fire, preserved on delayed recovery; null for operator run-now. Due mint is idempotent on `(trigger_ref, scheduled_for)` when non-null.
- **`is_delayed_recovery`** is a required Boolean on every Job list/get and schedule-related Job response. It is persisted, default false, and true only for a new enabled-cron mint with `now >= due_at + 60 seconds`, where Clock is sampled after acquiring the schedule row lock (UTC Instant difference). +59s is false; +60s is true. This is creation provenance, not execution outcome, lateness grace, or timeout. Interval, run-now, and disabled/deleted cancelled mints are false. Late claim alone does not set it. Subsequent lifecycle writes and duplicate consumption preserve the original value; historical false is not proof of no historical delay. Clients do not infer or backfill it from timestamps.
- **`created_at`**, **`started_at`**, and **`finished_at`** record actual mint, successful `queued → running` execution claim, and terminal times. `started_at` is nullable and remains null for queued or cancelled-before-claim Jobs; failure/cancellation after claim preserves it. Failed claims, duplicate delivery, and uniqueness repair do not rewrite existing timestamps. Claim time represents platform execution ownership, not necessarily the first business operation. Duration uses actual start, never `scheduled_for`, `created_at`, or schedule `last_run_at`, and is absent before start.
- **`running_timeout_sec`** is the minted **Running Time Limit** snapshot (nullable positive seconds). Null = the reaper does not mark `JOB_RUNNING_TIMEOUT`. Copied from the **Scheduled Task** at mint; not a live read. Job lists do not add a column; Job detail may show it when non-null.
- **`trigger_actor_name`** is presentation-only: when `trigger_kind` is `user` and `trigger_ref` resolves to a known User, it is that User's `display_name`; otherwise `null`.
- **`trigger_schedule_name`** is presentation-only: when `trigger_kind` is `schedule` and `trigger_ref` resolves to a known Scheduled Task, it is that schedule's `name`. Otherwise `null` (deleted schedule). Not an identity field — **`trigger_ref`** remains authoritative. Console Triggered-by uses this in the same column as `trigger_actor_name` (missing name falls back to `trigger_ref`).
- Operator-visible run log lives on the Job row as **`log_body`** (newline-separated lines). List/get Job shapes do **not** include full `log_body`; use `GET /jobs/{id}/logs`. Optional **`log_updated_at`** may appear on JobOut.
- No universal `source_id` columns on Job; domain ids appear inside `input` when the kind requires them.
- Slice A `kind=structure` and `kind=join_detection` for `kind=database` Sources: `input` includes `source_id` only. Workers load reachability from the Source.
- Entering execution requires a `queued → running` claim. Broker redelivery of a non-queued Job must not re-run domain work.
- **`JOB_WORKER_LOST`**: occupancy stale (worker gone). The stale window is the `job_lost_detection_sec` **System Parameter**. **`JOB_RUNNING_TIMEOUT`**: still occupied, the Job snapshot `running_timeout_sec` is set, and elapsed `started_at` exceeds that snapshot. Distinct codes; both leave status `failed`. Cooperative: the worker process is not killed; the structure runner does not apply a catalog snapshot after the stamp. Lost-detection SLA assumes Beat is alive; if Beat is down, occupancy reaping stops — API alone does not clear a false `RUNNING`.

## 3. Endpoints

| Method | Path | Permission | Purpose |
| --- | --- | --- | --- |
| `GET` | `/jobs` | `jobs:read` | Platform list (`status`, `kind`, **Offset Page**), filtered by Source access stamp |
| `GET` | `/jobs/{id}` | `jobs:read` | Get Job by id |
| `GET` | `/jobs/{id}/logs` | `jobs:read` | Get Job `log_body` (`{ job_id, body, updated_at }`) |
| `POST` | `/jobs/{id}/cancel` | `jobs:run`, or `channel:write` when `kind` is `channel_run` | Cancel if not terminal. A running Job is killed by its worker supervisor. A queued Job is revoked without `terminate` |
| `GET` | `/schedules/{id}/jobs` | `jobs:read` | Jobs this schedule minted (`trigger_kind=schedule` and `trigger_ref=id`; **Offset Page**) |

Structure and join-detection minting is `POST /schedules/{id}/run` (`docs/api-contracts-schedules.md`). There is no `POST /sources/{id}/jobs` and no `GET /sources/{id}/jobs`.

A Source-bound Job carries an opaque access stamp. The stamp is not a response field, not a Source foreign key, and distinct from `owner_ref`. `GET /jobs` includes a stamped Job when the caller holds `jobs:read` on that Source, and includes every Job whose stamp is null. The page and `total` count that set. An empty Source set still returns null-stamp Jobs. `GET /jobs/{id}`, `GET /jobs/{id}/logs`, and `POST /jobs/{id}/cancel` answer `404` `JOB_NOT_FOUND` when the stamp is outside the applicable set (`jobs:read` for reads and `jobs:run` for cancellation), the same as a missing id. A null stamp keeps the Role rule, including `channel:write` cancel of a `channel_run` Job. `GET /schedules/{id}/jobs` uses the schedule's visibility (`docs/api-contracts-schedules.md`) and then lists that schedule's Jobs.

Cancellation without `jobs:read` returns only `{"job":{"id":"..."}}`. The channel exception requires a nonempty string `input.channel_id` on a `channel_run`.

### `GET /jobs`

Platform-wide **Offset Page** (newest first: `created_at DESC`, `id DESC`). Query params: `status`, `kind`, `limit` (default **50**, max **200**), `offset` (default **0**).

Response: `{ "items": […], "total": N, "limit": L, "offset": O }`. `total` is the filtered set.

### `GET /schedules/{id}/jobs`

Jobs whose trigger points at this Scheduled Task (`trigger_kind=schedule` and `trigger_ref=id`). Same **Offset Page** envelope, defaults, max, and ordering as `GET /jobs`. Query params: `status`, `kind`, `limit`, `offset`. Missing schedule → `SCHEDULE_NOT_FOUND`. Historical user/mcp Jobs are not included.

### `GET /jobs/{id}/logs`

Returns `{ "job_id", "body", "updated_at" }` where `body` is the full multiline log text (empty string if none).

## 4. Errors

| code | When |
| --- | --- |
| `JOB_SOURCE_DISABLED` | Structure or join-detection Job found the Source not usable when executing |
| `JOB_SECRET_MISSING` | No usable Source secret when required (structure collect, or join-detection same-catalog defense) |
| `JOB_INPUT_INVALID` | Kind/input failed domain validation (including missing Source `engine`/`access`) |
| `JOB_NOT_FOUND` | Unknown id, or a Source stamp outside the applicable read or cancellation set, on get, logs, and cancel |
| `JOB_NOT_CANCELLABLE` | Job already terminal |
| `JOB_ALREADY_ACTIVE` | Runner could not take the **Kind execution lock** (`structure:{source_id}`, `join_detection:{source_id}`, or per-Entity `entity_table:{entity_id}`). Not a schedule mint / HTTP conflict. A contested site-wide `catalog_embed` or `entity_embed` lock ends that Job `succeeded` with `outcome=skipped` instead |
| `JOB_WORKER_LOST` | Occupancy stale; worker gone |
| `JOB_RUNNING_TIMEOUT` | Job snapshot `running_timeout_sec` is set and elapsed while still occupied |
| `JOB_COLLECT_FAILED` | Connector collect aborted; catalog unchanged |
| `JOB_ENDPOINT_FAILED` | Connector could not open the live endpoint, or the declared catalog scope (`schema` / `owner`) does not exist on that endpoint |
| `JOB_EXECUTION_FAILED` | Runner aborted unexpectedly (including catalog persist). Job is terminalized so occupancy does not keep a false `RUNNING` |
| `SCHEDULE_NOT_FOUND` | `GET /schedules/{id}/jobs` or run-now on a missing schedule |
| `SCHEDULE_SYSTEM_IMMUTABLE` | run-now on a locked schedule |

Stable aliases of older draft codes (`INGESTION_*`) must not be reintroduced in new clients.

### Kind execution lock

After claim, a structure or join-detection Job tries a Metadata **Kind execution lock** for `(kind, source_id)` (`structure:{source_id}` or `join_detection:{source_id}`). Failure ends this Job `failed` with `JOB_ALREADY_ACTIVE` and a run-log line naming kind and Source. The lock covers the whole runner (collect/parse through persist), not only the persist window. Authority is the lock, not the Job table and not Celery. Cross-kind runs on the same Source may overlap. The **Scheduled Task** always mints; lock contention is never a schedule mint skip or HTTP 409.

`entity_reconcile` and `entity_table_drop` take the same per-**Business Entity** lock (`entity_table:{entity_id}`), not a per-kind lock, so publish create and drop cannot run concurrently against one Entity's tables. Enqueue HTTP is idempotent and returns the in-flight Job; lock contention at execution still uses `JOB_ALREADY_ACTIVE`. Envelopes: `docs/api-contracts-entity.md`.

## 5. Slice Notes

- Slice A: `kind=structure` and `kind=join_detection`, minted by Source-targeted schedules for database Sources.
- `kind=catalog_embed` is minted by the site embed schedule, not by Model Service code that inserts a Job row.
- `kind=entity_embed` is minted by the site schedule `entity_embed:site`, not by `POST /jobs` and not by a Model Service insert of a Job row.
- Later slices/domains may add kinds; unknown kind → `400` with stable code.
- Console: the Jobs module (`jobs`, `/console/jobs`) in Monitoring & jobs (`operations`) requires `jobs:read`. Job lists omit a `result` column. Job detail may show **Job result** as uninterpreted JSON and does not unpack `class` or link to **Structure Diff**. Triggered-by is one column. Global and schedule-related Job lists show Delayed recovery only for true, independently of status, and one Time column with labeled Created and Started lines; null start is "Not started". Details separately display Scheduled, Created, Started, and Finished, with a placeholder for null scheduled time. Use Display Timezone, keyboard/hover badge explanation, and shared `jobs.*` copy; no extra planned-time column, created-time fallback for start, recovery filter, or sort (`docs/business-jobs.md` §3).

## 5a. Job Facets (`GET /jobs/facets`)

Purpose: return status and 24-hour counts of platform **Jobs** cropped by the caller's Source Access Stamp (`jobs:read`).

- Query: optional `kind` filter.
- Response `200`: `{ "queued": number, "running": number, "succeeded_24h": number, "failed_24h": number, "by_kind": { "<kind>": number } }`.

## 6. Non-Goals

- Global `POST /jobs` create
- Promoting `source_id` to universal Job fields
- Promoting structure `class` onto Job list or detail chrome
- Streaming log push (SSE/WebSocket); Console polls `GET /jobs/{id}/logs`
- Source-scoped Job HTTP
