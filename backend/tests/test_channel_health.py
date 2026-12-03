"""Channel run statistics: the terminal observer, inbound counts, and health."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

os.environ["REFRAQ_STORE_BACKEND"] = "memory"
os.environ["REFRAQ_SECRETS_MASTER_KEY"] = "test-secrets-master-key"
os.environ.setdefault("CELERY_BROKER_URL", "memory://")

from backend.admin.roles import create_role, seed_roles  # noqa: E402
from backend.admin.role_store import get_role_store  # noqa: E402
from backend.admin.security import hash_password  # noqa: E402
from backend.admin.user_store import get_user_store  # noqa: E402
from backend.channel.health import (  # noqa: E402
    assemble_health,
    attention_rows,
    success_rate,
    window_bounds,
)
from backend.channel.recovery import settle_success  # noqa: E402
from backend.channel.run_store import ChannelRunRecord, get_run_store  # noqa: E402
from backend.channel.service import create_channel  # noqa: E402
from backend.channel.stats_store import (  # noqa: E402
    CountSlice,
    HealthSlices,
    RunBucket,
    RunFact,
    get_stats_store,
    run_outcome_key,
)
from backend.channel.store import ChannelRecord  # noqa: E402
from backend.core.time import UTC, utc_now  # noqa: E402
from backend.jobs.store import (  # noqa: E402
    TerminalObserver,
    _terminal_observer_lock,
    _terminal_observers,
    claim_queued,
    create_queued_job,
    get_job_store,
    mark_failed,
    mark_succeeded,
    reap_stale_occupancy,
    register_terminal_observer,
)
from backend.main import app  # noqa: E402
from backend.tests.problem import assert_problem  # noqa: E402
from backend.tests.test_channel_inbound import (  # noqa: E402
    _SECRET,
    _live,
    _token,
)

_WHEN = datetime(2026, 12, 3, 15, 30, tzinfo=UTC)


@contextmanager
def _temporary_channel_observer(observer: TerminalObserver) -> Iterator[None]:
    register_terminal_observer("channel_run", observer)
    try:
        yield
    finally:
        with _terminal_observer_lock:
            bucket = _terminal_observers.get("channel_run", [])
            _terminal_observers["channel_run"] = [
                item for item in bucket if item is not observer
            ]


def _login(client: TestClient, account: str, password: str) -> None:
    response = client.post(
        "/auth/login", json={"account": account, "password": password}
    )
    assert response.status_code == 200, response.text


@pytest.fixture()
def client() -> TestClient:
    roles = get_role_store()
    seed_roles(roles)
    admin = roles.get_by_key("super_admin")
    assert admin is not None
    get_user_store().create_user(
        account="admin",
        display_name="Admin",
        password_hash=hash_password("secret"),
        role_id=admin.id,
        status="active",
    )
    from backend.channel.channel_run import set_dispatcher
    from backend.channel.tasks import run_job

    previous = set_dispatcher(run_job)
    try:
        with TestClient(app) as test_client:
            _login(test_client, "admin", "secret")
            yield test_client
    finally:
        set_dispatcher(previous)


def _job(*, channel_id: str = "chn_stats", trigger_kind: str = "schedule"):
    return create_queued_job(
        kind="channel_run",
        input={"channel_id": channel_id, "target": "published"},
        summary="channel",
        trigger_kind=trigger_kind,
    )


def _succeeded_count() -> int:
    slices = get_stats_store().read_slices(
        channel_ids=None, since=_WHEN - timedelta(days=2), bucket="hour"
    )
    return sum(row.succeeded + row.failed + row.cancelled + row.skipped for row in slices.runs)


def test_observer_fires_once_and_skips_a_status_that_did_not_change() -> None:
    calls: list[str] = []

    def spy(record, session) -> None:
        del session
        calls.append(record.status)

    with _temporary_channel_observer(spy):
        job = _job()
        assert mark_succeeded(job.id) is not None
        assert calls == []
        assert claim_queued(job.id, claimed_by="worker-a") is not None
        done = mark_succeeded(job.id)
        assert done is not None and done.status == "succeeded"
        assert calls == ["succeeded"]
        again = mark_succeeded(job.id)
        assert again is not None and again.status == "succeeded"
        assert calls == ["succeeded"]
        assert _succeeded_count() == 1


def test_caller_session_is_forwarded_and_observer_errors_propagate() -> None:
    token = object()

    def boom(record, session) -> None:
        del record
        assert session is token
        raise RuntimeError("observer failed")

    with _temporary_channel_observer(boom):
        job = _job()
        assert claim_queued(job.id) is not None
        with pytest.raises(RuntimeError, match="observer failed"):
            mark_succeeded(job.id, session=token)
        stored = get_job_store().get(job.id)
        assert stored is not None and stored.status == "succeeded"


def test_store_owned_transition_survives_an_observer_error() -> None:
    def boom(record, session) -> None:
        del record, session
        raise RuntimeError("observer failed")

    with _temporary_channel_observer(boom):
        job = _job()
        assert claim_queued(job.id) is not None
        done = mark_succeeded(job.id)
        assert done is not None and done.status == "succeeded"


def test_fact_survives_a_discarded_run_and_keeps_write_totals() -> None:
    channel = create_channel(
        name="Kept fact",
        description=None,
        actor_user_id="usr_stats",
        actor_token_id=None,
    )
    job = _job(channel_id=channel.id)
    now = utc_now()
    get_run_store().insert_run(
        ChannelRunRecord(
            job_id=job.id,
            channel_id=channel.id,
            target="published",
            version=1,
            draft_revision=None,
            graph={
                "nodes": [
                    {"id": "n_write", "type": "write.entity", "name": "Write"},
                ],
                "edges": [],
                "settings": {"keep_succeeded_runs": False},
            },
            trigger_node_id="n_write",
            ignore_checkpoints=False,
            outcome="completed",
            failed_node_id=None,
            skipped_node_ids=[],
            created_at=now,
        )
    )
    execution = get_run_store().start_execution(job.id, "n_write")
    execution.status = "succeeded"
    execution.output = {"inserted": 4, "updated": True, "deleted": 1, "unchanged": 2}
    get_run_store().finish_execution(execution)
    assert claim_queued(job.id) is not None
    assert mark_succeeded(job.id) is not None
    slices = get_stats_store().read_slices(
        channel_ids=frozenset({channel.id}),
        since=now - timedelta(hours=1),
        bucket="hour",
    )
    assert sum(row.rows_inserted for row in slices.runs) == 4
    assert sum(row.rows_deleted for row in slices.runs) == 1
    assert sum(row.rows_unchanged for row in slices.runs) == 2
    assert sum(row.rows_updated for row in slices.runs) == 0
    run = get_run_store().get_run(job.id)
    assert run is not None
    settle_success(run)
    assert get_run_store().get_run(job.id) is None
    assert get_job_store().get(job.id) is None
    kept = get_stats_store().read_slices(
        channel_ids=frozenset({channel.id}),
        since=now - timedelta(hours=1),
        bucket="hour",
    )
    assert sum(row.succeeded for row in kept.runs) == 1


def test_worker_lost_writes_one_failed_fact() -> None:
    job = _job()
    assert claim_queued(job.id, claimed_by="worker-a") is not None
    record = get_job_store().get(job.id)
    assert record is not None
    record.locked_at = utc_now() - timedelta(hours=2)
    get_job_store().save(record)
    assert reap_stale_occupancy() == 1
    slices = get_stats_store().read_slices(
        channel_ids=frozenset({"chn_stats"}),
        since=utc_now() - timedelta(hours=1),
        bucket="hour",
    )
    assert sum(row.failed for row in slices.runs) == 1
    assert slices.errors[0].key == "JOB_WORKER_LOST"
    assert reap_stale_occupancy() == 0
    again = get_stats_store().read_slices(
        channel_ids=frozenset({"chn_stats"}),
        since=utc_now() - timedelta(hours=1),
        bucket="hour",
    )
    assert sum(row.failed for row in again.runs) == 1


def test_compact_hours_is_idempotent_and_leaves_the_open_hour() -> None:
    store = get_stats_store()
    previous = _WHEN.replace(hour=14, minute=10)
    current = _WHEN.replace(minute=20)
    store.add_fact(
        RunFact(
            job_id="job_old",
            channel_id="chn_stats",
            finished_at=previous,
            trigger_kind="schedule",
            status="succeeded",
            outcome="completed",
            duration_ms=100,
            error_code=None,
            failed_node_id=None,
            rows_inserted=0,
            rows_updated=0,
            rows_deleted=0,
            rows_unchanged=0,
        )
    )
    store.add_fact(
        RunFact(
            job_id="job_open",
            channel_id="chn_stats",
            finished_at=current,
            trigger_kind="user",
            status="failed",
            outcome=None,
            duration_ms=50,
            error_code="CHANNEL_NODE_FAILED",
            failed_node_id="n1",
            rows_inserted=0,
            rows_updated=0,
            rows_deleted=0,
            rows_unchanged=0,
        )
    )
    from backend.core.time import FixedClock, reset_clock, set_clock

    set_clock(FixedClock(_WHEN))
    try:
        assert store.compact_hours(previous - timedelta(hours=1)) == 1
        assert store.compact_hours(previous - timedelta(hours=1)) == 1
        slices = store.read_slices(
            channel_ids=frozenset({"chn_stats"}),
            since=previous.replace(minute=0),
            bucket="hour",
        )
    finally:
        reset_clock()
    by_kind = {row.trigger_kind: row for row in slices.runs}
    assert by_kind["schedule"].succeeded == 1
    assert by_kind["user"].failed == 1
    hourly = getattr(store, "_hourly")
    assert all(key[0] < _WHEN.replace(minute=0, second=0, microsecond=0) for key in hourly)


def test_maintain_seals_a_terminal_job_the_observer_missed() -> None:
    missed = _job()
    record = get_job_store().get(missed.id)
    assert record is not None
    finished = utc_now() - timedelta(days=20)
    record.status = "succeeded"
    record.started_at = finished - timedelta(seconds=3)
    record.finished_at = finished
    get_job_store().save(record)
    recent = _job(trigger_kind="user")
    recent_row = get_job_store().get(recent.id)
    assert recent_row is not None
    recent_row.status = "failed"
    recent_row.finished_at = utc_now() - timedelta(hours=1)
    recent_row.started_at = recent_row.finished_at - timedelta(seconds=1)
    get_job_store().save(recent_row)
    blank = create_queued_job(
        kind="channel_run",
        input={},
        summary="channel",
        trigger_kind="user",
    )
    blank_row = get_job_store().get(blank.id)
    assert blank_row is not None
    blank_row.status = "cancelled"
    blank_row.finished_at = utc_now() - timedelta(hours=2)
    get_job_store().save(blank_row)

    from backend.channel.stats import maintain_channel_stats

    maintain_channel_stats()
    store = get_stats_store()
    assert missed.id not in store.fact_ids([missed.id])
    assert recent.id in store.fact_ids([recent.id])
    assert blank.id not in store.fact_ids([blank.id])
    slices = store.read_slices(
        channel_ids=frozenset({"chn_stats"}),
        since=utc_now() - timedelta(days=29),
        bucket="day",
    )
    assert sum(row.succeeded for row in slices.runs) == 1
    assert sum(row.failed for row in slices.runs) == 1
    maintain_channel_stats()
    again = store.read_slices(
        channel_ids=frozenset({"chn_stats"}),
        since=utc_now() - timedelta(days=29),
        bucket="day",
    )
    assert sum(row.succeeded for row in again.runs) == 1
    assert sum(row.failed for row in again.runs) == 1


def test_unknown_status_is_not_a_success() -> None:
    assert run_outcome_key("mystery", None) == "cancelled"
    assert run_outcome_key("succeeded", "skipped") == "skipped"
    assert success_rate(3, 1) == 0.75
    assert success_rate(0, 0) is None


def test_attention_picks_one_reason() -> None:
    channels = [
        ChannelRecord(
            id="chn_streak",
            name="Streak",
            description=None,
            active=False,
            draft_graph={},
            draft_revision=1,
            draft_updated_at=_WHEN,
            created_at=_WHEN,
            updated_at=_WHEN,
            failure_streak=3,
        ),
        ChannelRecord(
            id="chn_rate",
            name="Rate",
            description=None,
            active=True,
            draft_graph={},
            draft_revision=1,
            draft_updated_at=_WHEN,
            created_at=_WHEN,
            updated_at=_WHEN,
        ),
        ChannelRecord(
            id="chn_none",
            name="None",
            description=None,
            active=True,
            draft_graph={},
            draft_revision=1,
            draft_updated_at=_WHEN,
            created_at=_WHEN,
            updated_at=_WHEN,
        ),
    ]
    rows = attention_rows(
        channels,
        {
            "chn_streak": {"succeeded": 0, "failed": 4, "cancelled": 0, "skipped": 0},
            "chn_rate": {"succeeded": 1, "failed": 2, "cancelled": 0, "skipped": 0},
            "chn_none": {"succeeded": 0, "failed": 0, "cancelled": 1, "skipped": 0},
        },
    )
    assert [row["reason"] for row in rows] == [
        "persistent_failure",
        "high_failure_rate",
        "no_success",
    ]


def test_window_bounds_are_bucket_aligned() -> None:
    since, until, bucket = window_bounds("24h", _WHEN)
    assert bucket == "hour"
    assert until == _WHEN.replace(minute=0, second=0, microsecond=0)
    assert since == until - timedelta(hours=23)
    since_day, until_day, day_bucket = window_bounds("7d", _WHEN)
    assert day_bucket == "day"
    assert until_day == _WHEN.replace(hour=0, minute=0, second=0, microsecond=0)
    assert since_day == until_day - timedelta(days=6)


def test_assemble_health_rate_and_p95() -> None:
    hour = _WHEN.replace(minute=0, second=0, microsecond=0)
    buckets = (0, 0, 0, 0, 1, 0, 0, 0, 0, 0)
    channel = ChannelRecord(
        id="chn_one",
        name="One",
        description=None,
        active=True,
        draft_graph={},
        draft_revision=1,
        draft_updated_at=_WHEN,
        created_at=_WHEN,
        updated_at=_WHEN,
    )
    body = assemble_health(
        window="24h",
        since=hour,
        until=hour,
        bucket="hour",
        channels=[channel],
        slices=HealthSlices(
            runs=(
                RunBucket(
                    bucket_start=hour,
                    channel_id="chn_one",
                    trigger_kind="schedule",
                    succeeded=1,
                    failed=1,
                    cancelled=0,
                    skipped=1,
                    duration_buckets=buckets,
                    rows_inserted=0,
                    rows_updated=0,
                    rows_deleted=0,
                    rows_unchanged=0,
                ),
            ),
            errors=(CountSlice("chn_one", "CHANNEL_NODE_FAILED", 1),),
            failed_nodes=(),
            inbound=(),
            freshness=(),
        ),
    )
    assert body["runs"]["total"] == 3
    assert body["runs"]["success_rate"] == 0.5
    assert body["runs"]["p95_duration_ms"] == 1000
    assert body["trend"][0]["failed"] == 1
    assert body["channel"] is None


def test_health_routes_permission_window_and_missing_channel(client: TestClient) -> None:
    ok = client.get("/channels/health")
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["window"] == "24h"
    assert body["channel"] is None
    assert body["bucket"] == "hour"
    created = client.post("/channels", json={"name": "Health", "description": None})
    assert created.status_code == 201, created.text
    channel_id = created.json()["channel"]["id"]
    one = client.get(f"/channels/{channel_id}/health", params={"window": "7d"})
    assert one.status_code == 200, one.text
    assert one.json()["window"] == "7d"
    assert one.json()["bucket"] == "day"
    assert one.json()["channel"]["id"] == channel_id
    bad = client.get("/channels/health", params={"window": "nope"})
    assert bad.status_code == 422
    missing = client.get("/channels/chn_missing/health")
    assert_problem(missing, status=404, code="CHANNEL_NOT_FOUND")

    with TestClient(app) as anon:
        denied = anon.get("/channels/health")
    assert denied.status_code == 401
    assert denied.json()["code"] == "AUTH_UNAUTHENTICATED"

    roles = get_role_store()
    role = create_role(
        roles,
        key="console_only",
        name="Console only",
        permissions=["console:access"],
    )
    get_user_store().create_user(
        account="outsider",
        display_name="Outsider",
        password_hash=hash_password("secret"),
        role_id=role.id,
        status="active",
    )
    with TestClient(app) as limited:
        _login(limited, "outsider", "secret")
        forbidden = limited.get("/channels/health")
    assert forbidden.status_code == 403


def _inbound_count(channel_id: str, outcome: str) -> int:
    slices = get_stats_store().read_slices(
        channel_ids=frozenset({channel_id}),
        since=utc_now() - timedelta(days=2),
        bucket="hour",
    )
    return sum(row.count for row in slices.inbound if row.key == outcome)


def test_inbound_outcomes_are_counted_once(client: TestClient) -> None:
    credential_id = _token(client)
    quiet = _live(client, "Quiet stats", "quiet-stats", credential_id)
    stopped = client.post(f"/channels/{quiet}/deactivate")
    assert stopped.status_code == 200, stopped.text
    inactive = client.post("/hooks/quiet-stats", json={})
    assert inactive.status_code == 503
    inactive_again = client.post("/hooks/quiet-stats", json={})
    assert inactive_again.status_code == 503
    assert _inbound_count(quiet, "inactive") == 2

    accepted_id = _live(client, "Accepted stats", "accepted-stats", credential_id)
    accepted = client.post(
        "/hooks/accepted-stats",
        json={},
        headers={"X-Hook-Token": _SECRET},
    )
    assert accepted.status_code == 200, accepted.text
    assert _inbound_count(accepted_id, "accepted") == 1

    missing = client.post("/hooks/missing-stats", json={})
    assert missing.status_code == 404
    fleet = get_stats_store().read_slices(
        channel_ids=None, since=utc_now() - timedelta(days=2), bucket="hour"
    )
    assert all(row.key != "missing" for row in fleet.inbound)


def test_deduplicated_replay_is_counted_once(client: TestClient) -> None:
    credential_id = _token(client)
    channel_id = _live(
        client,
        "Dedup stats",
        "dedup-stats",
        credential_id,
        event_id={"from": "body", "key": "id"},
    )
    payload = {"id": "evt-1"}
    first = client.post(
        "/hooks/dedup-stats",
        json=payload,
        headers={"X-Hook-Token": _SECRET},
    )
    assert first.status_code == 200, first.text
    second = client.post(
        "/hooks/dedup-stats",
        json=payload,
        headers={"X-Hook-Token": _SECRET},
    )
    assert second.status_code == 200, second.text
    assert _inbound_count(channel_id, "accepted") == 1
    assert _inbound_count(channel_id, "deduplicated") == 1


def test_mark_failed_observer_sees_the_new_status() -> None:
    job = _job()
    done = mark_failed(job.id, error_code="CHANNEL_NODE_FAILED", error_summary="nope")
    assert done is not None and done.status == "failed"
    slices = get_stats_store().read_slices(
        channel_ids=frozenset({"chn_stats"}),
        since=utc_now() - timedelta(hours=1),
        bucket="hour",
    )
    assert sum(row.failed for row in slices.runs) == 1
