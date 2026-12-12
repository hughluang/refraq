# refraq API Contracts: Entity Monitoring & Access Logs

## 1. Purpose

Defines the HTTP contracts for the **Entity Monitoring** endpoints (`backend/entity/routers/monitoring.py`) and the **Entity Access Log** evidence endpoints.

The Console module `entity-monitoring` in Monitoring & jobs (`operations`) uses `/console/monitoring/entities` and `/console/monitoring/entities/:id` for its list and detail pages. The HTTP reads are `GET /entities/monitoring` and `GET /entities/monitoring/{entity_id}`.

## 2. Authentication & Permissions

Monitoring and access logs belong to the general `api` resource, not `data_api` or `entity_mcp`. Session and User PAT access follow the same Permission checks. Delegated access requires an `api` token and a delegable Permission (`docs/business-oauth-delegation.md`).

- `GET /entities/monitoring`, `GET /entities/monitoring/mcp`, `GET /entities/monitoring/{entity_id}`: at least one of `entity:read`, `entity:access_manage`, `entity:data_read`.
- `GET /entities/access-logs`, `GET /entities/access-logs/{log_id}`: `entity:access_manage` (`403 AUTH_FORBIDDEN` otherwise). This granting Permission is not delegable.

## 3. `GET /entities/monitoring`

Query parameters:

- `window`: `"1h"` (default) | `"24h"` | `"7d"`
- `pillar`: optional `"service"` | `"freshness"` | `"volume"` | `"structure"` | `"quality"` | `"lineage"`
- `status`: optional `"healthy"` | `"attention"` | `"unhealthy"` | `"unknown"`
- `domain_id`: optional string
- `tag`: optional string
- `limit`: integer `1..200` (default `50`). Above 200 is `422 REQUEST_INVALID`
- `offset`: integer `>= 0` (default `0`)

Response `200`:

- `window`, `visible_total`, `healthy_count`, `attention_count`, `unhealthy_count`, `unknown_count`
- `serving_count`, `not_serving_count`, `publish_failed_count`, `views_pending_count`
- `entity_mcp_status` (`"ready"` | `"unreachable"` | `"in_process"`), `entity_mcp_inconsistent` (`boolean`)
- `slo_attainment` (`number | null`), `p95_duration_ms` (`number | null`), `error_count` (`number`), `service_errors` (`number`), `caller_rejects` (`number`). `error_count` is `service_errors + caller_rejects` (`docs/business-entity-monitoring.md` §3.1)
- `pillar_issue_counts`: `{ [pillar]: number }`
- `items`: paged `EntityMonitoringSummary[]` (`entity_id`, `name`, `domain_id`, `overall_status`, `pillars`, `request_count`, `error_count`, `service_errors`, `caller_rejects`, `p95_duration_ms`, `serving_state`, `views_pending`)
- `total`: total matching Entities before pagination
- `top_consumers`: `ConsumerSummary[]` (identities redacted unless caller holds `entity:access_manage`)

## 4. `GET /entities/monitoring/{entity_id}`

Query parameters: `window` (`"1h"` (default) | `"24h"` | `"7d"`).
Returns `404 ENTITY_NOT_FOUND` when the Entity does not exist or is not visible to the caller.

Response `200`:

- `entity_id`, `name`, `domain_id`, `window`, `overall_status`, `serving_state`, `views_pending`
- `request_count`, `error_count`, `service_errors`, `caller_rejects`, `p95_duration_ms`. `error_count` is `service_errors + caller_rejects`
- `pillars`: `{ [pillar]: PillarReading }` (`status`, `sli_value`, `reason_code`, `detail`, `evidence`). For `service`, `sli_value` is the service-error ratio, `detail.service_errors` is that numerator, `detail.errors` equals `detail.service_errors`, and `detail.caller_rejects` is the caller count
- `by_surface`: `SurfaceMetrics[]` (`surface`, `calls`, `errors`, `service_errors`, `caller_rejects`) for `data_api`, `entity_mcp`, and `channel`. `errors` is `service_errors + caller_rejects`
- `top_codes`: `{ code, count, classification }[]` where `classification` is `"service"` | `"caller"`
- `series`: `TimeSeriesPoint[]` (`ts`, `calls`, `errors`, `p95_duration_ms`)
- `volume_history`: `VolumeSnapshotPoint[]` (`day`, `row_estimate`, `delta_pct`)
- `lineage`: `LineageEdge[]` (`direction`: `"upstream"` | `"downstream"`, `kind`, `id`, `name`, `schedule_interval_seconds`)
- `consumers`: `ConsumerSummary[]`

## 5. `GET /entities/monitoring/mcp`

Query parameters: `window` (`"1h"` (default) | `"24h"` | `"7d"`).

Response `200`:

- `window`, `endpoint_status`, `probe_status`, `prom_up`, `inconsistent`, `probe_url`
- `total_calls`, `error_calls`, `service_errors`, `caller_rejects`, `p95_ms`. `error_calls` is `service_errors + caller_rejects`. Tool `unhealthy` (`MCP_TOOL_HIGH_ERROR_RATE`) uses each tool's `service_error_rate`, not `error_calls`
- `tools`: `McpToolMetric[]` (`tool`, `calls`, `errors`, `service_errors`, `caller_rejects`, `error_rate`, `service_error_rate`, `caller_reject_rate`, `p95_ms`, `top_codes`). Each `top_codes` item is `{ code, count, classification }` with `classification` `"service"` | `"caller"`
- `rejections`: `{ code, count, classification }[]` where `classification` is `"service"` | `"caller"`
- `clients`: `McpClientSummary[]` (identities redacted unless caller holds `entity:access_manage`)
- `sql_profile`: `{ run_sql_count, validate_sql_count, invalid_count, invalid_share }`
- `series`: `TimeSeriesPoint[]`
- `top_entities`: `{ entity_id, name, calls, errors }[]`

## 6. `GET /entities/access-logs`

Requires `entity:access_manage`.

Query parameters:

- `window`: `"1h"` (default) | `"24h"` | `"7d"`. When `since` and `until` are both omitted, rows older than the window are excluded. When either `since` or `until` is present, `window` is ignored and the explicit interval is used (an omitted end stays open).
- `since`, `until`: optional Instants
- `entity_id`: optional string
- `outcome`: optional `"ok"` | `"error"` | exact outcome code
- `verb`: optional `"schema"` | `"dictionary-codes"` | `"get"` | `"query"` | `"create"` | `"create-many"` | `"update"` | `"delete"` | `"update-where"` | `"delete-where"` | `"upsert"` | `"resolve"` | `"sql"` | `"preview"` | `"channel-read"` | `"channel-write"` | `"read"` | `"write"`. Any other value is `422 REQUEST_INVALID`
- `user_id`: optional string
- `pat_id`: optional User PAT id or Delegated Access Token id, not the Bearer secret
- `request_id`: optional string
- `limit`: integer `1..200` (default `50`). Above 200 is `422 REQUEST_INVALID`
- `offset`: integer `>= 0` (default `0`)

Response `200`: `{ total, limit, offset, items: EntityAccessLogSummary[] }`.

## 7. `GET /entities/access-logs/{log_id}`

Requires `entity:access_manage`. Returns `404 ENTITY_ACCESS_LOG_NOT_FOUND` if missing.
Response `200`: `EntityAccessLogDetail` (includes `effective_grant_ids`, `narrowing`, `preview_subject_user_id`, `sql_sha256`, `statement_summary`).

## 8. References

- `docs/business-entity-monitoring.md`
- `docs/business-entity-access.md`
- `docs/api-contracts-entity-mcp.md`
