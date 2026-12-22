# refraq API Contracts: Entity Monitoring & Access Logs

## 1. Purpose

Defines the HTTP contracts for the **Entity Monitoring** endpoints (`backend/entity/routers/monitoring.py`) and the **Entity Access Log** evidence endpoints.

Related boundaries:

- `docs/business-entity-monitoring.md` defines the health rules, rolling windows and Console navigation.
- `docs/business-entity-access.md` defines the retained log records.

## 2. Authentication And Permissions

Monitoring and access logs use the general `api` resource. Sessions and User PATs follow the same Permission checks. Delegated access requires an `api` token and a delegable Permission (`docs/business-oauth-delegation.md`).

- The three monitoring reads require at least one of `entity:read`, `entity:access_manage`, `entity:access_manage_assigned`, `entity:access_log_read` or `entity:data_read`.
- Both access log reads require `entity:access_log_read` and otherwise return `403 AUTH_FORBIDDEN`. This Permission is not delegable.

### 2.1 Shared Parameters And Results

The three monitoring reads and the access log list accept `window` values `1h` (default), `24h` and `7d`. The Console resolves invalid URL values to the default before calling the API. An unsupported value sent directly to HTTP returns `422 REQUEST_INVALID`. Each rolling interval includes its lower bound. Explicit log bounds follow section 6.

Both lists accept `limit` from 1 to 200 (default 50) and a nonnegative `offset` (default 0). They return `items`, `total` before pagination, `limit` and `offset`.

Consumer rows include `actor_key`, `user_id`, `user_label`, `pat_id`, `credential_kind`, `calls`, `errors`, `rows_read` and `anonymized`. Without `entity:access_log_read`, user and token IDs are null, keys and labels are anonymous and `anonymized` is true.

## 3. `GET /entities/monitoring`

The fleet accepts `window`, `limit`, `offset` and optional filters.

| Filter | Accepted values and behavior |
| --- | --- |
| `pillar` | `service`, `freshness`, `volume`, `structure`, `quality` or `lineage`. By itself it excludes healthy readings for that pillar. |
| `status` | `healthy`, `attention`, `unhealthy` or `unknown`. Applies to the selected pillar or, without a pillar, the overall status. |
| `domain_id`, `tag` | Business Domain ID and tag ID |

The `200` response applies the filters and page to `items` and the filters to `total`. Fleet statistics and consumers cover the full visible set. The process may reuse an assessment for up to 15 seconds.

| Result | Fields |
| --- | --- |
| Scope and health | `window`, `visible_total`, `healthy_count`, `attention_count`, `unhealthy_count`, `unknown_count`, `slo_attainment` |
| Serving | `serving_count`, `not_serving_count`, `publish_failed_count`, `views_pending_count` |
| Readiness | `entity_db_ready`, `entity_mcp_status`, `entity_mcp_inconsistent`, `entity_mcp_probe_target`, `entity_index_ready`, `entity_index_written`, `entity_index_failed`, `entity_index_rebuild_owed` |
| Traffic | `api_read_count`, `api_write_count`, `mcp_call_count`, `channel_io_count`, `error_count`, `service_errors`, `caller_rejects`, `access_pending_rejects`, `p95_duration_ms` |
| `pillar_summary` | One row per `pillar` with `healthy_count`, `attention_count`, `unhealthy_count` and `unknown_count` |
| `items` | Each row has `entity_id`, `name`, `table_name`, `domain_id`, `overall_status`, `pillars`, `request_count`, `error_count`, `service_errors`, `caller_rejects` and `p95_duration_ms` |
| `consumers` | Up to ten consumer rows ranked by calls |

At fleet and Entity scope, `error_count` equals `service_errors + caller_rejects`. Each `p95_duration_ms` reports the exact discrete P95 of non-null durations in scope or null when none exist.

## 4. `GET /entities/monitoring/{entity_id}`

Accepts `window`. A missing or invisible Entity returns `404 ENTITY_NOT_FOUND`. The `200` response includes `window`, the same fields as one fleet item and the collections below.

The `pillars` object maps pillar names to readings with `pillar`, `status`, `sli_value`, `sli_unit`, `reason_code`, `detail` and optional `evidence`. Service uses the service-error ratio. Its `detail.errors` equals `detail.service_errors` and excludes caller rejects. Freshness uses the latest qualifying retained write even when `detail.last_write_at` precedes the window. Access log evidence supplies `kind = "access_logs"` and applicable filters. The Console supplies the current window when opening the evidence.

