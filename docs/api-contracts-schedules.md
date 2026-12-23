# refraq API Contracts: Scheduled Tasks

## 1. Purpose

Contracts for operator management of domain **Scheduled Task** definitions (the schedule layer) and firing them.

Business rules: `docs/business-scheduled-tasks.md` (platform Scheduled Task), `docs/business-metadata.md` §4.2 (Metadata structure facade onto schedules — not schedule ownership by Source) and §6.1 (Source access), and `docs/business-data-channel.md` §7.2 (Data Channel publish sync).
Auth requires a Session or User PAT. Reads require `jobs:read` and mutations require `jobs:run`. Without read access, creation and updates return only `schedule.id` and run-now returns only `job.id` with unchanged success statuses.
Instants: [`docs/conventions-time.md`](conventions-time.md) (UTC `Z` on the wire).
HTTP protocol failures: [`docs/conventions-errors.md`](conventions-errors.md).

Create is domain-facade (`POST /sources/{id}/schedules`) plus the database Source create-time seed and a mutating Source update (missing product-default schedule kinds). `channel_run` rows are created only by Data Channel publish sync; there is no HTTP create for them. Platform list/get/patch/delete do not create rows and do not accept Celery `task_name` or `owner_ref`. Mechanism responses do not invent Source shape; the Metadata facade adds `work_kind` / `target` for Source and site rows, and the Data Channel projection adds them for `channel_run` rows.

## 2. Public shape

```json
{
  "id": "sched_01HZX",
  "key": "structure:src_mes_prod:sched_01HZX",
  "name": "structure · mes-prod",
  "enabled": true,
  "work_kind": "structure",
  "target": {
    "source_id": "src_mes_prod",
    "source_key": "mes-prod"
  },
  "interval_seconds": null,
  "cron": "0 2 * * *",
  "running_timeout_sec": null,
  "start_at": null,
  "deletable": true,
  "last_run_at": "2026-08-13T10:00:00Z",
  "next_run_at": "2026-08-14T02:00:00Z",
  "recent_jobs": [
    {
      "id": "job_01HZX",
      "status": "succeeded",
      "is_delayed_recovery": true,
      "scheduled_for": "2026-08-13T02:00:00Z",
      "created_at": "2026-08-13T10:00:00Z",
      "started_at": "2026-08-13T10:00:01Z",
      "finished_at": "2026-08-13T10:05:00Z",
      "error_code": null
    }
  ],
  "created_at": "2026-08-13T10:00:00Z",
  "updated_at": "2026-08-13T10:00:00Z"
}
```

Rules:

- Public fields never include `task_name`, `args_json`, `kwargs_json`, `hidden`, `locked`, `undeletable`, `store_only`, `owner_ref`, or `commitment_timezone`. `deletable` is the inverse of `undeletable`.
- `work_kind` is the closed catalog of domain work (`structure` \| `join_detection` \| `catalog_embed` \| `entity_embed` \| `channel_run`), filled by the owning domain projection. Store-only rows return `work_kind` / `target` null. `catalog_embed` and `entity_embed` return `target` null. The `entity_embed` row's `key` is `entity_embed:site`. Its seeded cron is `0 3 * * *`, evaluated in `schedule_timezone` (the parameter seed is UTC).
- `target` is facade projection of the work target (Source id/key for `structure` and `join_detection`), **not** proof that the schedule is owned by Source. `target.source_key` is present when the facade can resolve the Source; after Source hard-delete, matching schedules are withdrawn by `owner_ref` so orphans should not remain on product paths.
- `channel_run` `target` is `{ "channel_id", "channel_name", "node_id", "node_name" }`: the **Data Channel** and the Scheduled node in its current published version. `channel_name` and `node_name` are presentation and are `null` when they do not resolve. A `channel_run` row returns `deletable: false` and `running_timeout_sec: null`, and its key is `channel_run:{channel_id}`.

`channel_run` example:

