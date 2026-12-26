# refraq API Contracts: Platform Settings

## 1. Purpose

This document defines the Platform Settings API that presents **System Parameter**s.

The `settings` module in Platform management (`platform`) opens at `/console/settings`. `/console/settings/notification-channel` is an alias for the same list action, not a separate module or API path.

Transport rules match `docs/api-contracts-auth.md` §2.

Related: `docs/business-system-parameters.md`, `docs/adr/0028-system-parameters.md`, `docs/business-management-console.md` §5.

## 2. Concepts

- **System Parameter**: a named, site-wide key that an operator can decide from the business (`docs/business-system-parameters.md` §2.1). The stored row is what the catalog returns. Product seed occupy writes a missing row and never overwrites an operator value.
- **`source`**: `seed` until an operator writes the key, then `user`. Reset returns `source` to `seed`. Writing a value that equals the seed still makes `source` `user`.
- **Reset**: writes the seed back. It does not delete the row. The Console disables per-key reset when `source` is `seed`. `POST /settings/reset` of a seed key still records a change.
- Secrets and bootstrap credentials are never returned.

## 3. Shared Response Shape

```json
{
  "parameters": [
    {
      "key": "admin_session_ttl_hours",
      "value": 12,
      "seed": 12,
      "source": "seed",
      "constraint": { "type": "integer", "minimum": 1, "maximum": 168 },
      "group": "session",
      "operator_action_required": false,
      "label_key": "settings.parameter.admin_session_ttl_hours.label",
      "help_key": "settings.parameter.admin_session_ttl_hours.help",
      "apply_note_key": "settings.parameter.admin_session_ttl_hours.apply",
      "updated_at": "2026-08-17T09:00:00Z",
      "updated_by_user_id": null,
      "updated_by_account": null
    }
  ]
}
```

| Field | Notes |
| --- | --- |
| `key` | Stable identifier |
| `value` | Stored value. Not rewritten on read. May sit outside the current constraint; the Console flags that from `constraint` |
| `seed` | Product default restored by reset |
| `source` | `seed` or `user` |
| `constraint` | JSON Schema fragment under a closed profile: only `type`, `minimum`, `maximum`, `enum`, `pattern`, `maxLength`. `title` and `description` are unused. Type lives here; there is no top-level `value_type` |
| `group` | Parameter group within the Platform Settings panel (`session`, `jobs`, `schedules`, `query`, `entity_access`, `entity`, `data_channel`), not a Console workspace |
| `operator_action_required` | Whether apply needs an action outside this page |
| `label_key` / `help_key` / `apply_note_key` | i18n keys; the panel does not hard-code English |
| `updated_at` | Change Instant |
| `updated_by_user_id` / `updated_by_account` | Acting User; null for product occupy |

Items are ordered by group (`session`, `jobs`, `schedules`, `query`, `entity_access`, `entity`, `data_channel`) then `key`. A string parameter uses `"type": "string"` and `enum`. An integer parameter uses `"type": "integer"` and optional `minimum` / `maximum`.

### Registered keys

| Key | Seed | Constraint | Operator action | Applies |
| --- | --- | --- | --- | --- |
| `admin_session_ttl_hours` | 12 | integer 1–168 | No | New **Session**s only. Absolute deadline from creation; requests do not extend it |
| `admin_session_idle_minutes` | 30 | integer 5–120 | No | New **Session**s only. Idle window from the last authenticated request, capped by the absolute deadline |
| `sso_pending_ttl_days` | 7 | integer 1–30 | No | New pending federated identities only |
| `job_lost_detection_sec` | 60 | integer 15–3600 | No | Widen live; tighten waits `max(5, previous/3)` s before the reaper cutoff shrinks. The hidden system reaper **Scheduled Task** interval is derived from this value |
| `schedule_timezone` | `UTC` | string enum of current IANA ids; a historical alias is not a member and is not rewritten | No | The write realigns `next_run_at` for enabled cron **Scheduled Task**s before the response and stores that zone on the commitment. Beat sync repeats the realign and is a no-op when commitments already match. Interval schedules are unchanged. A Job already running keeps going. Paused cron rows wait until they are enabled |
| `query_timeout_sec` | 30 | integer 5–3600 | No | Next Controlled Query, Catalog Sample, and Metadata MCP `run_sql` |
| `query_max_rows` | 1000 | integer 100–10000 | No | Next Controlled Query / Metadata MCP `run_sql` `max_rows` and Catalog Sample `offset + limit` |
| `entity_query_timeout_sec` | 30 | integer 5–300 | No | Entity MCP `run_sql` statement timeout, in seconds. Group `entity`. Does not replace `query_timeout_sec`. The `/mcp/entity` proxy wait is 305 seconds |
| `entity_large_query_timeout_sec` | 1800 | 5–86400 | No | Execution seconds at submission. Group `entity` |
| `entity_large_query_file_gib` | 10 | 1–10000 | No | Compressed file GiB at reservation. Group `entity` |
| `entity_large_query_total_gib` | 100 | 1–100000 | No | Site GiB including reservations. Group `entity` |
| `entity_large_query_retention_min` | 60 | 1–1440 | No | Result lifetime in minutes at publication. Group `entity` |
| `entity_download_url_ttl_sec` | 900 | 30–900 | No | Maximum URL lifetime in seconds at issuance. Group `entity` |
| `entity_query_max_rows` | 1000 | integer 100–10000 | No | Entity MCP `run_sql` row cap. Omitted `max_rows` uses this value; a supplied value is clamped to 1 through this cap. Group `entity`. Does not replace `query_max_rows` |
| `inbound_request_max_bytes` | 2097152 | integer 65536–16777216 | No | Group `data_channel`. Applies when the next public hook starts reading its request body. An upload in progress keeps its original limit |

