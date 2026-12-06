"""Pure system-duty planning: claim, settlement, and loop-safe bootstrap."""

from datetime import datetime, timedelta, timezone

from backend.worker.duties import (
    DUTY_FAILURES,
    plan_duty_bootstrap,
    plan_duty_claim,
    plan_duty_settlement,
)
from backend.worker.schedules import ScheduledTaskRecord


def _record(**kwargs) -> ScheduledTaskRecord:
    now = datetime(2026, 6, 1, tzinfo=timezone.utc)
    base = dict(
        id="sched_1",
        key="system:entity-volume-snapshot",
        name="Snapshot entity volumes",
        enabled=True,
        interval_seconds=86400,
        cron=None,
        task_name="backend.worker.tasks.snapshot_entity_volumes",
        hidden=True,
        locked=True,
        undeletable=True,
        store_only=True,
        last_run_at=now - timedelta(days=1),
        next_run_at=now + timedelta(hours=12),
        created_at=now,
        updated_at=now,
    )
    base.update(kwargs)
    return ScheduledTaskRecord(**base)


def test_claim_when_due_and_skip_when_leased():
    now = datetime(2026, 6, 2, tzinfo=timezone.utc)
    due = _record(next_run_at=now - timedelta(seconds=1))
    assert plan_duty_claim(due, now=now) == "claim"
    leased = _record(next_run_at=now + timedelta(seconds=30))
    assert plan_duty_claim(leased, now=now) == "not_due"
    assert plan_duty_claim(None, now=now) == "missing"


def test_failure_does_not_advance_a_full_interval():
    now = datetime(2026, 6, 2, tzinfo=timezone.utc)
    nxt, failures = plan_duty_settlement(
        now=now, interval_seconds=86400, failures=0, success=False
    )
    assert failures == 1
    assert nxt == now + timedelta(seconds=30)
    nxt, failures = plan_duty_settlement(
        now=now, interval_seconds=86400, failures=1, success=False
    )
    assert nxt == now + timedelta(seconds=60)
    nxt, failures = plan_duty_settlement(
        now=now, interval_seconds=86400, failures=0, success=True
    )
    assert failures == 0
    assert nxt == now + timedelta(seconds=86400)


def test_bootstrap_skips_a_site_with_nothing_to_do():
    now = datetime(2026, 6, 2, tzinfo=timezone.utc)
    record = _record(next_run_at=now + timedelta(hours=20))
    assert (
        plan_duty_bootstrap(
            record, now=now, lease_seconds=300, needs_bootstrap=False
        )
        is False
    )


def test_bootstrap_pulls_a_quiet_future_cursor_when_work_is_missing():
    now = datetime(2026, 6, 2, tzinfo=timezone.utc)
    record = _record(
        last_run_at=now - timedelta(days=1),
        next_run_at=now + timedelta(hours=12),
    )
    assert (
        plan_duty_bootstrap(
            record, now=now, lease_seconds=300, needs_bootstrap=True
        )
        is True
    )


def test_bootstrap_leaves_failure_backoff_and_active_lease():
    now = datetime(2026, 6, 2, tzinfo=timezone.utc)
    backed_off = _record(
        next_run_at=now + timedelta(seconds=60),
        kwargs_json={DUTY_FAILURES: 1},
    )
    assert (
        plan_duty_bootstrap(
            backed_off, now=now, lease_seconds=300, needs_bootstrap=True
        )
        is False
    )
    leased = _record(
        last_run_at=now - timedelta(seconds=10),
        next_run_at=now + timedelta(seconds=290),
        kwargs_json={},
    )
    assert (
        plan_duty_bootstrap(
            leased, now=now, lease_seconds=300, needs_bootstrap=True
        )
        is False
    )
    day2_leased = _record(
        last_run_at=now - timedelta(days=1),
        next_run_at=now + timedelta(seconds=290),
        kwargs_json={},
    )
    assert (
        plan_duty_bootstrap(
            day2_leased, now=now, lease_seconds=300, needs_bootstrap=True
        )
        is False
    )