```json
{
  "id": "sched_01J2K",
  "key": "channel_run:chn_01HZX",
  "name": "channel_run · Material master · Hourly",
  "enabled": true,
  "work_kind": "channel_run",
  "target": {
    "channel_id": "chn_01HZX",
    "channel_name": "Material master",
    "node_id": "nd_hourly",
    "node_name": "Hourly"
  },
  "interval_seconds": null,
  "cron": "0 * * * *",
  "running_timeout_sec": null,
  "start_at": null,
  "deletable": false,
  "last_run_at": "2026-10-09T08:00:00Z",
  "next_run_at": "2026-10-09T09:00:00Z",
  "recent_jobs": [],
  "created_at": "2026-10-01T02:00:00Z",
  "updated_at": "2026-10-08T09:30:00Z"
}
```
- Cadence is exactly one of `interval_seconds` (an integer from 1 through 252460800, 2922 days) or five-field `cron`. Cron wall clock is the `schedule_timezone` **System Parameter**, not a field of the row. Interval schedules ignore it.
- `running_timeout_sec` is the optional **Running Time Limit** (positive int seconds, at most 252460800). Null / omit / seed = no control. Mint copies it onto the Job. PATCH of this field does not rewrite in-flight Jobs.
- `start_at` is the optional **Schedule Start** Instant. Null = start immediately. Interval with `start_at` fires on the grid `start_at + k * interval_seconds` (k ≥ 0); interval without it counts from the previous mint. Cron with `start_at` never fires before the first minute at or after `start_at`. A past `start_at` stays stored as the anchor and is returned as written.
- `last_run_at` is the Instant cursor of the last **consumed due** mint (actual Clock Instant, not planned time, actual execution start, or success); creation initializes it to now. Operator run-now does not change it. Valid uniqueness repair uses the original Job `created_at`. It is not Console "Last run".
- `next_run_at` is one stored, recoverable commitment Instant, not historical slot debt. Null when `enabled=false`. Due is `enabled` and `next_run_at <= now`. GET returns the stored value; it is not computed on read. Enabled cron consumes only the matching valid delivered due identity, even after delay or downtime, then advances directly to the next legal slot strictly after the processing Clock sampled after acquiring the schedule row lock. It does not backfill intervening slots. Replaced/future/already-consumed deliveries do not mint or move cursors; pause/resume and definition/timezone changes can replace the commitment (`docs/business-scheduled-tasks.md`).
- `recent_jobs` is an observation join to the latest 20 Jobs with `trigger_kind=schedule` and `trigger_ref` = this schedule id (any status), ordered by `created_at` oldest first, so the last element is the last run. Empty array when none. Not cached on the schedule row. List endpoints load it for the whole page in one query.
- Each `recent_jobs` item contains `id`, `status`, required Boolean `is_delayed_recovery`, required nullable Instant `scheduled_for`, nullable `created_at`, `started_at`, `finished_at`, and nullable `error_code`. The recovery flag and original due identity are projected from the Job, not inferred from status or timestamp differences. Actual mint and successful claim times remain distinct; queued and cancelled-before-claim Jobs have null start. The flag follows `docs/api-contracts-jobs.md` (+60s enabled-cron mint threshold; historical false is not evidence of no delay).
- Several schedules of each kind may target one Source. Keys `structure:{source_id}:{schedule_id}` and `join_detection:{source_id}:{schedule_id}` are Metadata facade naming conventions (unique per row), not a schedule-table Source FK.

## 3. Endpoints

| Method | Path | Permission | Purpose |
| --- | --- | --- | --- |
| `POST` | `/sources/{id}/schedules` | `jobs:run` | Insert a Source-targeted schedule (`work_kind=structure` or `join_detection`) |
| `GET` | `/sources/{id}/schedules` | `jobs:read` | List schedules whose target is this Source (both work kinds; **Offset Page**) |
| `GET` | `/schedules` | `jobs:read` | Platform list (default excludes `hidden`; tests may pass `?hidden=true`; **Offset Page**), filtered by Source access stamp |
| `POST` | `/schedules/cron-preview` | `jobs:run` | Next 5 cron fires from now (not before an optional `start_at`). Read-only; no row write and no audit |
| `GET` | `/schedules/{id}` | `jobs:read` | Get by id (hidden rows visible for debug) |
| `PATCH` | `/schedules/{id}` | `jobs:run` | Partial update: `enabled`, cadence, `start_at`, `name`, `running_timeout_sec` |
| `DELETE` | `/schedules/{id}` | `jobs:run` | Delete definition; unfinished Jobs for this schedule immediately cancelled |
| `POST` | `/schedules/{id}/run` | `jobs:run` | Mint a Job now (does not move `last_run_at` / `next_run_at`) |
| `GET` | `/schedules/{id}/jobs` | `jobs:read` | Jobs this schedule minted — see `docs/api-contracts-jobs.md` |

There is no `PUT/GET/DELETE /sources/{id}/schedule` (singular replace).

A Source-bound Scheduled Task carries an opaque access stamp. It is not a response field, not a Source foreign key, and distinct from `owner_ref`. A null stamp keeps the Role rule (`jobs:read` on the route). `GET /schedules` and the Source facade list include a stamped row when the caller holds `jobs:read` on that Source, and include null-stamp rows. The page and `total` count that set.

