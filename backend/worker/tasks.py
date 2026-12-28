"""Platform Celery tasks (system schedules)."""

from __future__ import annotations

import logging

from celery import shared_task

from backend.admin.notifications.configuration import EgressPolicy
from backend.admin.notifications.delivery import DeliveryBudget, deliver_due
from backend.core.config import get_settings
from backend.core.db import session_scope
from backend.core.time import utc_now

from backend.admin.service_health import (
    CALL_USAGE_SCHEDULE_KEY,
    CALL_USAGE_TASK_NAME,
    SERVICE_EVENT_SCHEDULE_KEY,
    SERVICE_EVENT_TASK_NAME,
    purge_expired_call_usage,
    purge_expired_service_events,
)
from backend.channel.tasks import seal_dataset_expiry, settle_orphaned_subchannel_runs
from backend.entity.monitoring.volume import run_entity_volume_snapshot
from backend.entity.tasks import (
    ACCESS_LOG_SCHEDULE_KEY,
    ANALYZE_BACKFILL_SCHEDULE_KEY,
    CHANGE_LOG_SCHEDULE_KEY,
    CHANGE_LOG_TASK_NAME,
    ENTITY_ACCESS_ROLLUP_SCHEDULE_KEY,
    ENTITY_ACCESS_ROLLUP_TASK_NAME,
    VERSION_RETENTION_SCHEDULE_KEY,
    VOLUME_SNAPSHOT_SCHEDULE_KEY,
    VOLUME_SNAPSHOT_TASK_NAME,
    analyze_unanalyzed_tables,
    purge_expired_access_logs,
    purge_expired_change_logs,
    purge_large_query_results,
    retire_entity_versions,
    roll_entity_access_hourly,
)
from backend.jobs.admission import sweep_admitted_jobs
from backend.jobs.store import get_job_store, reap_stuck_running_jobs
from backend.metadata.mirrors.alerts import check_alerts
from backend.worker.due import consume_due_tick
from backend.worker.duties import execute_system_duty, register_duty_effect
from backend.worker.models import (
    ADMISSION_SWEEP_SCHEDULE_KEY,
    ADMISSION_SWEEP_TASK_NAME,
    REAPER_SCHEDULE_KEY,
)
from backend.worker.parameters import NOTIFICATION_SCHEDULE_KEY, NOTIFICATION_TASK_NAME
from backend.worker.schedules import get_schedule_store

logger = logging.getLogger(__name__)


@shared_task(name=NOTIFICATION_TASK_NAME)
def deliver_notifications() -> dict[str, str | int]:
    settings = get_settings()
    approved = settings.notification_delivery
    if approved is None or not settings.notification_reviewed_origins:
        logger.warning("notification delivery blocked: reviewed policy and explicit budget required")
        return {"status": "blocked", "code": "NOTIFICATION_DEPLOYMENT_UNCONFIGURED"}
    policy = EgressPolicy(settings.notification_reviewed_origins)
    budget = DeliveryBudget(
        max_attempts_per_route=approved.max_attempts_per_route,
        retry_delays_seconds=approved.retry_delays_seconds,
        timeout_seconds=approved.timeout_seconds,
        batch_size=approved.batch_size,
    )
    record = get_schedule_store().get_by_key(NOTIFICATION_SCHEDULE_KEY)
    if record is None:
        return {"status": "blocked", "code": "NOTIFICATION_DUTY_UNCONFIGURED"}
    with session_scope() as session:
        consumed = consume_due_tick(record.id, session=session)
        if consumed["status"] != "system":
            return {"status": consumed["status"]}
        count = deliver_due(session, policy=policy, budget=budget, now=utc_now())
    return {"status": "processed", "processed": count}


def _reap_stuck_jobs() -> dict[str, int]:
    running_ids = [item.id for item in get_job_store().list(status="running")[0]]
    count = reap_stuck_running_jobs()
    for job_id in running_ids:
        settle_orphaned_subchannel_runs(job_id)
        seal_dataset_expiry(job_id)
    return {"reaped": count}


def _purge_access_logs() -> dict[str, int]:
    return {"deleted": purge_expired_access_logs()}


def _rollup_entity_access_hourly() -> dict[str, int]:
    return {"buckets": roll_entity_access_hourly()}


