"""Unit tests for entity_access_hourly rollup and stitched count_calls_by_entity."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from backend.entity.access.records import AccessLogRecord
from backend.entity.access.store import MemoryAccessStore


def _log(log_id: str, entity_id: str, created_at: datetime, *, verb: str = "query") -> AccessLogRecord:
    return AccessLogRecord(
        id=log_id,
        created_at=created_at,
        user_id="user_1",
        pat_id=None,
        request_id=None,
        entity_id=entity_id,
        verb=verb,
        effective_grant_ids=(),
        narrowing=None,
        view_name=None,
        policy_revision=1,
        row_count=1,
        outcome_code="OK",
        preview_subject_user_id=None,
        duration_ms=5,
        sql_sha256=None,
        statement_summary=None,
        surface="data_api",
        query_shape=None,
    )


def test_roll_hourly_idempotent_and_respects_grace() -> None:
    store = MemoryAccessStore()
    t0 = datetime(2026, 12, 10, 10, 15, tzinfo=timezone.utc)
    t1 = datetime(2026, 12, 10, 11, 20, tzinfo=timezone.utc)
    t2 = datetime(2026, 12, 10, 12, 2, tzinfo=timezone.utc)
    store.append_log(_log("l1", "ent_a", t0))
    store.append_log(_log("l2", "ent_a", t0 + timedelta(minutes=5)))
    store.append_log(_log("l3", "ent_a", t1))
    store.append_log(_log("l4", "ent_a", t2))

    # At 12:03, grace (5m) puts upper bound at 11:00 (11:58 truncated), so hour 10 is rolled, 11 is not.
    rolled = store.roll_hourly(now=datetime(2026, 12, 10, 12, 3, tzinfo=timezone.utc))
    assert rolled == 1
    assert store._rolled_through == datetime(2026, 12, 10, 11, 0, tzinfo=timezone.utc)
    assert store.count_calls_by_entity(["ent_a"], since=datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)) == {"ent_a": 4}

    # Re-running at same time is a no-op and keeps counts exact.
    assert store.roll_hourly(now=datetime(2026, 12, 10, 12, 3, tzinfo=timezone.utc)) == 0
    assert store.count_calls_by_entity(["ent_a"], since=datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)) == {"ent_a": 4}

    # At 12:10, hour 11 is past grace and rolls up; hour 12 stays in raw tail.
    assert store.roll_hourly(now=datetime(2026, 12, 10, 12, 10, tzinfo=timezone.utc)) == 1
    assert store._rolled_through == datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
    assert store.count_calls_by_entity(["ent_a"], since=datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)) == {"ent_a": 4}


def test_count_calls_by_entity_hour_aligned_and_lagging_watermark() -> None:
    store = MemoryAccessStore()
    # Logs at 10:15 (partial hour at since=10:20), 10:45 (same partial hour), 11:30 (rolled), 12:10 (tail)
    store.append_log(_log("l1", "ent_a", datetime(2026, 12, 10, 10, 15, tzinfo=timezone.utc)))
    store.append_log(_log("l2", "ent_a", datetime(2026, 12, 10, 10, 45, tzinfo=timezone.utc)))
    store.append_log(_log("l3", "ent_a", datetime(2026, 12, 10, 11, 30, tzinfo=timezone.utc)))

    # Roll up through 12:00
    store.roll_hourly(now=datetime(2026, 12, 10, 12, 10, tzinfo=timezone.utc))
    store.append_log(_log("l4", "ent_a", datetime(2026, 12, 10, 12, 10, tzinfo=timezone.utc)))

    # since=10:20 -> ceil_hour=11:00, so hour 10 bucket is excluded; hour 11 (1) + tail >= 12:00 (1) = 2.
    assert store.count_calls_by_entity(
        ["ent_a"], since=datetime(2026, 12, 10, 10, 20, tzinfo=timezone.utc)
    ) == {"ent_a": 2}

    # Exact hour boundary since=10:00 includes hour 10 bucket -> 2 + 1 + 1 = 4.
    assert store.count_calls_by_entity(
        ["ent_a"], since=datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc)
    ) == {"ent_a": 4}

    # If watermark lags behind since (e.g. since=12:05 > rolled_through=12:00), tail reads from since.
    assert store.count_calls_by_entity(
        ["ent_a"], since=datetime(2026, 12, 10, 12, 5, tzinfo=timezone.utc)
    ) == {"ent_a": 1}


def test_delete_logs_before_prunes_hourly_rollup() -> None:
    store = MemoryAccessStore()
    store.append_log(_log("old", "ent_a", datetime(2026, 12, 1, 10, 15, tzinfo=timezone.utc)))
    store.append_log(_log("new", "ent_a", datetime(2026, 12, 10, 10, 15, tzinfo=timezone.utc)))
    store.roll_hourly(now=datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc))
    assert len(store._hourly) == 2

    removed = store.delete_logs_before(datetime(2026, 12, 5, 0, 0, tzinfo=timezone.utc))
    assert removed == 1
    assert len(store._hourly) == 1
    assert store.count_calls_by_entity(["ent_a"], since=datetime(2026, 11, 30, 0, 0, tzinfo=timezone.utc)) == {"ent_a": 1}
