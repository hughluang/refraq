# refraq Business Rules: Service Health & Telemetry

## 1. Purpose

Defines the in-process telemetry, **Service Event** capture, retention, and Console operational visibility for the HTTP processes (`api`, `mcp`, `entity_mcp`).

In the Platform section, the Platform management workspace (`platform`) lists System parameters, Site branding, Host (`host`, `/console/host`), and Service health (`services`, `/console/services`) in that order. Host and Service health require `host:read` for their list pages. The Metadata detail page (`services.show`, `/console/services/metadata`) accepts either `metadata:read` or `host:read`. A User with only `console:access` and `metadata:read` can open that detail directly without seeing the Service health link.

## 2. Invariant & Call Observation Fan-out

Every HTTP request and every MCP tool call is measured once at its process boundary (`ServiceTelemetryMiddleware` and `MCPServer.call_tool` wrapper). Business logic does not instrument individual handlers.

`backend/core/telemetry.py` exposes `CallObservation` and `bind_call_observers(observers)`. Observers are called synchronously in O(1), must not block, and any observer exception is caught and counted without propagating to callers. Process entrypoints bind two observers from `backend/admin/service_health/`:

1. `observe_service_event`: applies Service Event filtering rules (§4) and persists matching events off the event loop.
2. `observe_call_usage`: accumulates hourly **Call Usage Ledger** buckets in memory (`backend/admin/service_health/usage.py`) and flushes them every 60 seconds to `call_usage_hourly` (90-day retention, pruned daily by `system:call-usage-purge`). All surfaces (`api`, `metadata_mcp`, `entity_mcp`) are recorded in the same ledger.

## 3. Metrics & Structured Log

- HTTP metrics (`backend/core/metrics.py`):
  - `refraq_http_requests_total{process, route, method, status_class, code}` using matched route templates (or `<unmatched>`) to bound label cardinality.
  - `refraq_http_request_seconds{process, route}`.
- MCP tool metrics:
  - `refraq_mcp_tool_calls_total{surface, tool, outcome}` where `outcome` is `"ok"` or the envelope Problem Code (`_err`).
  - `refraq_mcp_tool_seconds{surface, tool}`.
- Event loop health:
  - `refraq_event_loop_lag_seconds` sampled every 1 second by `loop_heartbeat()`.
- Entity read capacity, exposed on the Service Health capacity panel from the API process:
  - threads, API worker count, and the derived worker count
  - fast and slow reader pool size and occupancy, and the per-caller share
  - request budget, lane mode, target rps and p95, active-query budget, and the PgBouncer `default_pool_size`
  - checkout-wait p95 from `refraq_db_pool_checkout_wait_seconds` when Prometheus is up
  - capacity rejects by Problem Code from `refraq_capacity_rejects_total`
- Each HTTP request emits one structured JSON line on `refraq.telemetry` carrying `request_id`, `process`, `surface`, `target`, `method`, `status`, `code`, `duration_ms`, `user_id`, and `actor_token_id`.

## 4. Service Event Rules

A **Service Event** is persisted in `service_events` when:

1. An HTTP request returns `status >= 500`, returns a non-auth `4xx` Problem Code, or exceeds `5000 ms` (`SLOW_REQUEST_THRESHOLD_MS`); or
2. An MCP tool call returns a non-`ok` outcome or exceeds `5000 ms`.

Rules:

- Normal authentication rejections (`AUTH_UNAUTHENTICATED`, `AUTH_PAT_INVALID`, `AUTH_INVALID_CREDENTIALS`, `AUTH_FORBIDDEN`, `AUTH_CONSOLE_ACCESS_REQUIRED`, `AUTH_ACCOUNT_DISABLED`) with `status < 500` and duration under `5000 ms` are counted in Prometheus metrics and logged, without flooding `service_events`.
- `message` is normalized and truncated to 500 characters. Raw SQL, request bodies, and credentials are never stored.
- Persistence runs off the event loop and never fails or delays the caller if Postgres is unavailable; write failures increment `refraq_service_event_write_errors_total`.
- Retention is **7 days** (`SERVICE_EVENT_RETENTION_DAYS = 7`), pruned daily by the worker schedule `system:service-event-purge`.
- `entity_access_logs` remains separate and is correlated by `request_id` on detail reads.

## 5. Attention Signal Thresholds

The `ops_service_health` signal provider (`host:read`) emits Console home signals when:

- `up{job="refraq_app"} < 1` (`PROCESS_DOWN`, danger);
- `refraq_event_loop_lag_seconds >= 5.0` (`EVENT_LOOP_LAG`, danger);
- 5-minute 5xx or MCP tool error rate `>= 5%` with `>= 20` calls (`HIGH_ERROR_RATE` / `MCP_HIGH_ERROR_RATE`, danger);
- `p95 >= 10.0` seconds (`HIGH_LATENCY_P95`, warning).

## 6. Metadata External Service Health

`backend/metadata/service_health.py` (`assess_metadata_service`) evaluates the Metadata external surface (`metadata_mcp` plus Metadata external HTTP routes under `api`) from `call_usage_hourly`, `AdminProcessLiveness.probe("mcp")`, `catalog_index_state`, and optional `PrometheusRead`.

- **Capabilities**: `search`, `catalog_read`, `join_path`, `query`, `semantics_write` (owned by `backend/metadata/mcp_catalog.py`).
- **Outcome classification**: `classify_outcome(code)` splits outcomes into `caller` (`AUTH_*`, `*_INVALID`, `*_NOT_FOUND`, `*_REQUIRED`, `*_UNKNOWN`, `*_UNSUPPORTED`, SQL/join validation codes) vs `service` (platform/admission/timeout/embedding/internal/unknown).
- **SLO**: 7-day rolling window with `SLO_AVAILABILITY_TARGET = 0.995` and `SLO_LATENCY_TARGET_MS = 2000`. Only `service` errors burn the error budget.
- **Signals**: `collect_metadata_service_signals` derives home signals directly from `assess_metadata_service` reason codes; `collect_service_health_signals` omits `metadata_mcp` to avoid duplicate alerts.