`GET /schedules/{id}` and `GET /schedules/{id}/jobs` of a stamped row the caller cannot `jobs:read` are `404` `SCHEDULE_NOT_FOUND`, whether the caller has no level or has a level without the key. `PATCH`, `DELETE`, and `POST /schedules/{id}/run` of a stamped row with no level are `404` `SCHEDULE_NOT_FOUND`. The same three with a level and without `jobs:run` are `403` `AUTH_FORBIDDEN`.

The Source facade requires `jobs:read` for GET and `jobs:run` for POST. No Source level returns `404 SOURCE_NOT_FOUND`. An insufficient level returns `403 AUTH_FORBIDDEN`. Cron preview requires only the Role permission `jobs:run`.

### `POST /sources/{id}/schedules` body

```json
{
  "kind": "structure",
  "cron": "0 2 * * *",
  "interval_seconds": null,
  "running_timeout_sec": null,
  "start_at": null,
  "enabled": true,
  "name": null
}
```

Rules:

- `kind` must be `structure` or `join_detection`.
- Exactly one of `cron` or `interval_seconds`.
- `running_timeout_sec` omit or null = no control. A present non-positive value, or a value above 252460800 seconds, is rejected (`SCHEDULE_RUNNING_TIMEOUT_INVALID`).
- `start_at` omit or null = start immediately. A value more than 252460800 seconds after now is rejected (`SCHEDULE_START_AT_INVALID`). A past value is accepted as the anchor.
- Unknown fields on the request object are rejected (`422` `REQUEST_INVALID`). `schedule_timezone` is not a field of this body.
- Path `{id}` is the Source on the **facade** route; the facade validates a database Source with access, writes a unique key, sets Celery kwargs (`source_id`, `schedule_id`) and opaque `owner_ref` internally. The schedule table does not gain a Source FK.
- Always insert: `201`. Cursor `last_run_at=now`; `next_run_at` = next legal slot after now and not before `start_at` (or null if created disabled).
- Response `{ "schedule": { … } }` with `source_key` filled.

### `POST /schedules/cron-preview`

Read-only. Does not write a row and does not record an audit event. Permission `jobs:run`.

```json
{ "cron": "0 2 * * *", "start_at": null }
```

`start_at` is optional. Unknown fields are rejected (`422` `REQUEST_INVALID`).

`200`:

```json
{
  "cron_timezone": "UTC",
  "next_run_ats": [
    "2026-08-14T02:00:00Z",
    "2026-08-15T02:00:00Z",
    "2026-08-16T02:00:00Z",
    "2026-08-17T02:00:00Z",
    "2026-08-18T02:00:00Z"
  ]
}
```

`cron_timezone` is the current **Schedule Timezone**. `next_run_ats` holds the next 5 legal fires strictly after now and not before the first minute at or after `start_at`, computed in that zone and serialized as UTC Instants. An invalid expression, or one with no fire within 8 years of that bound, is `SCHEDULE_CADENCE_INVALID`. A `start_at` beyond the 8-year horizon is `SCHEDULE_START_AT_INVALID`. A blank or whitespace `cron` is the same code with detail `cron is required`. Preview checks the expression only; it does not apply the write rule that exactly one of `cron` or `interval_seconds` is required.

### `POST /schedules/{id}/run`

Empty body. `202` `{ "job": { … } }` (Job shape). `trigger_kind=schedule`, `trigger_ref` = schedule id, `created_by_user_id` = operator, `scheduled_for` null. Disabled schedules are allowed. Locked schedules → `SCHEDULE_SYSTEM_IMMUTABLE`; `channel_run` rows are locked, so running a Data Channel now uses `POST /channels/{id}/runs` (`docs/api-contracts-data-channel.md`). Always mints a Job — Source busy / disabled is not a schedule HTTP conflict. Does not update `last_run_at` / `next_run_at`. The site `catalog_embed` and `entity_embed` schedules use this same route.

### `PATCH /schedules/{id}` body

Any subset of `enabled`, `name`, `cron`, `interval_seconds`, `start_at`, `running_timeout_sec`. Present `start_at` null clears the anchor (start immediately); omission leaves the stored value; a value beyond the 8-year horizon is rejected (`SCHEDULE_START_AT_INVALID`). Setting `cron` clears `interval_seconds` and vice versa. Sending both non-null is rejected. Unknown fields on the request object are rejected (`422` `REQUEST_INVALID`); `schedule_timezone` is one such field. Present `running_timeout_sec` null clears to no-control; omission leaves the stored value; a present non-positive value, or a value above 252460800 seconds, is rejected. Empty or whitespace `name` restores that work kind's default: `structure · {source_key}`, `join_detection · {source_key}`, or `catalog embed` for the site schedule. Locked rows, including every `channel_run` row, are rejected with `SCHEDULE_SYSTEM_IMMUTABLE`; their cadence, start, and enabled state come from Data Channel publish and activation.

