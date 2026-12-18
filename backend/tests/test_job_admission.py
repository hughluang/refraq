"""Interface-level tests for platform Job admission and worker control-lane isolation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from backend.channel.channel_run import (
    mint_followup_run,
    mint_inbound_run,
    mint_on_demand_run,
    mint_scheduled_run,
    mint_subchannel_run,
    set_dispatcher,
)
from backend.channel.store import ChannelRecord, get_channel_store, reset_channel_store
from backend.core.config import reset_settings_cache
from backend.core.runtime import channel_admission_caps
from backend.core.time import utc_now
from backend.jobs.admission import sweep_admitted_jobs
from backend.jobs.api import should_revoke_queued_delivery
from backend.jobs.store import (
    claim_queued,
    get_job_store,
    mark_cancelled,
    mark_failed,
    mark_succeeded,
    new_job_id,
    register_terminal_observer,
    reset_job_store,
)
from backend.worker.app import celery_app
from backend.worker.control_lane import (
    CONTROL_QUEUE,
    CONTROL_TASK_NAMES,
    CONTROL_TASK_ROUTES,
    HEAVY_QUEUE,
)
from backend.worker.parameters import assemble_system_parameters


@pytest.fixture(autouse=True)
def _memory_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("REFRAQ_STORE_BACKEND", "memory")
    reset_settings_cache()
    assemble_system_parameters()
    reset_channel_store()
    reset_job_store()
    yield
    set_dispatcher(None)
    reset_job_store()
    reset_channel_store()
    reset_settings_cache()


def _create_channel(channel_id: str = "chn_adm") -> ChannelRecord:
    now = datetime.now(timezone.utc)
    graph = {
        "nodes": [
            {
                "id": "nd_trig",
                "ref": "trig",
                "type": "trigger.manual",
                "name": "Manual",
                "position": {"x": 0, "y": 0},
                "config": {},
            }
        ],
        "edges": [],
        "settings": {},
    }
    return get_channel_store().create(
        ChannelRecord(
            id=channel_id,
            name=f"Channel {channel_id}",
            description=None,
            active=True,
            draft_graph=graph,
            draft_revision=1,
            draft_updated_at=now,
            created_at=now,
            updated_at=now,
        )
    )


def test_admission_enforces_cap_and_interactive_reserve(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("REFRAQ_CHANNEL_MAX_CONCURRENT_RUNS", "3")
    monkeypatch.setenv("REFRAQ_CHANNEL_INTERACTIVE_RESERVE", "1")
    delivered: list[str] = []
    set_dispatcher(delivered.append)

    ch = _create_channel("chn_cap")
    now = utc_now()

    # Schedule runs (bulk) may take at most 3 - 1 = 2 slots.
    s1 = mint_scheduled_run(
        schedule_id="sch_1",
        channel_id=ch.id,
        node_id="nd_trig",
        scheduled_for=now,
        is_delayed_recovery=False,
        now=now,
        session=None,
    ).job
    s2 = mint_scheduled_run(
        schedule_id="sch_2",
        channel_id=ch.id,
        node_id="nd_trig",
        scheduled_for=now + timedelta(seconds=1),
        is_delayed_recovery=False,
        now=now,
        session=None,
    ).job
    s3 = mint_scheduled_run(
        schedule_id="sch_3",
        channel_id=ch.id,
        node_id="nd_trig",
        scheduled_for=now + timedelta(seconds=2),
        is_delayed_recovery=False,
        now=now,
        session=None,
    ).job
    assert s1 is not None and s2 is not None and s3 is not None

    from backend.channel.channel_run import dispatch

    dispatch(s1.id)
    dispatch(s2.id)
    dispatch(s3.id)

    assert delivered == [s1.id, s2.id]
    s3_stored = get_job_store().get(s3.id)
    assert s3_stored is not None
    assert s3_stored.status == "queued"
    assert s3_stored.dispatched_at is None
    assert should_revoke_queued_delivery(s3_stored) is False

    # Interactive inbound run can still use the 1 reserved slot.
    inb, _ = mint_inbound_run(
        session=None,
        job_id=new_job_id(),
        channel_id=ch.id,
        channel_name=ch.name,
        path="/hook/test",
        trigger_node_id="nd_trig",
        request={},
    )
    dispatch(inb.id)
    assert delivered == [s1.id, s2.id, inb.id]

    # When another interactive run arrives while cap=3 is full, it parks.
    usr, _ = mint_on_demand_run(
        channel_id=ch.id,
        channel_name=ch.name,
        target="draft",
        ignore_checkpoints=False,
        actor_id="usr_1",
        trigger_node_id="nd_trig",
        version=None,
        draft_revision=1,
        graph=ch.draft_graph,
        stop_at_node_id=None,
    )
    dispatch(usr.id)
    assert delivered == [s1.id, s2.id, inb.id]

    # Completing s1 wakes up usr (priority 1) before s3 (priority 2)!
    assert claim_queued(s1.id, claimed_by="worker-1") is not None
    mark_succeeded(s1.id, result={"outcome": "completed"})
    assert delivered == [s1.id, s2.id, inb.id, usr.id]

    # Completing s2 leaves occupied = 2 (inb + usr) < 3, still no bulk slot (2 >= 3-1).
    assert claim_queued(s2.id, claimed_by="worker-1") is not None
    mark_failed(s2.id, error_code="ERR", error_summary="boom")
    assert delivered == [s1.id, s2.id, inb.id, usr.id]

    # Cancelling handed-off inb frees slot -> occupied = 1 < 2 -> s3 is promoted.
    mark_cancelled(inb.id)
    assert delivered == [s1.id, s2.id, inb.id, usr.id, s3.id]


def test_subchannel_is_exempt_from_root_admission(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("REFRAQ_CHANNEL_MAX_CONCURRENT_RUNS", "1")
    monkeypatch.setenv("REFRAQ_CHANNEL_INTERACTIVE_RESERVE", "0")
    delivered: list[str] = []
    set_dispatcher(delivered.append)

    ch = _create_channel("chn_sub")
    parent, _ = mint_on_demand_run(
        channel_id=ch.id,
        channel_name=ch.name,
        target="draft",
        ignore_checkpoints=False,
        actor_id="usr_1",
        trigger_node_id="nd_trig",
        version=None,
        draft_revision=1,
        graph=ch.draft_graph,
        stop_at_node_id=None,
    )
    from backend.channel.channel_run import dispatch

    dispatch(parent.id)
    assert delivered == [parent.id]
    assert claim_queued(parent.id, claimed_by="worker-1") is not None

    # Subchannel is exempt and never waits on root cap=1.
    sub_job, _ = mint_subchannel_run(
        channel_id=ch.id,
        channel_name=ch.name,
        version=1,
        trigger_node_id="nd_trig",
        ignore_checkpoints=False,
        parent_job_id=parent.id,
        root_job_id=parent.id,
        caller_channel_id=ch.id,
        caller_node_id="nd_call",
        subchannel_input={},
    )
    assert claim_queued(sub_job.id, claimed_by="worker-1") is not None

    # A second root job is still blocked by parent, and subchannel terminal does NOT free parent's slot.
    queued_root, _ = mint_followup_run(
        channel_id=ch.id,
        channel_name=ch.name,
        trigger_kind="retry",
        trigger_ref=parent.id,
        trigger_node="nd_trig",
        version=1,
        job_input={"channel_id": ch.id, "target": "published"},
    )
    dispatch(queued_root.id)
    assert delivered == [parent.id]

    mark_succeeded(sub_job.id, result={"outcome": "completed"})
    assert delivered == [parent.id]

    mark_succeeded(parent.id, result={"outcome": "completed"})
    assert delivered == [parent.id, queued_root.id]


def test_stale_handoff_is_redelivered_by_sweep(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("REFRAQ_CHANNEL_MAX_CONCURRENT_RUNS", "2")
    delivered: list[str] = []
    set_dispatcher(delivered.append)

    ch = _create_channel("chn_stale")
    job, _ = mint_on_demand_run(
        channel_id=ch.id,
        channel_name=ch.name,
        target="draft",
        ignore_checkpoints=False,
        actor_id="usr_1",
        trigger_node_id="nd_trig",
        version=None,
        draft_revision=1,
        graph=ch.draft_graph,
        stop_at_node_id=None,
    )
    from backend.channel.channel_run import dispatch

    dispatch(job.id)
    assert delivered == [job.id]

    # Simulate a lost broker handoff older than grace window.
    stored = get_job_store().get(job.id)
    assert stored is not None
    stored.dispatched_at = utc_now() - timedelta(seconds=60)

    count = sweep_admitted_jobs()
    assert count == 1
    assert delivered == [job.id, job.id]


def test_lost_cas_on_already_terminal_still_replenishes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A compare-and-swap that loses to an already-terminal row still frees the slot."""
    monkeypatch.setenv("REFRAQ_CHANNEL_MAX_CONCURRENT_RUNS", "1")
    monkeypatch.setenv("REFRAQ_CHANNEL_INTERACTIVE_RESERVE", "0")
    delivered: list[str] = []
    set_dispatcher(delivered.append)
    observed: list[str] = []
    watch = True

    def _observe(record, _session) -> None:
        if watch:
            observed.append(record.id)

    register_terminal_observer("channel_run", _observe)

    ch = _create_channel("chn_race")
    holder, _ = mint_on_demand_run(
        channel_id=ch.id,
        channel_name=ch.name,
        target="draft",
        ignore_checkpoints=False,
        actor_id="usr_1",
        trigger_node_id="nd_trig",
        version=None,
        draft_revision=1,
        graph=ch.draft_graph,
        stop_at_node_id=None,
    )
    parked, _ = mint_on_demand_run(
        channel_id=ch.id,
        channel_name=ch.name,
        target="draft",
        ignore_checkpoints=False,
        actor_id="usr_2",
        trigger_node_id="nd_trig",
        version=None,
        draft_revision=1,
        graph=ch.draft_graph,
        stop_at_node_id=None,
    )
    from backend.channel.channel_run import dispatch

    dispatch(holder.id)
    dispatch(parked.id)
    assert delivered == [holder.id]
    parked_stored = get_job_store().get(parked.id)
    assert parked_stored is not None
    assert parked_stored.dispatched_at is None

    # Another writer already terminalized the holder without this process's hook.
    holder_stored = get_job_store().get(holder.id)
    assert holder_stored is not None
    holder_stored.status = "succeeded"
    holder_stored.finished_at = utc_now()

    lost = mark_cancelled(holder.id)
    watch = False
    assert lost is not None
    assert lost.status == "succeeded"
    assert observed == []
    assert delivered == [holder.id, parked.id]