def _purge_change_logs() -> dict[str, int]:
    return {"deleted": purge_expired_change_logs()}


def _purge_service_events() -> dict[str, int]:
    return {"deleted": purge_expired_service_events()}


def _purge_call_usage() -> dict[str, int]:
    return {"deleted": purge_expired_call_usage()}


def _sweep_job_admission() -> dict[str, int]:
    dispatched = sweep_admitted_jobs()
    return {"dispatched": dispatched, "purged_results": purge_large_query_results()}


register_duty_effect(REAPER_SCHEDULE_KEY, _reap_stuck_jobs)
register_duty_effect(ADMISSION_SWEEP_SCHEDULE_KEY, _sweep_job_admission)


register_duty_effect("cdc_sync_alerts", check_alerts)
register_duty_effect(ACCESS_LOG_SCHEDULE_KEY, _purge_access_logs)
register_duty_effect(ENTITY_ACCESS_ROLLUP_SCHEDULE_KEY, _rollup_entity_access_hourly)
register_duty_effect(CHANGE_LOG_SCHEDULE_KEY, _purge_change_logs)
register_duty_effect(SERVICE_EVENT_SCHEDULE_KEY, _purge_service_events)
register_duty_effect(CALL_USAGE_SCHEDULE_KEY, _purge_call_usage)
def _retire_entity_versions() -> dict[str, int]:
    return {"dropped": retire_entity_versions()}


def _analyze_entity_tables() -> dict[str, int]:
    return {"analyzed": analyze_unanalyzed_tables()}


register_duty_effect(VOLUME_SNAPSHOT_SCHEDULE_KEY, run_entity_volume_snapshot)
register_duty_effect(VERSION_RETENTION_SCHEDULE_KEY, _retire_entity_versions)
register_duty_effect(ANALYZE_BACKFILL_SCHEDULE_KEY, _analyze_entity_tables)


@shared_task(name="backend.worker.tasks.reap_stuck_jobs")
def reap_stuck_jobs() -> dict[str, object]:
    return execute_system_duty(REAPER_SCHEDULE_KEY)


@shared_task(name=ADMISSION_SWEEP_TASK_NAME)
def sweep_job_admission() -> dict[str, object]:
    return execute_system_duty(ADMISSION_SWEEP_SCHEDULE_KEY)


@shared_task(name="backend.worker.tasks.check_cdc_alerts")
def check_cdc_alerts() -> dict[str, object]:
    return execute_system_duty("cdc_sync_alerts")


@shared_task(name="backend.worker.tasks.purge_access_logs")
def purge_access_logs() -> dict[str, object]:
    return execute_system_duty(ACCESS_LOG_SCHEDULE_KEY)


@shared_task(name=ENTITY_ACCESS_ROLLUP_TASK_NAME)
def rollup_entity_access_hourly() -> dict[str, object]:
    return execute_system_duty(ENTITY_ACCESS_ROLLUP_SCHEDULE_KEY)


@shared_task(name=CHANGE_LOG_TASK_NAME)
def purge_change_logs() -> dict[str, object]:
    return execute_system_duty(CHANGE_LOG_SCHEDULE_KEY)


@shared_task(name=SERVICE_EVENT_TASK_NAME)
def purge_service_events() -> dict[str, object]:
    return execute_system_duty(SERVICE_EVENT_SCHEDULE_KEY)


@shared_task(name=CALL_USAGE_TASK_NAME)
def purge_call_usage() -> dict[str, object]:
    return execute_system_duty(CALL_USAGE_SCHEDULE_KEY)


@shared_task(name=VOLUME_SNAPSHOT_TASK_NAME)
def snapshot_entity_volumes() -> dict[str, object]:
    return execute_system_duty(VOLUME_SNAPSHOT_SCHEDULE_KEY)


@shared_task(name="backend.worker.tasks.retire_entity_versions")
def retire_entity_versions_task() -> dict[str, object]:
    return execute_system_duty(VERSION_RETENTION_SCHEDULE_KEY)


@shared_task(name="backend.worker.tasks.analyze_entity_tables")
def analyze_entity_tables() -> dict[str, object]:
    return execute_system_duty(ANALYZE_BACKFILL_SCHEDULE_KEY)