- `enabled=false` → `next_run_at` null immediately; already queued/running Jobs keep running.
- `enabled=true` → recompute `next_run_at` from now (no pause catch-up), still honoring the stored `start_at`.
- Cadence or `start_at` change → rewrite `next_run_at` immediately (while enabled) using the current **Schedule Timezone** and the resulting `start_at`, and store that zone as `commitment_timezone`; do not cancel already-minted Jobs. A cadence change without `start_at` keeps the stored anchor.

### `GET /schedules`

**Offset Page** (newest first: `created_at DESC`, `id DESC`). Query params: `limit` (default **50**, max **200**), `offset` (default **0**), `hidden` (default `false`; `true` includes hidden rows for tests / debug). Hidden system rows include the stuck-Job reaper, entity access-log retention, entity access-log hourly rollup (`entity_access_hourly_rollup`, 300 seconds, `store_only`), channel run-record retention (`channel_run_record_retention`, hourly, `store_only`), entity change-log retention (`entity_change_log_retention`, 86400 seconds, `store_only`), inbound rejection retention, inbound dedup retention, service-event purge, call-usage purge, and entity volume snapshot (`system:entity-volume-snapshot`, 86400 seconds, `store_only`). The volume row estimates live physical tables from the entity owner pool. A failed run keeps `last_run_at` and retries with bounded backoff instead of advancing a full day. The entity change-log row is not the channel duty Change Log cleanup. They are not created through this API.

Response: `{ "items": […], "total": N, "limit": L, "offset": O, "cron_timezone": "UTC" }`. `total` is the filtered set. `cron_timezone` is the effective **Schedule Timezone** System Parameter, the same value on every page.

### `GET /sources/{id}/schedules`

Same **Offset Page** envelope, including `cron_timezone`, defaults, max, and ordering. Scoped to schedules whose `owner_ref` is this Source (all work kinds). Missing Source → `SOURCE_NOT_FOUND`. Empty page is `200` with `items: []` (allowed after the operator deletes the last schedule; a newly created database Source has the product-default seeds).

### `DELETE`

`204` empty body. Unfinished Jobs for this schedule are immediately cancelled (queued also revoked). Historical Jobs remain. An undeletable row, including every `channel_run` row, is `SCHEDULE_UNDELETABLE`.

## 4. Errors

| code | When |
| --- | --- |
| `SCHEDULE_NOT_FOUND` | No Scheduled Task for this id, or a stamped row the caller cannot `jobs:read` on GET. PATCH, DELETE, and run-now use this code when the caller has no level |
| `AUTH_FORBIDDEN` | Missing the operation permission, or insufficient Source level for facade access, mutation or run-now |
| `SCHEDULE_SYSTEM_IMMUTABLE` | PATCH or run-now of a locked row |
| `SCHEDULE_UNDELETABLE` | DELETE of an undeletable row |
| `SCHEDULE_CADENCE_INVALID` | Neither or both cadence fields; invalid cron (out-of-range value, step less than 1, reversed `a-b`, non-numeric); no fire within 8 years; day-of-month and day-of-week both restricted; non-positive interval; interval above 252460800 seconds; blank or whitespace cron on preview |
| `SCHEDULE_RUNNING_TIMEOUT_INVALID` | Present `running_timeout_sec` is not a positive integer, or is above 252460800 seconds |
| `SCHEDULE_START_AT_INVALID` | Present `start_at` is more than 252460800 seconds after now |
| `SCHEDULE_KIND_INVALID` | POST `kind` is not in the closed catalog |
| `JOB_INPUT_INVALID` | A Source-targeted schedule requires a database Source with access |
| `SOURCE_NOT_FOUND` | Facade path Source missing, or present and the caller has no level. Source delete withdraws Source-targeted schedules by `owner_ref` so orphans should not remain. |
| `REQUEST_INVALID` | Unknown fields on `POST /sources/{id}/schedules`, `PATCH /schedules/{id}`, or `POST /schedules/cron-preview` |

`JOB_ALREADY_ACTIVE` and `JOB_SOURCE_DISABLED` are Job execution / domain errors, not schedule mint HTTP codes. `channel_run` Jobs take no execution lock and never end with `JOB_ALREADY_ACTIVE`.

