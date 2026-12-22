# refraq Business Rules: Entity Monitoring

## 1. Scope

**Entity Monitoring** assesses six pillars for visible **Business Entities**, reports **Entity MCP** health and connects the Console to **Entity Access Log** evidence. The Console module `entity-monitoring` opens at `/console/monitoring/entities` and `/console/monitoring/entities/:id`.

Related boundaries:

- `docs/api-contracts-entity-monitoring.md` defines request parameters and response fields.
- `docs/business-entity-access.md` defines how access decisions produce logs and how long the platform retains them.

## 2. Entity Assessment

The Console, home **Entity Serving Health** card and attention signals use the assessment module in `backend/entity/monitoring/`. Fleet and detail share the same pillar evaluator. The Access Store supplies the facts for each entry point.

| Entry point | Access Log reads |
| --- | --- |
| `assess_fleet` | Counts and row sums by Entity, surface, verb and outcome, exact fleet and per-Entity P95, latest qualifying writes and top consumers |
| `assess_entity` | Counts and row sums grouped by UTC hour and the same dimensions, Entity P95, latest qualifying write and top consumers. The hourly groups supply both the totals and the trend. Index advice separately samples the latest 500 retained `query` records, including records without a query shape. |
| `assess_entity_mcp` | SQL rankings and digests for visible Entities. The Call Usage Ledger independently supplies tool and client usage. |

Fleet evaluation covers every visible Entity before list filters and pagination. Within a process, concurrent calls for the same user, window and set of visible Entity IDs share one evaluation for 15 seconds. A card and signals with different windows require separate evaluations.

### 2.1 Rolling Windows

The Console reads `window` from the URL. Missing or unsupported values resolve to `1h`, which links may omit. A window spans the last hour, 24 hours or seven days as of evaluation. Request timing and the fleet cache can produce small differences across pages.

- The home card passes its configured window to the list and detail. Home attention signals use `1h`.
- Fleet rows, MCP rankings, related Entities and log details pass the selected window to Entity detail. Access log navigation keeps the window and any applicable Entity and outcome filters.
- A window change preserves the active tab and filters and resets pagination to the first page. Opening, reloading or returning to a URL restores its selection.
- Refresh reads only the active content. All metric tabs on an Entity share its assessment. The logs tab reads the filtered log page and requires `entity:access_log_read`.
- A changed query shows loading until matching data is available. A failed initial load offers retry. A refresh keeps the last successful result for those conditions and reports any failure. Canceled requests produce no error notice.

Windowed access statistics include records created exactly at the lower bound. P95 is the discrete 95th percentile of all non-null durations in scope. A fleet percentile uses the underlying durations across visible Entities. An empty duration set gives a null percentile.

### 2.2 Freshness And Retention

Freshness measures elapsed time since the latest qualifying write in the retained log, including writes before the selected window. The greatest `created_at` wins regardless of arrival order. Purged records cease to contribute on the next evaluation. A daily writer that last succeeded six hours ago has a freshness age of 21,600 seconds and remains healthy in a one-hour view even with no calls in that hour. Its evidence page still opens with the one-hour filter.

## 3. Six Pillars And Thresholds

Each pillar produces a `PillarReading` with `status` (`healthy`, `attention`, `unhealthy`, `unknown`), `sli_value`, `reason_code`, and an evidence link with a `kind` of `access_logs` or `service_events` and any applicable filters.

| Pillar | What it measures | Thresholds |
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

- **Liveness** (`ProcessLivenessPort`): compares the `/readyz` probe with Prometheus `up`. When they disagree, `inconsistent` is true and status is `attention` (`ENTITY_MCP_PROBE_INCONSISTENT`) with the probe URL surfaced.
- **Tool Matrix**: per-tool call count, service-error rate, caller-reject rate, `p95_ms`, and top outcome codes from the **Call Usage Ledger** (`surface = "entity_mcp"`), classified by `classify_entity_outcome` (§3.1). Service-error rate >= 5% with >= 20 calls triggers `unhealthy` (`MCP_TOOL_HIGH_ERROR_RATE`). Caller rejects alone do not.
- **Rejections & Capacity**: counts `PLATFORM_CAPACITY_EXCEEDED` and admission rejections; any rejection triggers `attention` (`MCP_ADMISSION_REJECTS`).
- **SQL Profile**: share of `ENTITY_SQL_INVALID` over `run_sql` + `validate_sql` calls. `ENTITY_SQL_INVALID` is a caller outcome. >= 30% triggers `attention` (`MCP_SQL_INVALID_HIGH`) and does not by itself trigger `MCP_TOOL_HIGH_ERROR_RATE`.
- **Clients** come from the ledger for the `entity_mcp` surface.
- **SQL rankings and digests** count visible Access Log records with `verb = 'sql'`. Each referenced Entity contributes a record. Records without a digest still count toward the Entity ranking. A single tool call can contribute several records or none.

## 5. Call Usage Ledger & Retention

- `CallObservation` fan-out (`backend/core/telemetry.py`) feeds both the Service Event observer and `observe_call_usage` (`backend/admin/service_health/usage.py`).
- `observe_call_usage` accumulates hourly buckets in memory keyed by `(hour, surface, target, outcome, credential_kind, actor_token_id, user_id)` and flushes every 60 seconds to `call_usage_hourly`.
- All surfaces (`api`, `metadata_mcp`, `entity_mcp`) are recorded in the same ledger.
- Retention is **90 days** (`CALL_USAGE_RETENTION_DAYS = 90`), pruned daily by `system:call-usage-purge`.
- `entity_volume_daily` retention is **400 days**, populated and pruned daily by `system:entity-volume-snapshot`.

## 6. Visibility, Permissions & Identity Redaction

- **Monitoring read** (`assess_fleet`, `assess_entity`, `assess_entity_mcp`): requires any of `entity:read`, `entity:access_manage`, `entity:access_manage_assigned`, `entity:access_log_read`, or `entity:data_read`.
- **Entity scope**: `viewer_for(user)` restricts results to Entities visible to the User. Site-wide `entity:write`, `entity:access_manage`, or `entity:access_log_read` sees every Entity in monitoring. Assigned definition or access-policy management sees the managed Entities. Otherwise the caller sees only Entities with an effective `read` grant. `entity:membership_manage` alone does not widen monitoring visibility.
- **Identity redaction** limits consumer identities and SQL statement summaries to holders of `entity:access_log_read`. Other viewers see numbered consumer labels and credential kinds with null user and token IDs.
- **Entity Access Log browse**: `GET /entities/access-logs` and `GET /entities/access-logs/{id}` require `entity:access_log_read`. Non-holders receive `403 AUTH_FORBIDDEN`. Assigned policy management does not open this browse.

## 7. Non-Goals

The selected window does not change retention, writer cadence, daily volume snapshots or index advice sampling. Evidence links do not widen the window to find an older write.

## 8. References

- `docs/api-contracts-entity-monitoring.md`
- `docs/business-entity-access.md`
- `docs/business-service-health.md`
- `docs/api-contracts-entity-mcp.md`
