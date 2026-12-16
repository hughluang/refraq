# refraq Business Rules: Entity Monitoring

## 1. Purpose

Defines Phase 1 of the **Entity Monitoring** domain (`backend/entity/monitoring/`): six observability pillars for Business Entities, **Entity MCP** operational health, **Call Usage Ledger** aggregation, consumer ranking, identity redaction, and **Entity Access Log** evidence inspection.

The first module in Monitoring & jobs (`operations`) under Governance & operations (`governance-operations`) is `entity-monitoring`. Its list (`/console/monitoring/entities`) and detail (`/console/monitoring/entities/:id`) require any of `entity:read`, `entity:access_manage`, or `entity:data_read`.

## 2. Core Design: Entity Assessment

All callers — Console HTTP (`/entities/monitoring*`), the home **Entity Serving Health** widget, attention signal providers, and Phase 2 monitor rules — read through a single deep module (`backend/entity/monitoring/`) with three entry points:

- `assess_fleet(viewer, window, filters, page) -> FleetAssessment`
- `assess_entity(viewer, entity_id, window) -> EntityAssessment`
- `assess_entity_mcp(viewer, window) -> McpAssessment`

Thresholds, pillar readers, visibility scoping, and identity redaction are internal to the module. Callers never recompute pillar statuses or thresholds. Within a process, `assess_fleet` shares a 15-second single-flight evaluation cache per `(user, window, visible_entity_ids)`, so fleet assessments may be up to 15 seconds stale.

## 3. Six Pillars & Phase 1 Thresholds

Each pillar produces a `PillarReading` with `status` (`healthy`, `attention`, `unhealthy`, `unknown`), `sli_value`, `reason_code`, and an evidence link (`target`: `access_logs` or `service_events`, plus query parameters).

