"""Checkpoint advance is the greater position, and only a completed run moves it."""

from __future__ import annotations

from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from backend.channel import checkpoints
from backend.channel.checkpoints import (
    RunCheckpoints,
    advance_from_run,
    get_checkpoint_store,
)
from backend.channel.recovery import settle_success
from backend.channel.service import create_channel, delete_channel
from backend.entity.changes import ChangePosition


def test_unready_commit_order_blocks_reading_legacy_checkpoints(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = Mock()
    epoch, adopted, rows = Mock(), Mock(), Mock()
    epoch.scalar.return_value = "change_log_cursor_epoch"
    adopted.scalar.return_value = False
    rows.all.return_value = [SimpleNamespace(stream="ent_a", position_xact=42, position_seq=1)]
    session.execute.side_effect = [epoch, adopted, rows]
    monkeypatch.setattr(checkpoints, "_adopted", False)
    monkeypatch.setattr(checkpoints, "get_settings", lambda: SimpleNamespace(store_backend="persistent"))
    monkeypatch.setattr(checkpoints, "session_scope", lambda: nullcontext(session))
    monkeypatch.setattr(checkpoints, "commit_seq_ready", lambda: False)

    with pytest.raises(RuntimeError, match="backend.entity.bootstrap"):
        checkpoints.SqlCheckpointStore().read("chn_a", "nd_read", "ent_a")
    session.scalar.assert_not_called()


def test_a_later_advance_does_not_move_the_cursor_backwards() -> None:
    store = get_checkpoint_store()
    high = ChangePosition(commit_seq=4, seq=1)
    low = ChangePosition(commit_seq=3, seq=99)
    store.advance("chn_a", "nd_read", "ent_a", high)
    store.advance("chn_a", "nd_read", "ent_a", low)
    assert store.read("chn_a", "nd_read", "ent_a") == high
    sibling = ChangePosition(commit_seq=4, seq=2)
    store.advance("chn_a", "nd_read", "ent_a", sibling)
    store.advance("chn_a", "nd_read", "ent_a", high)
    assert store.read("chn_a", "nd_read", "ent_a") == sibling


def test_a_completed_draft_run_advances_and_a_stopped_run_does_not() -> None:
    completed = SimpleNamespace(
        channel_id="chn_b",
        target="draft",
        outcome="completed",
        stop_at_node_id=None,
        checkpoint_proposals={"nd_read": {"ent_b": {"xact": 8, "seq": 2}}},
    )
    settle_success(completed)
    assert get_checkpoint_store().read(
        "chn_b", "nd_read", "ent_b"
    ) == ChangePosition(commit_seq=8, seq=2)

    stopped = SimpleNamespace(
        channel_id="chn_b",
        target="draft",
        outcome="completed",
        stop_at_node_id="nd_read",
        checkpoint_proposals={"nd_read": {"ent_b": {"xact": 9, "seq": 1}}},
    )
    settle_success(stopped)
    assert get_checkpoint_store().read(
        "chn_b", "nd_read", "ent_b"
    ) == ChangePosition(commit_seq=8, seq=2)


def test_a_failed_or_cancelled_outcome_leaves_the_cursor() -> None:
    store = get_checkpoint_store()
    store.advance("chn_c", "nd_read", "ent_c", ChangePosition(commit_seq=1, seq=1))
    for outcome in ("failed", "cancelled", None):
        settle_success(
            SimpleNamespace(
                channel_id="chn_c",
                target="published",
                outcome=outcome,
                stop_at_node_id=None,
                checkpoint_proposals={"nd_read": {"ent_c": {"xact": 5, "seq": 1}}},
            )
        )
    assert store.read("chn_c", "nd_read", "ent_c") == ChangePosition(commit_seq=1, seq=1)


def test_a_proposal_for_a_missing_run_fails() -> None:
    run = SimpleNamespace(job_id="job_missing", checkpoint_proposals=None)
    session = RunCheckpoints("chn_missing", run)
    with pytest.raises(RuntimeError, match="job_missing"):
        session.propose("nd_read", "ent_missing", ChangePosition(commit_seq=1, seq=1))


def test_deleting_a_channel_drops_its_checkpoints() -> None:
    channel = create_channel(
        name="Reads changes",
        description=None,
        actor_user_id="usr_test",
        actor_token_id=None,
    )
    get_checkpoint_store().advance(
        channel.id, "nd_read", "ent_d", ChangePosition(commit_seq=2, seq=3)
    )
    delete_channel(
        channel_id=channel.id,
        actor_user_id="usr_test",
        actor_token_id=None,
    )
    assert get_checkpoint_store().read(channel.id, "nd_read", "ent_d") is None


def test_state_checkpoint_commits_durable_cursors_and_respects_stop_at_node() -> None:
    from backend.channel.checkpoints import LocalCheckpoints
    from backend.channel.nodes.state.checkpoint import NODE_TYPE as STATE_CHECKPOINT
    from backend.channel.graph import validate
    from backend.channel.nodes import list_node_types
    from backend.tests.channel_hooks_fake import FakeHooks

    class _FakeResolver:
        self_channel_id = "chn_test"
        def entity_head(self, entity_id: str): return None
        def channel_exists(self, channel_id: str) -> bool: return False
        def published_trigger_type(self, channel_id: str): return None
        def published_subchannel_contract(self, channel_id: str): return None
        def source_exists(self, source_id: str) -> bool: return False

    hooks = FakeHooks()
    hooks.checkpoints = LocalCheckpoints(
        durable={("nd_changes", "ent_1"): ChangePosition(commit_seq=10, seq=10)}
    )
    hooks.checkpoints.propose("nd_changes", "ent_1", ChangePosition(commit_seq=20, seq=20))
    hooks.checkpoints.propose("nd_other", "ent_2", ChangePosition(commit_seq=30, seq=30))

    # Filtered commit only advances nd_changes
    res = STATE_CHECKPOINT.execute(
        {"id": "nd_commit", "type": "state.checkpoint", "config": {"node_ids": ["nd_changes"]}},
        hooks,
    )
    assert res.status == "succeeded"
    assert res.output == {
        "applied": True,
        "committed": 1,
        "cursors": [{"node_id": "nd_changes", "stream": "ent_1", "sequence": 20}],
    }
    assert hooks.checkpoints.durable("nd_changes", "ent_1") == ChangePosition(commit_seq=20, seq=20)
    assert hooks.checkpoints.durable("nd_other", "ent_2") is None

    # Commit all remaining proposed cursors
    res_all = STATE_CHECKPOINT.execute(
        {"id": "nd_commit", "type": "state.checkpoint", "config": {}},
        hooks,
    )
    assert res_all.status == "succeeded"
    assert res_all.output["applied"] is True
    assert hooks.checkpoints.durable("nd_other", "ent_2") == ChangePosition(commit_seq=30, seq=30)

    # stop_at_node_id blocks durable commit
    stopped_hooks = FakeHooks()
    stopped_hooks.checkpoints = LocalCheckpoints(stop_at_node_id="nd_commit")
    stopped_hooks.checkpoints.propose("nd_changes", "ent_1", ChangePosition(commit_seq=50, seq=50))
    res_stopped = STATE_CHECKPOINT.execute(
        {"id": "nd_commit", "type": "state.checkpoint", "config": {}},
        stopped_hooks,
    )
    assert res_stopped.status == "succeeded"
    assert res_stopped.output == {"applied": False, "committed": 0, "cursors": []}
    assert stopped_hooks.checkpoints.durable("nd_changes", "ent_1") is None

    # Graph validation rejects unknown or non-checkpoint node_ids
    problems = validate(
        {
            "nodes": [
                {"id": "nd_trig", "ref": "trig", "type": "trigger.manual", "name": "Start", "config": {}},
                {
                    "id": "nd_commit",
                    "ref": "commit",
                    "type": "state.checkpoint",
                    "name": "Commit",
                    "config": {"node_ids": ["nd_trig", "nd_missing"]},
                },
            ],
            "edges": [
                {
                    "id": "e1",
                    "source": {"node_id": "nd_trig", "port": "main"},
                    "target": {"node_id": "nd_commit", "port": "main"},
                }
            ],
            "settings": {},
        },
        _FakeResolver(),
    )
    codes = [(p.code, p.path) for p in problems]
    assert ("CHANNEL_NODE_CONFIG_INVALID", ("node_ids", 0)) in codes
    assert ("CHANNEL_NODE_CONFIG_INVALID", ("node_ids", 1)) in codes