## 4. `GET /settings`

Purpose: read the catalog of System Parameters.

- Permission: `settings:read`

### Response: `200`

Shape in §3.

### Errors

| Status | Condition |
| --- | --- |
| `401` | No valid authentication (Session or User PAT) |
| `403` | Missing `settings:read` |
| `503` | Store read failed or a stored row is unreadable (`SYSTEM_PARAMETER_READ_FAILED`) |

## 5. `PATCH /settings`

Purpose: write one or more keys.

- Permission: `settings:write`

### Request

```json
{
  "values": {
    "admin_session_ttl_hours": 12
  }
}
```

Rules:

- `values` is a map of registered key → JSON scalar (integer, number, string, or bool)
- Unknown keys are rejected
- Each value must satisfy the key's declared constraint (type and bounds)
- Unknown fields on the request object are rejected (schema extra forbid)
- Empty `values` is rejected
- Validation is all-or-nothing: one invalid key writes nothing
- Changing `admin_session_ttl_hours` or `admin_session_idle_minutes` affects **only sessions created after** the patch. Each session keeps the absolute deadline and idle window copied at creation
- A write that equals the seed still sets `source` to `user`

### Response: `200`

Updated catalog shape (§3).

### Errors

| Status | Problem Code | Condition |
| --- | --- | --- |
| `401` | `AUTH_UNAUTHENTICATED` | No valid authentication (Session or User PAT) |
| `403` | `AUTH_FORBIDDEN` | Missing `settings:write` |
| `422` | `REQUEST_INVALID` | Empty `values`, unknown fields, or a value that is not a JSON scalar (object, array) |
| `422` | `SYSTEM_PARAMETER_INVALID` | Unknown key, wrong JSON type for the declared constraint, or value outside the constraint |

## 6. `POST /settings/reset`

Purpose: restore seed default for one, several, or all keys.

- Permission: `settings:write`

### Request

```json
{
  "keys": ["admin_session_ttl_hours"]
}
```

Rules:

- Omit `keys`, or send an empty list, to reset every registered key
- Unknown keys are rejected
- Reset writes the seed, sets `source` to `seed`, and keeps the row (previous value and change Instant are updated)
- Reset of a key that already equals the seed still records a change and keeps `source` `seed`
- The Console disables per-key reset when `source` is `seed`; this endpoint still records that change if called

### Response: `200`

Updated catalog shape (§3).

### Errors

| Status | Problem Code | Condition |
| --- | --- | --- |
| `401` | `AUTH_UNAUTHENTICATED` | No valid authentication (Session or User PAT) |
| `403` | `AUTH_FORBIDDEN` | Missing `settings:write` |
| `422` | `REQUEST_INVALID` | Unknown fields on the request object |
| `422` | `SYSTEM_PARAMETER_INVALID` | Unknown key |

## 7. Retired surfaces

- A top-level PATCH body `{ "admin_session_ttl_hours": 12 }` (no `values` wrapper) is `REQUEST_INVALID`
- `DELETE /settings/override` is not a route (`HTTP_NOT_FOUND`)
- `job_worker_concurrency`, `beat_sync_every_sec`, `beat_max_interval_sec`, `reaper_interval_sec`, `catalog_fail_safe_threshold` — retired from the set (`docs/business-system-parameters.md` §5.2). A PATCH naming any of them is an unknown key

## 8. Non-Goals (this slice)

- An environment baseline or in-process overlay beside the store
- Exposing or mutating secrets / initial admin credentials
- Bulk session revoke when TTL shortens
- Runtime-defined keys or an admin UI to create a key
- Choice, text, bool, or secret parameter keys (intended shapes live in `docs/adr/0028-system-parameters.md`)
