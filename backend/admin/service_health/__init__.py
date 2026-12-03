"""Service health telemetry storage, Prometheus read aggregation, and Console HTTP API."""

from __future__ import annotations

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
    MemoryServiceEventStore,
    ServiceEventRecord,
    ServiceEventRow,
    ServiceEventStore,
    SqlServiceEventStore,
    get_service_event_store,
    purge_expired_service_events,
    record_service_event,
    reset_service_event_store,
)

__all__ = [
    "SERVICE_EVENT_RETENTION_DAYS",
    "SERVICE_EVENT_SCHEDULE_KEY",
    "SERVICE_EVENT_TASK_NAME",
    "MemoryServiceEventStore",
    "ServiceEventRecord",
    "ServiceEventRow",
    "ServiceEventStore",
    "SqlServiceEventStore",
    "bind_access_log_reader",
    "collect_service_health_signals",
    "get_service_event_store",
    "purge_expired_service_events",
    "read_service_health",
    "record_service_event",
    "reset_service_event_store",
    "service_health_router",
]
