"""Progress observations stay readable and expire without inventing freshness."""

from datetime import UTC, datetime, timedelta

from backend.metadata.mirrors.diagnostic_store import DiagnosticStore
from backend.metadata.mirrors import progress


NOW = datetime(2026, 12, 28, 5, 30, tzinfo=UTC)


def test_progress_keeps_hourly_changes_and_marks_expired_rows_stale():
    store = DiagnosticStore(memory=True, transaction=None)
    first = progress.record("mir", dict(
        observed_at=NOW.isoformat().replace("+00:00", "Z"), phase="syncing", written=10, received=10,
        total=10, total_source="scan", pending=0, data_through="2026-12-28T05:29:00Z",
        data_through_supported=True, last_change_at="2026-12-28T05:29:00Z", last_commit_at=None,
        live_changes=4, waiting_for=None, source_stalled=False, source_stall_reason=None, row_count=10,
        row_count_at=NOW.isoformat().replace("+00:00", "Z"),
    ), store=store)
    later = NOW + timedelta(minutes=1)
    second = progress.record("mir", dict(
        observed_at=later.isoformat().replace("+00:00", "Z"), phase="syncing", written=12, received=14,
        total=10, total_source="scan", pending=2, data_through="2026-12-28T05:30:00Z",
        data_through_supported=True, last_change_at=None, last_commit_at=None,
        live_changes=3, waiting_for=None, source_stalled=True, source_stall_reason="agent_stopped",
        row_count=None,
    ), store=store)
    assert first["changes_24h"] == 4
    assert second["changes_24h"] == 7
    assert len(first["hours"]) == 24 and first["hours"][-1] == {"at": "2026-12-28T05:00:00Z", "changes": 4}
    assert first["hours"][0] == {"at": "2026-12-27T06:00:00Z", "changes": 0}
    assert second["hours"][-1]["changes"] == 7
    assert second["last_change_at"] == "2026-12-28T05:29:00Z"
    assert second["row_count"] == 10
    fresh = progress.present(second, now=later, engine="mssql")
    assert fresh["stale"] is False and fresh["source_stalled"] is True
    expired = progress.present(second, now=later + timedelta(minutes=3), engine="mssql")
    assert expired["stale"] is True and expired["data_through"] is None and expired["source_stalled"] is False
    unsupported = progress.present(second, now=later, engine="postgresql")
    assert unsupported["data_through_supported"] is False
    sparse = progress.present({**second, "hours": [{"at": "2026-12-28T05:00:00Z", "changes": 0}], "changes_24h": 0},
                              now=later, engine="mssql")
    assert len(sparse["hours"]) == 24 and sparse["hours"][-1]["changes"] == 0
