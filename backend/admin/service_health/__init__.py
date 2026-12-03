"""Service health telemetry storage, Prometheus read aggregation, and Console HTTP API."""

from __future__ import annotations

from backend.admin.service_health.liveness import AdminProcessLiveness
from backend.admin.service_health.router import router as service_health_router
from backend.admin.service_health.service import (
    bind_access_log_reader,
    collect_service_health_signals,
    read_service_health,
)
from backend.admin.service_health.store import (
    SERVICE_EVENT_RETENTION_DAYS,
    SERVICE_EVENT_SCHEDULE_KEY,
    SERVICE_EVENT_TASK_NAME,
    SLOW_REQUEST_THRESHOLD_MS,
    MemoryServiceEventStore,
    ServiceEventRecord,
    ServiceEventRow,
    ServiceEventStore,
    SqlServiceEventStore,
    get_service_event_store,
    observe_service_event,
    purge_expired_service_events,
    reset_service_event_store,
)

from backend.admin.service_health.usage import (
    CALL_USAGE_RETENTION_DAYS,
    CALL_USAGE_SCHEDULE_KEY,
    CALL_USAGE_TASK_NAME,
    CallUsageRecord,
    estimate_p95_from_buckets,
    flush_call_usage,
    observe_call_usage,
    purge_expired_call_usage,
    read_call_usage,
    reset_call_usage_store,
)

__all__ = [
    "AdminProcessLiveness",
    "CALL_USAGE_RETENTION_DAYS",
    "CALL_USAGE_SCHEDULE_KEY",
    "CALL_USAGE_TASK_NAME",
    "SERVICE_EVENT_RETENTION_DAYS",
    "SERVICE_EVENT_SCHEDULE_KEY",
    "SERVICE_EVENT_TASK_NAME",
    "SLOW_REQUEST_THRESHOLD_MS",
    "CallUsageRecord",
    "MemoryServiceEventStore",
    "ServiceEventRecord",
    "ServiceEventRow",
    "ServiceEventStore",
    "SqlServiceEventStore",
    "bind_access_log_reader",
    "collect_service_health_signals",
    "estimate_p95_from_buckets",
    "flush_call_usage",
    "get_service_event_store",
    "observe_call_usage",
    "observe_service_event",
    "purge_expired_call_usage",
    "purge_expired_service_events",
    "read_call_usage",
    "read_service_health",
    "reset_call_usage_store",
    "reset_service_event_store",
    "service_health_router",
]