## 5. Console

- Schedules (`schedules`, `/console/schedules`) in Monitoring & jobs (`operations`, list permission `jobs:read`): platform-wide domain schedules, including site `catalog_embed` and `entity_embed`; edit cadence / enabled; delete when `deletable`; run-now; related Jobs. No hidden rows. No global create. The list identity column is the raw work kind. The platform list appends the Source key in that same cell (`{work_kind} · {source_key}`, or `source_id` when the key is absent). `catalog_embed` shows only `catalog_embed`. `channel_run` shows `channel_run · {channel_name} · {node_name}`, falling back to ids. The Source-specific schedule page shows only the work kind. The Enabled column displays the value and does not change it. Editable rows change `enabled` on the create/edit form. `channel_run` rows offer no edit, delete, or run-now action; related Jobs stay available. A custom name appears on a second line only when it differs from the work-kind default (`structure · {source_key}`, `join_detection · {source_key}`, or `catalog embed`). The list does not show the schedule id.
- The Source-specific schedule page (`/console/sources/:id/schedules`) is `schedules.show`, not `sources.show`. It requires `jobs:read` on that Source and adds toolbar create with `jobs:run` to the global list’s row actions (edit, delete, run-now, related Jobs). The Enabled column displays the value; create and edit change it. Console delete asks for confirmation; HTTP `DELETE` remains immediate.
- Related Jobs use the same visible Delayed recovery badge and single Time column as global Jobs: labeled Created and Started lines, "Not started" for null start, no created-time fallback or extra planned-time column. The recent-runs tooltip supports hover and keyboard focus and shows Delayed recovery only for true, original scheduled time, actual creation/start times, finish time, and execution duration (absent before start). Details show those times separately. All use Display Timezone and shared Job presentation (`docs/business-jobs.md` §3).
- Do not label `last_run_at` as Last run; the list shows a Recent runs strip from `recent_jobs` for observation (one bar per Job, colored by status, height by duration, hover for details, click opens related Jobs) and `next_run_at` for commitment. Disabled → paused (not “unknown next”).
- Create/edit may set optional **Running Time Limit**. Empty = no control. No schedule-list timezone column. The next-run column header names the **Display Timezone** once (the browser zone when the preference is null). Cell text and recent-run times do not repeat the zone. Job detail may show the minted Running Time Limit snapshot when non-null.
- The create/edit form chooses clock cadence or a fixed interval. Clock cadence is a builder (every N minutes, every N hours, daily, weekly, monthly) plus an advanced raw cron field. Switching frequency keeps the time, weekdays, day of month, and step already chosen; the expression sent is that visible builder state. A new schedule defaults to daily 02:00 for every work kind. The field description names the **Schedule Timezone**; the expression does not embed it. Fixed interval is a positive integer and a unit (seconds, minutes, hours, days), stored as `interval_seconds` and counted from the previous run, or from the start time when one is set. Clock cadence is aligned to the clock.
- The form has one optional start time field below the cadence fields, for both cadences. Empty means start immediately; there is no separate toggle. The picker reads and writes wall time in the **Schedule Timezone** and its description names that zone; the form sends a UTC Instant, and sends `start_at: null` when the field is cleared. The schedule list shows a "starts at" hint while `start_at` is in the future.
- On clock cadence the form calls `POST /schedules/cron-preview` and shows a friendly sentence that includes the Schedule Timezone, plus the next 5 fires formatted in the **Display Timezone**. The preview title names the Display Timezone even when it equals the Schedule Timezone. A paused schedule notes that those fires apply once the schedule is enabled. Save stays disabled until that preview succeeds. While the preview is waiting or in flight, the save button is loading. A 400 shows on the cron field. A network failure or 5xx shows a preview failure with retry and still blocks save. Fixed interval is not previewed; the form requires an integer of at least 1 whose stored seconds do not exceed 252460800 (2922 days). The running time limit field uses that same ceiling. Clock preview passes the form's `start_at`. Console create and PATCH always send the cadence fields (`cron`, `interval_seconds`, and `start_at`), so the stored next commitment matches a preview taken from now.

## 6. Non-Goals

- Global `POST /schedules` create
- Operator-supplied Celery `task_name` or product-writable `owner_ref`
- MCP schedule tools
- Historical slot backfill / RRule; recovery of one valid stored commitment is supported
- Schedule end time (`end_at`)
- PUT replace of “the” schedule per Source or per work kind
- A create facade for `channel_run` rows
