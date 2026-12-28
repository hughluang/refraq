"""Declarative system duties: short-transaction lease, then the effect, then settlement.

Planning functions are pure. The runner never holds a metadata connection across
entity I/O or outbound HTTP.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any

from backend.admin.service_health import (
    CALL_USAGE_SCHEDULE_KEY,
    CALL_USAGE_TASK_NAME,
    SERVICE_EVENT_SCHEDULE_KEY,
    SERVICE_EVENT_TASK_NAME,
)
from backend.admin.system_parameters import resolve_str
from backend.channel.parameters import (
    DEDUP_INTERVAL_SECONDS,
    DEDUP_SCHEDULE_KEY,
    DEDUP_TASK_NAME,
    REJECTION_INTERVAL_SECONDS,
    REJECTION_SCHEDULE_KEY,
    REJECTION_TASK_NAME,
    RUN_RECORD_INTERVAL_SECONDS,
    RUN_RECORD_SCHEDULE_KEY,
    RUN_RECORD_TASK_NAME,
)
from backend.core.config import get_settings
from backend.core.db import session_scope
from backend.core.time import utc_now
from backend.entity.tasks import (
    ACCESS_LOG_SCHEDULE_KEY,
    ACCESS_LOG_TASK_NAME,
    CHANGE_LOG_INTERVAL_SECONDS,
    CHANGE_LOG_SCHEDULE_KEY,
    CHANGE_LOG_TASK_NAME,
    ANALYZE_BACKFILL_SCHEDULE_KEY,
    ANALYZE_BACKFILL_TASK_NAME,
    ENTITY_ACCESS_ROLLUP_SCHEDULE_KEY,
    ENTITY_ACCESS_ROLLUP_TASK_NAME,
    VERSION_RETENTION_SCHEDULE_KEY,
    VERSION_RETENTION_TASK_NAME,
    VOLUME_SNAPSHOT_SCHEDULE_KEY,
    VOLUME_SNAPSHOT_TASK_NAME,
)
from backend.jobs.parameters import job_lost_detection_sec
from backend.worker.models import (
    ADMISSION_SWEEP_SCHEDULE_KEY,
    ADMISSION_SWEEP_TASK_NAME,
    REAPER_SCHEDULE_KEY,
    REAPER_TASK_NAME,
)
from backend.worker.schedules import ScheduledTaskRecord, get_schedule_store

DUTY_FAILURES = "_duty_failures"
_BACKOFF_BASE_SECONDS = 30
_BACKOFF_CAP_SECONDS = 3600

Effect = Callable[[], Any]
Bootstrap = Callable[[datetime], bool]


@dataclass(frozen=True, slots=True)
class SystemDuty:
    key: str
    name: str
    task_name: str
    interval_seconds: int
    lease_seconds: int = 300
    dynamic_interval: bool = False

    def interval(self) -> int:
        if self.dynamic_interval:
            return job_lost_detection_sec()
        return self.interval_seconds


SYSTEM_DUTIES: tuple[SystemDuty, ...] = (
    SystemDuty(
        REAPER_SCHEDULE_KEY,
        "Reap stuck jobs",
        REAPER_TASK_NAME,
        interval_seconds=0,
        dynamic_interval=True,
    ),
    SystemDuty(
        ADMISSION_SWEEP_SCHEDULE_KEY,
        "Sweep admitted jobs",
        ADMISSION_SWEEP_TASK_NAME,
        60,
    ),
    SystemDuty(
        "cdc_sync_alerts",
        "Check CDC sync alerts",
        "backend.worker.tasks.check_cdc_alerts",
        60,
    ),
    SystemDuty(
        ACCESS_LOG_SCHEDULE_KEY,
        "Purge Entity access logs",
        ACCESS_LOG_TASK_NAME,
        86400,
    ),
    SystemDuty(
        ENTITY_ACCESS_ROLLUP_SCHEDULE_KEY,
        "Roll up Entity access logs hourly",
        ENTITY_ACCESS_ROLLUP_TASK_NAME,
        300,
    ),
    SystemDuty(
        CHANGE_LOG_SCHEDULE_KEY,
        "Purge Entity change logs",
        CHANGE_LOG_TASK_NAME,
        CHANGE_LOG_INTERVAL_SECONDS,
    ),
    SystemDuty(
        RUN_RECORD_SCHEDULE_KEY,
        "Purge channel run records",
        RUN_RECORD_TASK_NAME,
        RUN_RECORD_INTERVAL_SECONDS,
    ),
    SystemDuty(
        REJECTION_SCHEDULE_KEY,
        "Purge inbound rejections",
        REJECTION_TASK_NAME,
        REJECTION_INTERVAL_SECONDS,
    ),
    SystemDuty(
        DEDUP_SCHEDULE_KEY,
        "Purge inbound dedup",
        DEDUP_TASK_NAME,
        DEDUP_INTERVAL_SECONDS,
    ),
    SystemDuty(
        SERVICE_EVENT_SCHEDULE_KEY,
        "Purge service events",
        SERVICE_EVENT_TASK_NAME,
        86400,
    ),
    SystemDuty(
        CALL_USAGE_SCHEDULE_KEY,
        "Purge call usage",
        CALL_USAGE_TASK_NAME,
        86400,
    ),
    SystemDuty(
        VOLUME_SNAPSHOT_SCHEDULE_KEY,
        "Snapshot entity volumes",
        VOLUME_SNAPSHOT_TASK_NAME,
        86400,
    ),
    SystemDuty(
        VERSION_RETENTION_SCHEDULE_KEY,
        "Retire superseded entity versions",
        VERSION_RETENTION_TASK_NAME,
        86400,
    ),
    SystemDuty(
        ANALYZE_BACKFILL_SCHEDULE_KEY,
        "Analyze entity tables",
        ANALYZE_BACKFILL_TASK_NAME,
        86400,
    ),
)

_EFFECTS: dict[str, Effect] = {}
_BOOTSTRAP: dict[str, Bootstrap] = {}


def register_duty_effect(key: str, effect: Effect) -> None:
    _EFFECTS[key] = effect


def register_duty_bootstrap(key: str, probe: Bootstrap) -> None:
    _BOOTSTRAP[key] = probe


def duty_by_key(key: str) -> SystemDuty:
    for duty in SYSTEM_DUTIES:
        if duty.key == key:
            return duty
    raise KeyError(key)


def failure_count(record: ScheduledTaskRecord | None) -> int:
    if record is None:
        return 0
    raw = (record.kwargs_json or {}).get(DUTY_FAILURES, 0)
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        return 0


def plan_duty_claim(
    record: ScheduledTaskRecord | None, *, now: datetime
) -> str:
    """``claim`` when the duty may take a lease. Otherwise a skip reason."""
    if record is None:
        return "missing"
    if not record.enabled:
        return "disabled"
    if record.next_run_at is None:
        return "no_commitment"
    if record.next_run_at > now:
        return "not_due"
    return "claim"


def plan_duty_settlement(
    *,
    now: datetime,
    interval_seconds: int,
    failures: int,
    success: bool,
) -> tuple[datetime, int]:
    """Success schedules a full interval and clears failures.

    Failure leaves ``last_run_at`` to the caller and backs off
    ``30s, 60s, ...`` capped at ``min(3600, interval)``.
    """
    if success:
        return now + timedelta(seconds=interval_seconds), 0
    cap = min(_BACKOFF_CAP_SECONDS, max(interval_seconds, _BACKOFF_BASE_SECONDS))
    delay = min(cap, _BACKOFF_BASE_SECONDS * (2 ** max(0, failures)))
    return now + timedelta(seconds=delay), failures + 1


def plan_duty_bootstrap(
    record: ScheduledTaskRecord | None,
    *,
    now: datetime,
    lease_seconds: int,
    needs_bootstrap: bool,
) -> bool:
    """Pull ``next_run_at`` to now only for a quiet overdue cursor.

    An active failure backoff or an in-flight lease is left alone. A site with
    nothing to do (``needs_bootstrap`` false) is not pulled, so Beat does not
    tight-loop.
    """
    if not needs_bootstrap or record is None or not record.enabled:
        return False
    if failure_count(record) > 0:
        return False
    if record.next_run_at is None:
        return True
    if record.next_run_at <= now:
        return False
    remaining = (record.next_run_at - now).total_seconds()
    if remaining <= lease_seconds:
        return False
    return True


def seed_system_duties(store: Any, now: datetime) -> None:
    """Insert missing system rows and apply loop-safe volume bootstrap."""
    zone = resolve_str("schedule_timezone").value
    for duty in SYSTEM_DUTIES:
        interval = duty.interval()
        existing = store.get_by_key(duty.key)
        if existing is None:
            store.upsert(
                ScheduledTaskRecord(
                    id=_new_id(),
                    key=duty.key,
                    name=duty.name,
                    enabled=True,
                    interval_seconds=interval,
                    cron=None,
                    commitment_timezone=zone,
                    task_name=duty.task_name,
                    args_json=[],
                    kwargs_json={},
                    hidden=True,
                    locked=True,
                    undeletable=True,
                    store_only=True,
                    owner_ref=None,
                    last_run_at=now,
                    next_run_at=now,
                    created_at=now,
                    updated_at=now,
                )
            )
            continue
        updated = existing
        if duty.dynamic_interval and existing.interval_seconds != interval:
            updated = replace(existing, interval_seconds=interval, updated_at=now)
        probe = _BOOTSTRAP.get(duty.key)
        if plan_duty_bootstrap(
            updated,
            now=now,
            lease_seconds=duty.lease_seconds,
            needs_bootstrap=probe(now) if probe is not None else False,
        ):
            updated = replace(updated, next_run_at=now, updated_at=now)
        if updated is not existing:
            store.upsert(updated)


def execute_system_duty(key: str) -> dict[str, Any]:
    """Claim a short lease, run the effect with no connection held, then settle."""
    duty = duty_by_key(key)
    effect = _EFFECTS.get(key)
    if effect is None:
        raise RuntimeError(f"system duty {key} has no effect")
    claimed = _claim(duty)
    if claimed != "claim":
        return {"status": claimed}
    try:
        result = effect()
    except Exception:
        _settle(duty, success=False)
        raise
    _settle(duty, success=True)
    return {"status": "processed", "result": result}


def _claim(duty: SystemDuty) -> str:
    store = get_schedule_store()
    now = utc_now()
    record = store.get_by_key(duty.key)
    if get_settings().store_backend == "memory" or record is None:
        decision = plan_duty_claim(record, now=now)
        if decision != "claim" or record is None:
            return decision
        store.upsert(
            replace(
                record,
                next_run_at=now + timedelta(seconds=duty.lease_seconds),
                updated_at=now,
            )
        )
        return "claim"
    with session_scope() as session:
        locked = store.get_by_id(record.id, session=session, for_update=True)
        decision = plan_duty_claim(locked, now=now)
        if decision != "claim" or locked is None:
            return decision
        store.upsert(
            replace(
                locked,
                next_run_at=now + timedelta(seconds=duty.lease_seconds),
                updated_at=now,
            ),
            session=session,
        )
    return "claim"


def _settle(duty: SystemDuty, *, success: bool) -> None:
    """Settle under the same row lock as the claim when the store is persistent."""
    store = get_schedule_store()
    record = store.get_by_key(duty.key)
    if record is None:
        return
    if get_settings().store_backend == "memory":
        _write_settlement(store, duty, record, success=success)
        return
    with session_scope() as session:
        locked = store.get_by_id(record.id, session=session, for_update=True)
        if locked is None:
            return
        _write_settlement(store, duty, locked, success=success, session=session)


def _write_settlement(
    store: Any,
    duty: SystemDuty,
    record: ScheduledTaskRecord,
    *,
    success: bool,
    session: Any = None,
) -> None:
    now = utc_now()
    next_at, failures = plan_duty_settlement(
        now=now,
        interval_seconds=duty.interval(),
        failures=failure_count(record),
        success=success,
    )
    kwargs = dict(record.kwargs_json or {})
    if failures:
        kwargs[DUTY_FAILURES] = failures
    else:
        kwargs.pop(DUTY_FAILURES, None)
    store.upsert(
        replace(
            record,
            last_run_at=now if success else record.last_run_at,
            next_run_at=next_at,
            kwargs_json=kwargs,
            updated_at=now,
        ),
        session=session,
    )


def _new_id() -> str:
    import uuid

    return f"sched_{uuid.uuid4().hex[:12]}"


def _volume_bootstrap(now: datetime) -> bool:
    from backend.entity.monitoring.volume import volume_snapshot_needs_bootstrap

    return volume_snapshot_needs_bootstrap(now)


register_duty_bootstrap(VOLUME_SNAPSHOT_SCHEDULE_KEY, _volume_bootstrap)
