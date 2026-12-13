"""Intranet Prometheus metrics for runtime capacity (API and MCP)."""

from __future__ import annotations

import os

import anyio
from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest
from prometheus_client.exposition import CONTENT_TYPE_LATEST
from starlette.responses import Response

from backend.core.bulkhead import get_peek_bulkhead
from backend.core.runtime import get_runtime_capacity

_PROMETHEUS_MULTIPROC_DIR = os.environ.get("PROMETHEUS_MULTIPROC_DIR", "").strip()
if _PROMETHEUS_MULTIPROC_DIR:
    os.environ["PROMETHEUS_MULTIPROC_DIR"] = _PROMETHEUS_MULTIPROC_DIR
    os.makedirs(_PROMETHEUS_MULTIPROC_DIR, exist_ok=True)
else:
    os.environ.pop("PROMETHEUS_MULTIPROC_DIR", None)

REGISTRY = CollectorRegistry()

HTTP_INFLIGHT = Gauge(
    "refraq_http_inflight",
    "Admitted in-flight HTTP requests (load-shed counter)",
    registry=REGISTRY,
)
HTTP_INFLIGHT_LIMIT = Gauge(
    "refraq_http_inflight_limit",
    "REFRAQ_HTTP_MAX_INFLIGHT",
    registry=REGISTRY,
)
REJECTS = Counter(
    "refraq_capacity_rejects_total",
    "Capacity rejects by Problem Code",
    ["code"],
    registry=REGISTRY,
)
THREAD_BORROWED = Gauge(
    "refraq_thread_tokens_borrowed",
    "AnyIO default limiter borrowed tokens",
    registry=REGISTRY,
)
THREAD_TOTAL = Gauge(
    "refraq_thread_tokens_total",
    "AnyIO default limiter total_tokens",
    registry=REGISTRY,
)
PEEK_OCCUPIED = Gauge(
    "refraq_admission_slots_occupied",
    "Admission pool occupancy",
    registry=REGISTRY,
)
PEEK_LIMIT = Gauge(
    "refraq_admission_slots_limit",
    "Admission pool size",
    registry=REGISTRY,
)
PEEK_SHARE_LIMIT = Gauge(
    "refraq_admission_actor_share_limit",
    "Per-actor admission share (ADMISSION_ACTOR_LIMIT_EXCEEDED threshold)",
    registry=REGISTRY,
)
POOL_CHECKED_OUT = Gauge(
    "refraq_db_pool_checked_out",
    "SQLAlchemy pool checked-out connections",
    registry=REGISTRY,
)
POOL_OVERFLOW = Gauge(
    "refraq_db_pool_overflow",
    "SQLAlchemy pool overflow connections",
    registry=REGISTRY,
)
POOL_SIZE = Gauge(
    "refraq_db_pool_size",
    "SQLAlchemy pool_size",
    registry=REGISTRY,
)
POOL_MAX_OVERFLOW = Gauge(
    "refraq_db_pool_max_overflow",
    "SQLAlchemy max_overflow",
    registry=REGISTRY,
)
CHECKOUT_WAIT = Histogram(
    "refraq_db_pool_checkout_wait_seconds",
    "Time spent in QueuePool._do_get including wait for a free slot",
    registry=REGISTRY,
)
WORK_TOKENS = Gauge(
    "refraq_runtime_work_tokens",
    "thread_tokens (platform short-read budget)",
    registry=REGISTRY,
)
POOL_BUDGET = Gauge(
    "refraq_runtime_pool_budget",
    "pool_size + max_overflow for the metadata database pool",
    registry=REGISTRY,
)
ENTITY_POOL_BUDGET = Gauge(
    "refraq_entity_runtime_pool_budget",
    "sum of entity pools this process opens; each uses REFRAQ_ENTITY_DB_*",
    registry=REGISTRY,
)
NEIGHBOR = Histogram(
    "refraq_catalog_neighbor_seconds",
    "Catalog Search semantic neighbor step (embed or score)",
    ["kind", "step"],
    registry=REGISTRY,
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0),
)
VECTOR_ERRORS = Counter(
    "refraq_catalog_search_vector_errors_total",
    "Catalog Search vector path failed (embed or neighbor); request errors",
    ["reason"],
    registry=REGISTRY,
)
HYBRID = Counter(
    "refraq_catalog_search_hybrid_total",
    "Catalog Search declared path by outcome (vector or lexical)",
    ["outcome"],
    registry=REGISTRY,
)
HTTP_REQUESTS = Counter(
    "refraq_http_requests_total",
    "HTTP requests by process, route, method, status_class, and Problem Code",
    ["process", "route", "method", "status_class", "code"],
    registry=REGISTRY,
)
HTTP_REQUEST_SECONDS = Histogram(
    "refraq_http_request_seconds",
    "HTTP request duration in seconds",
    ["process", "route"],
    registry=REGISTRY,
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0),
)
MCP_TOOL_CALLS = Counter(
    "refraq_mcp_tool_calls_total",
    "MCP tool calls by surface, tool, and outcome",
    ["surface", "tool", "outcome"],
    registry=REGISTRY,
)
MCP_TOOL_SECONDS = Histogram(
    "refraq_mcp_tool_seconds",
    "MCP tool call duration in seconds",
    ["surface", "tool"],
    registry=REGISTRY,
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0),
)
EVENT_LOOP_LAG = Gauge(
    "refraq_event_loop_lag_seconds",
    "Measured event loop scheduling lag in seconds",
    registry=REGISTRY,
)
SERVICE_EVENT_WRITE_ERRORS = Counter(
    "refraq_service_event_write_errors_total",
    "Failed attempts to persist a Service Event",
    registry=REGISTRY,
)
READER_OCCUPIED = Gauge(
    "refraq_entity_reader_occupied",
    "Entity reader connections held by the per-caller share gate",
    registry=REGISTRY,
    multiprocess_mode="livesum",
)
READER_SHARE_LIMIT = Gauge(
    "refraq_entity_reader_share_limit",
    "Connections one caller may hold in the entity reader pools",
    registry=REGISTRY,
    multiprocess_mode="livemax",
)
READER_SLOW_OCCUPIED = Gauge(
    "refraq_entity_reader_slow_occupied",
    "Slow-lane entity reader connections in use",
    registry=REGISTRY,
    multiprocess_mode="livesum",
)
READER_FAST_LIMIT = Gauge(
    "refraq_entity_reader_fast_limit",
    "Fast-lane entity reader pool size for this process",
    registry=REGISTRY,
    multiprocess_mode="livemax",
)
READER_SLOW_LIMIT = Gauge(
    "refraq_entity_reader_slow_limit",
    "Slow-lane entity reader pool size for this process",
    registry=REGISTRY,
    multiprocess_mode="livemax",
)