| Pillar | What it measures | Phase 1 Thresholds |
| --- | --- | --- |
| **Service** | Request count, service-error rate, and p95 latency across `data_api`, `entity_mcp`, and `channel`. The rate is service errors divided by calls (`classify_entity_outcome`, §3.1). Caller rejects are reported beside the rate and do not change this pillar | `unhealthy` when the service-error rate >= 5% with >= 20 samples (`HIGH_ERROR_RATE`), or `p95_ms >= 10000` (`HIGH_LATENCY_P95`); `attention` when any service error is observed (`ERRORS_OBSERVED`); `unknown` when the window has no calls (`NO_TRAFFIC`) |
| **Freshness** | Age since the last successful mutation or Channel write that matched unchanged rows, compared to the shortest schedule interval among Data Channels that write this Entity through `write.entity`. A write that exists only as entity-database SQL does not supply that interval | `unhealthy` when age > 2x that interval (`FRESHNESS_STALE`) or a schedule exists and no successful write is recorded (`NEVER_WRITTEN`); `unknown` when there is no writer schedule and no successful write (`NO_WRITER_SCHEDULE`) |
| **Volume** | Daily row estimate (`entity_volume_daily`, populated by `system:entity-volume-snapshot` from the live physical table's `pg_class.reltuples`) compared to the median of up to 7 earlier days | `unknown` when no snapshot exists (`NO_VOLUME_SNAPSHOT`); `unhealthy` when the latest estimate is 0 against a positive baseline (`EMPTY_TABLE`) or falls below 50% of that baseline (`VOLUME_DROP`). `written_rows` in the detail is windowed write flow and is not the volume SLI |
| **Structure** | Publish outcome, change-log policy, and Profile View alignment of the serving head | `unhealthy` when the current draft's latest reconcile Job failed, or a published version is still `change_log_policy=pending` and that Job failed (`PUBLISH_FAILED`); `attention` when policy is pending (`CHANGE_LOG_POLICY_PENDING`) or serving Profile Views are pending (`VIEWS_PENDING`); `unknown` when the Entity has never published (`NOT_PUBLISHED`) |
| **Quality** | Failure rate of write verbs in `entity_access_logs`, including caller write conflicts such as `ENTITY_ROW_CONFLICT` | `attention` when the write failure rate is >= 1% (`WRITE_FAILURES`) |
| **Lineage** | Upstream write channels, downstream read channels, and inbound entity references | Display-only (`healthy` when at least one edge exists, `unknown` with `NO_LINEAGE` otherwise); excluded from overall status |

Overall Entity status is the worst non-unknown status among the five scored pillars (`unhealthy` > `attention` > `healthy`; `unknown` when all scored pillars are `unknown`).

The Entity Access Log records actual inserts, updates and deletes in `row_count` for writes. A successful `channel-write` also records the count of matched unchanged rows in `unchanged_rows` when it compares source rows. Positive counts in either field advance freshness. Empty inputs with no mutations, unmatched rows, failed calls and equal Data API updates do not advance freshness. Older log records with no unchanged count contribute only recorded mutations.

### 3.1 Outcome Classification

`classify_entity_outcome` (`backend/entity/monitoring/policy.py`) classifies every non-`ok` outcome once as `service` or `caller`. Fleet totals, each Entity row, `by_surface`, `top_codes`, the Service pillar, and Entity MCP tool rates all read that classification. `error_count` and `by_surface.errors` remain the sum of the two classes. `pillars.service.detail.errors` is the service-error count, the same number as `detail.service_errors`.

- **Caller** (`caller_rejects`): `AUTH_*`; `REQUEST_INVALID`, `ENTITY_ROW_INVALID`, `ENTITY_ROW_NOT_FOUND`, `ENTITY_ROW_CONFLICT`, `ENTITY_ROW_WRITE_FAILED`, `ENTITY_ROW_LIMIT_EXCEEDED`, `ENTITY_SQL_INVALID`, `ENTITY_SQL_CANCELLED`, `ENTITY_ACCESS_WRITE_DENIED`, `ENTITY_ACCESS_COMBINATION_LIMIT`, `ENTITY_CHANGE_LOG_QUERY_UNSUPPORTED`, `ENTITY_NOT_FOUND`, `ENTITY_DEPRECATED`; and any other code ending in `_INVALID`, `_NOT_FOUND`, `_REQUIRED`, or `_UNSUPPORTED`.
- **Service** (`service_errors`): every other non-`ok` code, including `ENTITY_ACCESS_PENDING`, `ENTITY_NOT_SERVING`, `ENTITY_SQL_TIMEOUT`, `ENTITY_SQL_FAILED`, admission and capacity codes, and unknown codes.

Only service errors burn the Service SLI and `ERRORS_OBSERVED` / `HIGH_ERROR_RATE`.

## 4. Entity MCP Health

`assess_entity_mcp` evaluates the Entity MCP endpoint across:

- **Liveness** (`ProcessLivenessPort`): compares the `/readyz` probe with Prometheus `up`. When they disagree, `inconsistent` is true and status is `attention` (`PROBE_INCONSISTENT`) with the probe URL surfaced.
- **Tool Matrix**: per-tool call count, service-error rate, caller-reject rate, `p95_ms`, and top outcome codes from the **Call Usage Ledger** (`surface = "entity_mcp"`), classified by `classify_entity_outcome` (§3.1). Service-error rate >= 5% with >= 20 calls triggers `unhealthy` (`MCP_TOOL_HIGH_ERROR_RATE`). Caller rejects alone do not.
- **Rejections & Capacity**: counts `PLATFORM_CAPACITY_EXCEEDED` and admission rejections; any rejection triggers `attention` (`MCP_CAPACITY_REJECTIONS`).
- **SQL Profile**: share of `ENTITY_SQL_INVALID` over `run_sql` + `validate_sql` calls. `ENTITY_SQL_INVALID` is a caller outcome. >= 30% triggers `attention` (`MCP_SQL_INVALID_HIGH`) and does not by itself trigger `MCP_TOOL_HIGH_ERROR_RATE`.
- **Clients & Entities**: top MCP clients (by PAT / User) and top Entities accessed via MCP (`sql`, `get`, `query`, `schema`).

## 5. Call Usage Ledger & Retention

- `CallObservation` fan-out (`backend/core/telemetry.py`) feeds both the Service Event observer and `observe_call_usage` (`backend/admin/service_health/usage.py`).
- `observe_call_usage` accumulates hourly buckets in memory keyed by `(hour, surface, target, outcome, credential_kind, actor_token_id, user_id)` and flushes every 60 seconds to `call_usage_hourly`.
- All surfaces (`api`, `metadata_mcp`, `entity_mcp`) are recorded in the same ledger.
- Retention is **90 days** (`CALL_USAGE_RETENTION_DAYS = 90`), pruned daily by `system:call-usage-purge`.
- `entity_volume_daily` retention is **400 days**, populated and pruned daily by `system:entity-volume-snapshot`.

## 6. Visibility, Permissions & Identity Redaction

- **Monitoring read** (`assess_fleet`, `assess_entity`, `assess_entity_mcp`): requires any of `entity:read`, `entity:access_manage`, or `entity:data_read`.
- **Entity scope**: `viewer_for(user)` restricts results to Entities visible to the User (`entity:write` or `entity:access_manage` sees all Entities; otherwise only Entities with an effective `read` grant).
- **Identity redaction**: consumer labels (`user_id`, `actor_token_id`, `display_name`) are visible only when the caller holds `entity:access_manage`. Otherwise consumers are redacted to `credential_kind` labels (`pat`, `session`, `system`) or `"redacted"`.
- **Entity Access Log browse**: `GET /entities/access-logs` and `GET /entities/access-logs/{id}` require `entity:access_manage`. Non-holders receive `403 AUTH_FORBIDDEN`.

## 7. References

- `docs/api-contracts-entity-monitoring.md`
- `docs/business-entity-access.md`
- `docs/business-service-health.md`
- `docs/api-contracts-entity-mcp.md`
