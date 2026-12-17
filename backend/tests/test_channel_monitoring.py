"""Channel Monitoring: closed-form status, urgency order, and shared failure flag."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.admin.role_store import get_role_store
from backend.admin.roles import seed_roles
from backend.admin.security import hash_password
from backend.admin.user_store import UserRecord, get_user_store
from backend.channel.checkpoints import StoredCheckpoint, get_checkpoint_store
from backend.channel.channel_run import schedule_key_for
from backend.channel.monitoring import (
    assess_channel,
    assess_fleet,
    collect_channel_monitoring_signals,
)
from backend.channel.monitoring.stats_math import jeffreys_rate, separated
from backend.channel.query_stats import QueryTotals
from backend.channel.recovery import _bump_streak, settle_success
from backend.channel.stats_store import RunFact, compact_run_facts, get_stats_store
from backend.channel.store import ChannelRecord, empty_graph, get_channel_store
from backend.core.time import FixedClock, set_clock, utc_now
from backend.domain_composition import _DomainRelations
from backend.domains.records import DomainRecord
from backend.domains.store import get_domain_store, reset_domain_store
from backend.entity.changes import ChangeLogInspection, ChangePosition
from backend.main import app
from backend.worker.schedules import ScheduledTaskRecord, get_schedule_store


def _graph(trigger: str, extra: list[dict] | None = None) -> dict:
    graph = empty_graph()
    nodes: list[dict] = [{"id": "n_trigger", "type": trigger, "config": {}}]
    if extra:
        nodes.extend(extra)
    graph["nodes"] = nodes
    return graph


def _publish(
    channel_id: str,
    name: str,
    trigger: str,
    *,
    domain_id: str | None = None,
    extra: list[dict] | None = None,
) -> None:
    now = utc_now()
    store = get_channel_store()
    store.create(
        ChannelRecord(
            id=channel_id,
            name=name,
            description=None,
            active=True,
            draft_graph=_graph(trigger, extra),
            draft_revision=1,
            draft_updated_at=now,
            created_at=now,
            updated_at=now,
            domain_id=domain_id,
        )
    )
    store.publish_version(
        channel_id,
        draft_revision=1,
        published_at=now,
        published_by_user_id="usr_test",
    )


def _fact(
    channel_id: str,
    job_id: str,
    *,
    status: str = "succeeded",
    outcome: str | None = "completed",
    trigger_kind: str = "schedule",
    target: str = "published",
    retry_pending: bool = False,
    age: timedelta = timedelta(hours=1),
    error_code: str | None = None,
    version: int | None = None,
    queries: dict[str, QueryTotals] | None = None,
    updated: int = 0,
    unchanged: int = 0,
) -> None:
    get_stats_store().add_fact(
        RunFact(
            job_id=job_id,
            channel_id=channel_id,
            finished_at=utc_now() - age,
            trigger_kind=trigger_kind,
            status=status,
            outcome=outcome,
            duration_ms=1000,
            error_code=error_code,
            failed_node_id=None,
            rows_inserted=0,
            rows_updated=updated,
            rows_deleted=0,
            rows_unchanged=unchanged,
            version=version,
            target=target,
            retry_pending=retry_pending,
        ),
        queries=queries,
    )


def _successes(channel_id: str, count: int, *, age: timedelta) -> None:
    for index in range(count):
        _fact(channel_id, f"{channel_id}_ok_{index}", age=age + timedelta(minutes=index))


def _daily(channel_id: str) -> None:
    get_schedule_store().upsert(
        ScheduledTaskRecord(
            id=f"sch_{channel_id}",
            key=schedule_key_for(channel_id),
            name=channel_id,
            enabled=True,
            interval_seconds=86400,
            cron=None,
            task_name="backend.channel.tasks.run_channel",
            hidden=True,
            next_run_at=utc_now() + timedelta(hours=2),
        )
    )


def _login(client: TestClient) -> None:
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
    response = client.post("/auth/login", json={"account": "admin", "password": "secret"})
    assert response.status_code == 200, response.text


def test_write_quality_uses_current_version_matched_scheduled_runs_only() -> None:
    channel = "chn_writes"
    _publish(channel, "Orders", "trigger.scheduled")
    for job, hours, updated, unchanged in [
        ("old", 48, 800, 0),
        ("partial", 5, 0, 80),
        ("full", 3, 10, 0),
        ("recent", 2, 10, 0),
    ]:
        _fact(channel, job, version=1, age=timedelta(hours=hours), updated=updated, unchanged=unchanged)
    for job, overrides in [
        ("unknown", {"version": None}),
        ("other", {"version": 2}),
        ("draft", {"target": "draft"}),
        ("manual", {"trigger_kind": "manual"}),
        ("skipped", {"outcome": "skipped"}),
        ("failure", {"status": "failed"}),
        ("cancelled", {"status": "cancelled"}),
        ("empty", {"unchanged": 0}),
    ]:
        _fact(channel, job, **{"version": 1, "unchanged": 50, **overrides})
    now = utc_now()
    summary = assess_fleet(now=now)["items"][0]["write_quality"]
    assert summary == {
        "version": 1, "runs": 3, "updated": 20, "unchanged": 80, "matched": 100,
        "update_ratio": 0.2, "full_update_streak": 2,
    }
    detail = assess_channel(channel, now=now)
    assert detail is not None
    assert detail["write_quality"] == summary
    assert [point["updated"] for point in detail["write_trend"]] == [0, 10, 10]
    assert [run["job_id"] for run in detail["write_runs"]] == ["recent", "full", "partial"]
    assert detail["write_runs"][0]["evidence_href"] is None
    weekly = assess_channel(channel, window="7d", now=now)
    assert weekly is not None
    assert weekly["write_quality"]["updated"] == 820
    assert weekly["write_quality"]["full_update_streak"] == 2
    _fact(channel, "reset", version=1, unchanged=1, age=timedelta(minutes=2))
    assert assess_fleet(now=now)["items"][0]["write_quality"]["full_update_streak"] == 0


def test_write_quality_has_no_ratio_until_the_first_eligible_fact() -> None:
    _publish("chn_new", "Orders", "trigger.scheduled")
    _fact("chn_new", "unknown", updated=12)
    detail = assess_channel("chn_new")
    assert detail is not None
    assert detail["write_quality"]["matched"] == 0
    assert detail["write_quality"]["update_ratio"] is None
    assert detail["write_runs"] == detail["write_trend"] == []


def test_wilson_separation_uses_the_interval_not_a_fixed_share() -> None:
    assert jeffreys_rate(0, 0) == 0.5
    assert separated(20, 30, 1, 300, 3.0) is True
    assert separated(2, 40, 1, 200, 1.96) is False


def test_a_retried_failure_does_not_lower_the_terminal_success_rate() -> None:
    finished = utc_now() - timedelta(minutes=5)
    buckets = compact_run_facts(
        [
            RunFact(
                job_id="job_retry",
                channel_id="chn",
                finished_at=finished,
                trigger_kind="schedule",
                status="failed",
                outcome=None,
                duration_ms=1000,
                error_code="WRITE_FAILED",
                failed_node_id="n_write",
                rows_inserted=0,
                rows_updated=0,
                rows_deleted=0,
                rows_unchanged=0,
                retry_pending=True,
            ),
            RunFact(
                job_id="job_ok",
                channel_id="chn",
                finished_at=finished,
                trigger_kind="schedule",
                status="succeeded",
                outcome="completed",
                duration_ms=1000,
                error_code=None,
                failed_node_id=None,
                rows_inserted=1,
                rows_updated=0,
                rows_deleted=0,
                rows_unchanged=0,
            ),
        ]
    )
    assert buckets[0].retried == 1
    assert buckets[0].failed == 0
    assert buckets[0].error_counts == ()


def test_recovered_history_stays_out_of_the_current_posture() -> None:
    _publish("chn_back", "Recovered", "trigger.manual")
    _successes("chn_back", 8, age=timedelta(hours=2))
    _fact(
        "chn_back",
        "chn_back_fail",
        status="failed",
        outcome=None,
        age=timedelta(hours=30),
        error_code="WRITE_FAILED",
    )
    day = assess_fleet(window="24h", limit=None)
    month = assess_fleet(window="30d", limit=None)
    assert day["posture"]["unhealthy"] == 0
    assert month["posture"]["unhealthy"] == 0
    assert day["items"][0]["overall_status"] == "healthy"
    assert month["items"][0]["overall_status"] == "healthy"
    assert day["totals"]["failed"] == 0
    assert month["totals"]["failed"] == 1
    replay = assess_fleet(window="30d", had_failures=True, limit=None)
    assert replay["posture"]["unhealthy"] == 0
    assert replay["items"][0]["channel_id"] == "chn_back"
    assert replay["items"][0]["overall_status"] == "healthy"


def test_fleet_orders_by_urgency_then_how_long_the_issue_has_lasted() -> None:
    _publish("chn_9", "Older outage", "trigger.scheduled")
    _publish("chn_1", "Newer outage", "trigger.scheduled")
    _publish("chn_8", "Blip", "trigger.manual")
    _publish("chn_2", "Quiet", "trigger.manual")
    now = utc_now()
    get_channel_store().create(
        ChannelRecord(
            id="chn_0",
            name="Draft only",
            description=None,
            active=True,
            draft_graph=_graph("trigger.manual"),
            draft_revision=1,
            draft_updated_at=now,
            created_at=now,
            updated_at=now,
        )
    )
    _daily("chn_9")
    _daily("chn_1")
    _successes("chn_9", 28, age=timedelta(hours=12))
    _successes("chn_1", 28, age=timedelta(hours=3))
    _successes("chn_8", 28, age=timedelta(hours=3))
    _fact("chn_2", "chn_2_ok")
    _fact(
        "chn_9",
        "chn_9_fail",
        status="failed",
        outcome=None,
        age=timedelta(hours=10),
        error_code="WRITE_FAILED",
    )
    _fact(
        "chn_1",
        "chn_1_fail",
        status="failed",
        outcome=None,
        age=timedelta(minutes=20),
        error_code="WRITE_FAILED",
    )
    _fact(
        "chn_8",
        "chn_8_fail",
        status="failed",
        outcome=None,
        age=timedelta(minutes=30),
        error_code="WRITE_FAILED",
    )
    for channel_id in ("chn_9", "chn_1", "chn_8"):
        record = get_channel_store().get(channel_id)
        assert record is not None
        record.failure_streak = 1
        get_channel_store().save(record)

    fleet = assess_fleet(window="24h", limit=None)
    assert [item["channel_id"] for item in fleet["items"]] == [
        "chn_9",
        "chn_1",
        "chn_8",
        "chn_2",
        "chn_0",
    ]
    assert [item["overall_status"] for item in fleet["items"]] == [
        "unhealthy",
        "unhealthy",
        "attention",
        "healthy",
        "unknown",
    ]
    assert fleet["items"][0]["primary_reason_code"] == "PERSISTENT_FAILURE"
    assert fleet["items"][2]["primary_reason_code"] == "LATEST_RUN_FAILED"
    signals = collect_channel_monitoring_signals(
        UserRecord(
            id="usr",
            account="ops",
            display_name="Ops",
            password_hash=None,
            role_id=None,
            status="active",
        ),
        frozenset({"channel:read"}),
    )
    assert signals[0]["code"] == "PERSISTENT_FAILURE"
    assert signals[0]["href"] == "/console/monitoring/channels/chn_9"


def test_draft_runs_and_child_runs_stay_out_of_the_fleet_rate() -> None:
    _publish("chn_mix", "Mixed", "trigger.manual")
    _fact("chn_mix", "root_ok")
    _fact(
        "chn_mix",
        "draft_fail",
        status="failed",
        outcome=None,
        target="draft",
        error_code="WRITE_FAILED",
    )
    _fact(
        "chn_mix",
        "child_fail",
        status="failed",
        outcome=None,
        trigger_kind="subchannel",
        error_code="WRITE_FAILED",
    )
    _fact(
        "chn_mix",
        "error_fail",
        status="failed",
        outcome=None,
        trigger_kind="error",
        error_code="WRITE_FAILED",
    )
    fleet = assess_fleet(window="24h", limit=None)
    assert fleet["totals"]["succeeded"] == 1
    assert fleet["totals"]["failed"] == 0
    assert fleet["totals"]["success_rate"] == 1.0
    detail = assess_channel("chn_mix", window="24h")
    assert detail is not None
    assert detail["draft_runs"] == 1
    assert detail["success_rate"] == 1.0
    assert detail["retried"] == 0


def test_self_heal_counts_as_retried_on_the_channel_row() -> None:
    _publish("chn_heal", "Heal", "trigger.manual")
    _fact(
        "chn_heal",
        "heal_retry",
        status="failed",
        outcome=None,
        retry_pending=True,
        error_code="WRITE_FAILED",
    )
    _fact("chn_heal", "heal_ok")
    detail = assess_channel("chn_heal", window="24h")
    assert detail is not None
    assert detail["retried"] == 1
    assert detail["failed"] == 0
    assert detail["success_rate"] == 1.0
    assert detail["overall_status"] == "healthy"


@pytest.mark.parametrize(
    ("bound", "partial", "remaining"),
    [(4, False, 0), (4, True, 1), (6, True, 3), (6, False, 2)],
)
def test_checkpoint_lag_includes_the_unfinished_commit(
    monkeypatch: pytest.MonkeyPatch, bound: int, partial: bool, remaining: int
) -> None:
    _publish(
        "chn_cp",
        "Incremental",
        "trigger.manual",
        extra=[
            {
                "id": "n_read",
                "type": "read.changes",
                "config": {"entity_id": "ent_idle"},
            }
        ],
    )
    old = utc_now() - timedelta(days=40)

    def _points(_ids: list[str]) -> list[StoredCheckpoint]:
        return [
            StoredCheckpoint(
                channel_id="chn_cp",
                node_id="n_read",
                stream="ent_idle",
                position=ChangePosition(commit_seq=4, seq=1),
                updated_at=old,
            )
        ]

    monkeypatch.setattr(get_checkpoint_store(), "list_for_channels", _points)

    def _logs(entity_ids: list[str], *, cursors) -> dict[str, ChangeLogInspection]:
        position = ChangePosition(commit_seq=4, seq=1)
        assert entity_ids == ["ent_idle"]
        assert cursors == {("ent_idle", position)}
        return {
            "ent_idle": ChangeLogInspection(
                recording=True,
                purge_mark=None,
                capture_bound=bound,
                partial=frozenset([position]) if partial else frozenset(),
            )
        }

    monkeypatch.setattr("backend.channel.monitoring.service.inspect_change_logs", _logs)
    detail = assess_channel("chn_cp")
    assert detail is not None
    assert detail["unconsumed"] == remaining
    checkpoint = next(item for item in detail["pillars"] if item["pillar"] == "checkpoint")
    assert checkpoint["status"] == ("attention" if remaining else "healthy")
    assert checkpoint["reason_code"] == ("CHECKPOINT_STALLED" if remaining else "OK")


def _reader(
    node_id: str, kind: str = "read.changes", entity: str = "{{ self.trigger.output.entity_id }}"
) -> dict:
    return {"id": node_id, "type": kind, "config": {"entity_id": entity}}


def _home_codes() -> list[str]:
    viewer = UserRecord(
        id="usr", account="ops", display_name="Ops", password_hash=None, role_id=None, status="active"
    )
    return [
        item["code"]
        for item in collect_channel_monitoring_signals(viewer, frozenset({"channel:read"}))
    ]


@pytest.mark.parametrize("kind", ["read.changes", "volume.changes_dataset"])
def test_template_inspects_only_durable_streams_of_the_published_node(
    monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    _publish("child", "Child", "trigger.subchannel", extra=[_reader("changes", kind)])
    _publish("other", "Other", "trigger.manual", extra=[_reader("changes", entity="ent_a")])
    store = get_checkpoint_store()
    store.advance("child", "changes", "ent_b", ChangePosition(5, 8))
    store.advance("child", "changes", "ent_a", ChangePosition(3, 4))
    store.advance("child", "removed", "ent_removed", ChangePosition(7, 9))
    store.advance("other", "changes", "ent_a", ChangePosition(3, 4))
    store.advance("other", "changes", "ent_previous", ChangePosition(1, 2))
    calls = []

    def _logs(ids, *, cursors):
        calls.append((ids, cursors))
        bounds = {"ent_a": 3, "ent_b": 5}
        return {key: ChangeLogInspection(key in bounds, None, bounds.get(key, 0)) for key in ids}

    monkeypatch.setattr("backend.channel.monitoring.service.inspect_change_logs", _logs)
    rows = assess_fleet()["items"]
    assert calls == [
        (["ent_a", "ent_b"], {("ent_a", ChangePosition(3, 4)), ("ent_b", ChangePosition(5, 8))})
    ]
    assert [item["unconsumed"] for item in rows] == [0, 0]
    assert _home_codes() == []
    child = assess_channel("child")
    assert child is not None
    assert child["overall_status"] == "healthy"
    assert child["checkpoints"][0]["entity_id"] == "ent_a"


def test_template_without_a_stream_is_unknown_until_a_real_binding_is_available(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _publish("child", "Child", "trigger.subchannel", extra=[_reader("unresolved")])
    calls = []

    def _logs(ids, *, cursors):
        calls.append((ids, cursors))
        return {"ent_fixed": ChangeLogInspection(True, None, 0)}

    monkeypatch.setattr("backend.channel.monitoring.service.inspect_change_logs", _logs)
    child = assess_channel("child")
    assert child is not None
    reading = next(p for p in child["pillars"] if p["pillar"] == "checkpoint")
    assert (reading["status"], reading["reason_code"]) == ("unknown", "NO_CHECKPOINT_STREAM")
    assert child["checkpoints"] == []
    assert child["unconsumed"] is None
    assert _home_codes() == []
    assert calls == []

    _publish(
        "mixed",
        "Mixed",
        "trigger.manual",
        extra=[_reader("unresolved"), _reader("fixed", entity="ent_fixed")],
    )
    mixed = assess_channel("mixed")
    assert mixed is not None
    assert calls == [(["ent_fixed"], set())]
    assert mixed["checkpoints"][0]["entity_id"] == "ent_fixed"
    assert mixed["unconsumed"] == 0


@pytest.mark.parametrize("outcome", ["completed", "skipped"])
def test_template_lag_depends_on_stream_age_even_after_another_run(
    monkeypatch: pytest.MonkeyPatch, outcome: str
) -> None:
    clock = FixedClock(utc_now())
    set_clock(clock)
    _publish("child", "Child", "trigger.subchannel", extra=[_reader("changes")])
    store = get_checkpoint_store()
    store.advance("child", "changes", "ent_a", ChangePosition(1, 1))
    clock.advance(timedelta(seconds=1))
    store.advance("child", "changes", "ent_b", ChangePosition(3, 4))
    _fact("child", "later", age=timedelta(), trigger_kind="subchannel", outcome=outcome)

    def _logs(ids, *, cursors):
        return {
            "ent_a": ChangeLogInspection(True, None, 1, frozenset({ChangePosition(1, 1)})),
            "ent_b": ChangeLogInspection(True, None, 3),
        }

    monkeypatch.setattr("backend.channel.monitoring.service.inspect_change_logs", _logs)
    fresh = assess_channel("child")
    assert fresh is not None
    assert fresh["unconsumed"] == 1
    reading = next(p for p in fresh["pillars"] if p["pillar"] == "checkpoint")
    assert reading["reason_code"] == "OK"

    clock.advance(timedelta(minutes=5))
    stalled = assess_channel("child")
    assert stalled is not None
    assert stalled["primary_reason_code"] == "CHECKPOINT_STALLED"
    assert stalled["checkpoints"][0]["entity_id"] == "ent_a"
    assert stalled["unconsumed"] == 1


@pytest.mark.parametrize(
    ("state", "reason", "lag"),
    [
        (ChangeLogInspection(False, None, 0), "CHANGE_LOG_OFF", None),
        (ChangeLogInspection(True, ChangePosition(2, 5), 5), "CHECKPOINT_BEHIND_PURGE", 3),
    ],
)
def test_template_reports_the_worst_real_stream_in_detail_fleet_and_home(
    monkeypatch: pytest.MonkeyPatch, state: ChangeLogInspection, reason: str, lag: int | None
) -> None:
    _publish("child", "Child", "trigger.subchannel", extra=[_reader("changes")])
    store = get_checkpoint_store()
    store.advance("child", "changes", "ent_a", ChangePosition(1, 1))
    store.advance("child", "changes", "ent_b", ChangePosition(2, 4))

    def _logs(ids, *, cursors):
        return {"ent_a": ChangeLogInspection(True, None, 1), "ent_b": state}

    monkeypatch.setattr("backend.channel.monitoring.service.inspect_change_logs", _logs)
    detail = assess_channel("child")
    assert detail is not None
    reading = next(p for p in detail["pillars"] if p["pillar"] == "checkpoint")
    assert reading["reason_code"] == reason
    assert reading["detail"]["entity_id"] == "ent_b"
    assert detail["checkpoints"] == [reading["detail"]]
    assert detail["unconsumed"] == lag
    row = assess_fleet(pillar="checkpoint")["items"][0]
    assert row["primary_reason_code"] == reason
    assert row["unconsumed"] == lag
    assert _home_codes() == [reason]


def test_checkpoint_inspection_batches_distinct_positions(monkeypatch: pytest.MonkeyPatch) -> None:
    nodes = [
        _reader("n_read", entity="ent_shared"),
        _reader("n_data", "volume.changes_dataset", entity="ent_shared"),
        _reader("n_dynamic"),
    ]
    _publish("chn_shared", "Shared", "trigger.manual", extra=nodes)
    for node in nodes[:2]:
        get_checkpoint_store().advance(
            "chn_shared", node["id"], "ent_shared", ChangePosition(commit_seq=3, seq=1)
        )
    get_checkpoint_store().advance("chn_shared", "n_dynamic", "ent_shared", ChangePosition(3, 2))
    calls = []

    def _logs(ids, *, cursors):
        calls.append((ids, cursors))
        return {"ent_shared": ChangeLogInspection(True, None, 3)}

    monkeypatch.setattr("backend.channel.monitoring.service.inspect_change_logs", _logs)
    result = assess_channel("chn_shared")
    assert result is not None
    assert result["checkpoints"][0]["node_id"] == "n_read"
    assert calls == [
        (["ent_shared"], {("ent_shared", ChangePosition(3, 1)), ("ent_shared", ChangePosition(3, 2))})
    ]


@pytest.mark.parametrize("stored", [True, False])
def test_purge_invalidates_only_an_existing_earlier_checkpoint(
    monkeypatch: pytest.MonkeyPatch, stored: bool
) -> None:
    _publish(
        "chn_purge",
        "Purged",
        "trigger.manual",
        extra=[
            {
                "id": "n_read",
                "type": "read.changes",
                "config": {"entity_id": "ent_purge"},
            }
        ],
    )
    if stored:
        get_checkpoint_store().advance(
            "chn_purge", "n_read", "ent_purge", ChangePosition(commit_seq=9, seq=1)
        )

    def _logs(_ids: list[str], *, cursors) -> dict[str, ChangeLogInspection]:
        return {
            "ent_purge": ChangeLogInspection(
                recording=True,
                purge_mark=ChangePosition(commit_seq=9, seq=2),
                capture_bound=9,
            )
        }

    monkeypatch.setattr("backend.channel.monitoring.service.inspect_change_logs", _logs)
    detail = assess_channel("chn_purge")
    assert detail is not None
    if stored:
        assert detail["overall_status"] == "unhealthy"
        assert detail["primary_reason_code"] == "CHECKPOINT_BEHIND_PURGE"
    else:
        reading = next(p for p in detail["pillars"] if p["pillar"] == "checkpoint")
        assert reading["reason_code"] == "CHECKPOINT_STALLED"


def test_an_unreachable_change_log_stays_unknown_and_http_200(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _publish(
        "chn_down",
        "Unreachable",
        "trigger.manual",
        extra=[
            {
                "id": "n_read",
                "type": "read.changes",
                "config": {"entity_id": "ent_down"},
            }
        ],
    )

    def _logs(_ids: list[str], *, cursors) -> dict[str, ChangeLogInspection]:
        raise RuntimeError("entity database down")

    monkeypatch.setattr("backend.channel.monitoring.service.inspect_change_logs", _logs)
    detail = assess_channel("chn_down")
    assert detail is not None
    checkpoint = next(item for item in detail["pillars"] if item["pillar"] == "checkpoint")
    assert checkpoint["status"] == "unknown"
    assert checkpoint["reason_code"] == "CHANGE_LOG_UNREACHABLE"
    with TestClient(app) as client:
        _login(client)
        response = client.get("/channels/monitoring/chn_down")
    assert response.status_code == 200, response.text
    body = response.json()
    found = next(item for item in body["pillars"] if item["pillar"] == "checkpoint")
    assert found["reason_code"] == "CHANGE_LOG_UNREACHABLE"


def test_settlement_writes_runs_unhealthy_for_the_list_and_the_domain_graph() -> None:
    reset_domain_store()
    now = utc_now()
    get_domain_store().create(
        DomainRecord(
            id="dom_ops",
            name="Ops",
            name_key="ops",
            description=None,
            parent_id=None,
            sort_order=0,
            created_at=now,
            updated_at=now,
        )
    )
    _publish("chn_daily", "Daily", "trigger.scheduled", domain_id="dom_ops")
    _daily("chn_daily")
    _successes("chn_daily", 28, age=timedelta(hours=2))
    _fact(
        "chn_daily",
        "chn_daily_fail",
        status="failed",
        outcome=None,
        age=timedelta(minutes=10),
        error_code="WRITE_FAILED",
    )
    _bump_streak("chn_daily")
    stored = get_channel_store().get("chn_daily")
    assert stored is not None
    assert stored.failure_streak == 1
    assert stored.runs_unhealthy is True
    failing, total = get_channel_store().list_channels(
        q=None, active=None, health="failing", limit=20, offset=0
    )
    assert total == 1
    assert failing[0].id == "chn_daily"
    decoy_now = utc_now()
    get_channel_store().create(
        ChannelRecord(
            id="chn_streak_only",
            name="Streak only",
            description=None,
            active=True,
            draft_graph=_graph("trigger.manual"),
            draft_revision=1,
            draft_updated_at=decoy_now,
            created_at=decoy_now,
            updated_at=decoy_now,
            failure_streak=5,
            runs_unhealthy=False,
            domain_id="dom_ops",
        )
    )
    _ids, failing_total = get_channel_store().list_channels(
        q=None, active=None, health="failing", limit=20, offset=0
    )
    assert failing_total == 1
    relations = _DomainRelations().build_relations(
        UserRecord(
            id="usr",
            account="ops",
            display_name="Ops",
            password_hash=None,
            role_id=None,
            status="active",
        ),
        domain_ids=frozenset({"dom_ops"}),
        include_entities=False,
        include_channels=True,
        include_isolated=True,
    )
    flags = {item["id"]: item["persistently_failing"] for item in relations["channels"]}
    assert flags["chn_daily"] is True
    assert flags["chn_streak_only"] is False
    _total, by_state, _triggers = get_channel_store().facet_summary()
    assert by_state["failing"] == 1
    settle_success(
        SimpleNamespace(
            channel_id="chn_daily",
            target="published",
            outcome="completed",
            job_id=None,
            stop_at_node_id=None,
            checkpoint_proposals=None,
        )
    )
    cleared = get_channel_store().get("chn_daily")
    assert cleared is not None
    assert cleared.failure_streak == 0
    assert cleared.runs_unhealthy is False


def test_a_runs_unhealthy_evaluation_failure_does_not_persist_the_streak(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _publish("chn_eval", "Eval", "trigger.manual")

    def _boom(_record: ChannelRecord, **_kwargs: object) -> bool:
        raise RuntimeError("stats down")

    monkeypatch.setattr("backend.channel.monitoring.evaluate_runs_unhealthy", _boom)
    with pytest.raises(RuntimeError, match="stats down"):
        _bump_streak("chn_eval")
    stored = get_channel_store().get("chn_eval")
    assert stored is not None
    assert stored.failure_streak == 0
    assert stored.runs_unhealthy is False


def test_an_entity_assessment_failure_is_not_an_empty_link_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.channel.store import ChannelEntityRef

    _publish("chn_ent", "Linked", "trigger.manual")
    user = UserRecord(
        id="usr_ent",
        account="ops",
        display_name="Ops",
        password_hash=None,
        role_id=None,
        status="active",
    )

    def _refs(*_args: object, **_kwargs: object) -> list[ChannelEntityRef]:
        return [
            ChannelEntityRef(
                channel_id="chn_ent",
                scope="published",
                entity_id="ent_a",
                role="write",
            )
        ]

    def _boom(*_args: object, **_kwargs: object) -> object:
        raise RuntimeError("entity monitor down")

    monkeypatch.setattr(get_channel_store(), "list_entity_refs", _refs)
    monkeypatch.setattr(
        "backend.channel.monitoring.service.viewer_for",
        lambda _user: SimpleNamespace(visible_entity_ids=frozenset({"ent_a"})),
    )
    monkeypatch.setattr("backend.channel.monitoring.service.assess_entity", _boom)
    with pytest.raises(RuntimeError, match="entity monitor down"):
        assess_channel("chn_ent", user=user)


def test_assess_fleet_avoids_duplicate_slice_and_fact_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.channel.stats_store import get_stats_store

    _publish("chn_reads", "Reads", "trigger.manual")
    real_store = get_stats_store()
    slice_calls: list[tuple[datetime, str]] = []
    fact_calls: list[datetime] = []

    class _CountingStats:
        query_summaries = real_store.query_summaries

        def read_slices(
            self,
            *,
            channel_ids: frozenset[str] | None,
            since: datetime,
            bucket: str,
        ):
            slice_calls.append((since, bucket))
            return real_store.read_slices(
                channel_ids=channel_ids, since=since, bucket=bucket
            )

        def list_facts(
            self, *, since: datetime, channel_ids: frozenset[str] | None
        ):
            fact_calls.append(since)
            return real_store.list_facts(since=since, channel_ids=channel_ids)

    monkeypatch.setattr("backend.channel.monitoring.service.get_stats_store", lambda: _CountingStats())

    for window in ("30d", "24h"):
        slice_calls.clear()
        fact_calls.clear()
        assess_fleet(window=window, now=datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc))
        assert len(slice_calls) == 2
        assert fact_calls == []

    slice_calls.clear()
    fact_calls.clear()
    assess_fleet(window="7d", now=datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc))
    assert len(slice_calls) == 3
    assert fact_calls == []


def test_assess_fleet_and_signals_share_evaluation_and_project_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.admin.user_store import UserRecord
    from backend.channel.monitoring.service import collect_channel_monitoring_signals
    from backend.channel.stats_store import get_stats_store

    _publish("chn_shared", "Shared", "trigger.manual")
    real_store = get_stats_store()
    slice_calls: list[tuple[datetime, str]] = []

    class _CountingStats:
        query_summaries = real_store.query_summaries

        def read_slices(
            self,
            *,
            channel_ids: frozenset[str] | None,
            since: datetime,
            bucket: str,
        ):
            slice_calls.append((since, bucket))
            return real_store.read_slices(
                channel_ids=channel_ids, since=since, bucket=bucket
            )

    monkeypatch.setattr(
        "backend.channel.monitoring.service.get_stats_store",
        lambda: _CountingStats(),
    )

    user = UserRecord(
        id="u_shared",
        account="u_shared",
        display_name="Shared",
        password_hash="x",
        role_id=None,
        status="active",
    )

    fleet_30d = assess_fleet(window="30d", limit=10)
    signals = collect_channel_monitoring_signals(user, frozenset({"channel:read"}))
    fleet_24h = assess_fleet(window="24h", limit=10)

    assert len(slice_calls) == 2
    assert fleet_30d["window"] == "30d"
    assert fleet_24h["window"] == "24h"
    assert fleet_30d["generated_at"] == fleet_24h["generated_at"]
    assert isinstance(signals, list)


def test_monitoring_returns_empty_query_metrics_without_retained_queries() -> None:
    _publish("empty", "Empty", "trigger.manual")
    now = utc_now()
    fleet = assess_fleet(now=now)
    detail = assess_channel("empty", now=now)
    assert detail is not None
    assert detail["query_since"] == fleet["query_since"]
    assert detail["query_performance"] == fleet["items"][0]["query_performance"]
    assert detail["query_performance"]["query_count"] == 0
    assert detail["query_performance"]["temp_written_bytes"] is None
    assert detail["query_nodes"] == detail["query_runs"] == []


def test_query_sort_keeps_health_ties_and_ranks_measured_zero_before_missing() -> None:
    for name in ("a", "b", "c"):
        _publish(name, name, "trigger.manual")
    zero = QueryTotals(query_count=1, measured_count=1)
    _fact("a", "no-query", version=1)
    _fact("b", "success", version=1, queries={"read": zero})
    _fact("c", "failure", version=1, status="failed", queries={"read": zero})
    _bump_streak("c")
    now = utc_now()
    assert [item["channel_id"] for item in assess_fleet(now=now)["items"]] == ["c", "a", "b"]
    for sort in ("duration", "spill"):
        fleet = assess_fleet(now=now, query_sort=sort)
        assert [item["channel_id"] for item in fleet["items"]] == ["c", "b", "a"]


def test_query_costs_are_versioned_filtered_before_paging_and_exclude_drafts() -> None:
    for name in ("a", "b", "c"):
        _publish(name, name, "trigger.manual")
    slow = QueryTotals(1, 6050, 6050, 1, 5, 0)
    zero = QueryTotals(1, 300, 300, 0, 5, 1)
    spill = QueryTotals(1, 200, 200, 0, 5, 1, 0, 4096)
    _fact("a", "old", version=1, queries={"read": spill})
    _fact("a", "new", version=2, queries={"read": zero})
    _fact("a", "draft", target="draft", queries={"read": slow})
    _fact("b", "unknown", status="failed", version=1, queries={"lookup": slow})
    _fact("c", "zero", version=1, queries={"read": zero})
    _fact("c", "prior", age=timedelta(days=10), queries={"read": spill})
    now = utc_now()
    by_time = assess_fleet(now=now, query_sort="duration", limit=1)
    assert by_time["items"][0]["channel_id"] == "b"
    assert by_time["items"][0]["query_performance"]["temp_written_bytes"] is None
    by_spill = assess_fleet(now=now, query_sort="spill", window="30d")
    assert [row["channel_id"] for row in by_spill["items"]] == ["a", "c", "b"]
    assert by_spill["items"][1]["query_performance"]["temp_written_bytes"] == 0
    assert assess_fleet(now=now, query_filter="slow")["total"] == 1
    assert assess_fleet(now=now, query_filter="spill")["total"] == 1
    detail = assess_channel("a", now=now)
    assert detail is not None
    assert detail["query_performance"] == by_spill["items"][0]["query_performance"]
    assert detail["query_performance"]["query_count"] == 2
    assert [node["version"] for node in detail["query_nodes"]] == [1, 2]
    assert all(run["evidence_href"] is None for run in detail["query_runs"])
    with TestClient(app) as client:
        url = "/channels/monitoring?query_filter=spill&query_sort=duration"
        assert client.get(url).status_code == 401
        _login(client)
        assert client.get(url).json()["items"][0]["channel_id"] == "a"
        assert client.get("/channels/monitoring?query_sort=sql").status_code == 422