def observe_pool_checkout_wait(seconds: float) -> None:
    CHECKOUT_WAIT.observe(seconds)


def set_pool_gauges(*, checked_out: int, overflow: int, size: int, max_overflow: int) -> None:
    POOL_CHECKED_OUT.set(checked_out)
    POOL_OVERFLOW.set(overflow)
    POOL_SIZE.set(size)
    POOL_MAX_OVERFLOW.set(max_overflow)


def set_http_inflight(current: int, limit: int) -> None:
    HTTP_INFLIGHT.set(current)
    HTTP_INFLIGHT_LIMIT.set(limit)


def record_reject(code: str) -> None:
    REJECTS.labels(code=code).inc()


def observe_catalog_neighbor(kind: str, step: str, seconds: float) -> None:
    NEIGHBOR.labels(kind=kind, step=step).observe(seconds)


def record_catalog_search_vector_error(reason: str) -> None:
    VECTOR_ERRORS.labels(reason=reason).inc()


def record_catalog_hybrid(outcome: str) -> None:
    HYBRID.labels(outcome=outcome).inc()


def bind_capacity_gauges() -> None:
    cap = get_runtime_capacity()
    HTTP_INFLIGHT_LIMIT.set(cap.http_max_inflight)
    THREAD_TOTAL.set(cap.thread_tokens)
    PEEK_LIMIT.set(cap.admission_slots)
    PEEK_SHARE_LIMIT.set(cap.admission_actor_share)
    POOL_SIZE.set(cap.pool_size)
    POOL_MAX_OVERFLOW.set(cap.max_overflow)
    WORK_TOKENS.set(cap.thread_tokens)
    POOL_BUDGET.set(cap.pool_max_connections)
    ENTITY_POOL_BUDGET.set(cap.entity_pool_count * cap.entity_pool_max_connections)


def _bind_reader_gauges() -> None:
    from backend.core.read_gate import get_reader_gate

    cap = get_runtime_capacity()
    occupied, share, slow = get_reader_gate().snapshot()
    READER_OCCUPIED.set(occupied)
    READER_SHARE_LIMIT.set(share)
    READER_SLOW_OCCUPIED.set(slow)
    READER_FAST_LIMIT.set(cap.reader_fast_pool_size)
    READER_SLOW_LIMIT.set(cap.reader_slow_pool_size)


def metrics_response() -> Response:
    bind_capacity_gauges()
    limiter = anyio.to_thread.current_default_thread_limiter()
    THREAD_BORROWED.set(limiter.borrowed_tokens)
    THREAD_TOTAL.set(limiter.total_tokens)
    snap = get_peek_bulkhead().snapshot()
    PEEK_OCCUPIED.set(snap.occupied)
    PEEK_LIMIT.set(snap.limit)
    PEEK_SHARE_LIMIT.set(snap.share_limit)
    _bind_reader_gauges()
    return Response(_render_metrics(), media_type=CONTENT_TYPE_LATEST)


def _render_metrics() -> bytes:
    import os

    directory = os.environ.get("PROMETHEUS_MULTIPROC_DIR", "").strip()
    if not directory:
        return generate_latest(REGISTRY)
    from prometheus_client import CollectorRegistry
    from prometheus_client.multiprocess import MultiProcessCollector

    registry = CollectorRegistry()
    MultiProcessCollector(registry)
    return generate_latest(registry)