| Collection | Contents |
| --- | --- |
| `by_surface` | `surface`, `calls`, `errors`, `service_errors`, `caller_rejects`. Errors include both classes. |
| `top_codes` | Up to ten rows with `code`, `count` and `classification` (`service` or `caller`) |
| `series` | `ts` at the UTC hour start, `calls` and `errors` for windowed records in that hour. Only hours with activity appear. |
| `volume_history` | `day`, `row_estimate`, `exact` |
| `lineage` | `kind` (`channel_write`, `channel_read` or `entity_ref`), `target_id`, `name`, `inaccessible`, `schedule_interval_seconds` |
| `consumers` | Up to ten consumer rows ranked by calls |
| `index_advice` | `field`, `op`, `pattern`, `calls` from the latest 500 retained query samples independently of `window` |

## 5. `GET /entities/monitoring/mcp`

Accepts `window`. The `200` response includes `window`, `status`, `reasons`, `probe_status`, `probe_target`, `prom_up`, `inconsistent`, `loop_lag_seconds` and `tools_list_ttl_ms`.

The **Call Usage Ledger** supplies `total_calls`, `error_calls`, `service_errors`, `caller_rejects`, `p95_ms` and `sql_run_count` (calls to `run_sql`). Tool health uses the service-error rate. `error_calls` includes both classes.

| Collection | Contents |
| --- | --- |
| `tools` | `tool`, `calls`, `errors`, `service_errors`, `caller_rejects`, `error_rate`, `service_error_rate`, `caller_reject_rate`, `p95_ms`, `top_codes` |
| `rejections` | Rows with `code`, `count` and `classification`, as in each tool's `top_codes` |
| `clients` | Up to 20 ledger consumer rows with `rows_read` set to zero |
| `entities` | Up to ten visible Entities ranked by SQL access records, with `entity_id`, `name`, `table_name`, `calls` and `errors` |
| `sql_digests` | Up to 20 rows with `sql_sha256`, `statement_summary`, `calls`, `errors` and `avg_duration_ms`. The summary is null without `entity:access_log_read`. |

Both SQL collections count only visible Entity Access Log records with `verb = 'sql'`. Only records with a digest contribute to `sql_digests`. A tool call can touch multiple Entities, so the rankings and digest counts can differ from ledger calls.

## 6. `GET /entities/access-logs`

Requires `entity:access_log_read`. The list accepts the shared pagination parameters and the following filters.

- `window`: `"1h"` (default) | `"24h"` | `"7d"`. When `since` and `until` are both omitted, rows older than the window are excluded. When either `since` or `until` is present, `window` is ignored and the explicit interval is used (an omitted end stays open).
- `since`, `until`: optional inclusive Instants
- `entity_id`: optional string
- `outcome`: optional `"ok"` | `"error"` | exact outcome code
- `verb`: optional `"schema"` | `"dictionary-codes"` | `"get"` | `"query"` | `"create"` | `"create-many"` | `"update"` | `"delete"` | `"update-where"` | `"delete-where"` | `"upsert"` | `"resolve"` | `"sql"` | `"preview"` | `"channel-read"` | `"channel-write"` | `"read"` | `"write"`. Any other value is `422 REQUEST_INVALID`
- `user_id`: optional string
- `pat_id`: optional User PAT id or Delegated Access Token id, not the Bearer secret
- `request_id`: optional string

The `200` response contains a page of access logs sorted by descending `created_at` and then descending `id`. Each item has `id`, `created_at`, `entity_id`, `entity_name`, `table_name`, `verb`, `outcome_code`, `duration_ms`, `row_count`, `user_id`, `user_label`, `pat_id`, `request_id` and `view_name`.

## 7. `GET /entities/access-logs/{log_id}`

Requires `entity:access_log_read`. Returns `404 ENTITY_ACCESS_LOG_NOT_FOUND` if missing.
The `200` response adds `effective_grant_ids`, `narrowing`, `policy_revision`, `preview_subject_user_id`, `sql_sha256` and `statement_summary` to the list item. The lookup uses the log ID alone.

## 8. Non-Goals

These endpoints provide read-only observations. Health thresholds, retention settings and access policy changes are outside this contract.

## 9. References

- `docs/business-entity-monitoring.md`
- `docs/business-entity-access.md`
- `docs/api-contracts-entity-mcp.md`