def test_cas_miss_on_non_terminal_does_not_replenish(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A compare-and-swap that misses a still-queued job does not wake admission."""
    monkeypatch.setenv("REFRAQ_CHANNEL_MAX_CONCURRENT_RUNS", "1")
    monkeypatch.setenv("REFRAQ_CHANNEL_INTERACTIVE_RESERVE", "0")
    delivered: list[str] = []
    set_dispatcher(delivered.append)

    from backend.jobs import store as job_store

    hooked: list[str] = []
    original = job_store._admission_terminal_hook

    def _spy(record, session) -> None:
        hooked.append(record.id)
        if original is not None:
            original(record, session)

    job_store._admission_terminal_hook = _spy
    try:
        ch = _create_channel("chn_noop")
        queued, _ = mint_on_demand_run(
            channel_id=ch.id,
            channel_name=ch.name,
            target="draft",
            ignore_checkpoints=False,
            actor_id="usr_1",
            trigger_node_id="nd_trig",
            version=None,
            draft_revision=1,
            graph=ch.draft_graph,
            stop_at_node_id=None,
        )
        from backend.channel.channel_run import dispatch

        dispatch(queued.id)
        assert delivered == [queued.id]
        hooked.clear()

        missed = mark_succeeded(queued.id, result={"outcome": "completed"})
        assert missed is not None
        assert missed.status == "queued"
        assert hooked == []
    finally:
        job_store._admission_terminal_hook = original


def test_worker_control_lane_and_prefetch_config() -> None:
    assert celery_app.conf.worker_prefetch_multiplier == 1
    assert celery_app.conf.task_default_queue == HEAVY_QUEUE
    heavy = (
        "backend.channel.tasks.run_job",
        "backend.metadata.tasks.run_job",
        "backend.entity.tasks.run_job",
    )
    control = (
        "backend.channel.schedules.fire_scheduled_channel_run",
        "backend.worker.tasks.reap_stuck_jobs",
        "backend.worker.tasks.sweep_job_admission",
    )
    for name in heavy:
        assert name not in CONTROL_TASK_NAMES
        assert name not in CONTROL_TASK_ROUTES
    for name in control:
        assert name in CONTROL_TASK_NAMES
        assert CONTROL_TASK_ROUTES[name] == {"queue": CONTROL_QUEUE}
    assert celery_app.conf.task_routes["backend.worker.tasks.reap_stuck_jobs"] == {
        "queue": CONTROL_QUEUE
    }


def test_channel_admission_caps_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("REFRAQ_CHANNEL_MAX_CONCURRENT_RUNS", raising=False)
    monkeypatch.delenv("REFRAQ_CHANNEL_INTERACTIVE_RESERVE", raising=False)
    assert channel_admission_caps("memory") == (0, 0)
    assert channel_admission_caps("persistent") == (4, 1)

    monkeypatch.setenv("REFRAQ_CHANNEL_MAX_CONCURRENT_RUNS", "2")
    monkeypatch.setenv("REFRAQ_CHANNEL_INTERACTIVE_RESERVE", "5")
    assert channel_admission_caps("persistent") == (2, 1)
