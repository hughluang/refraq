"""Offline runtime boundary tests; no external services are started."""

import pytest

from backend.core.config import get_settings
from backend.core.time import utc_now
from backend.metadata.capture.pairing import poll, stage
from backend.metadata.capture.runtime import CaptureRuntime, build_parser
from backend.metadata.capture.runtime_store import CommandJournal, RuntimeBlocked
from backend.metadata.capture.setup_store import heartbeat_runtime, read, save, transaction
from backend.metadata.capture.snapshot import advance, signal_for
from backend.metadata.sources.store import get_source_store, reset_source_store


def command(revision=2):
    return {
        "source_id": "source-one", "binding_id": "cap_one", "owner_epoch": 1,
        "runtime_instance_id": "agent-one", "capture_generation": 1,
        "control_revision": revision, "credential_revision": 1,
        "operation_id": f"cop_{revision}", "kind": "stop",
        "snapshot_window": None, "requested_at": utc_now().isoformat(),
    }


def test_journal_survives_restart_and_rejects_stale_or_conflicting_commands(tmp_path):
    current = command()
    journal = CommandJournal(tmp_path)
    with journal.source_lock("source-one"):
        assert journal.accept(current) == "pending"
        journal.mark(current, "uncertain")
    journal.close()
    journal = CommandJournal(tmp_path)
    assert journal.accept(current) == "uncertain"
    with pytest.raises(RuntimeBlocked):
        journal.accept(command(1))
    with pytest.raises(RuntimeBlocked):
        journal.accept({**current, "kind": "reconcile"})
    second = CommandJournal(tmp_path)
    with journal.source_lock("source-one"):
        with pytest.raises(RuntimeBlocked):
            with second.source_lock("source-one"):
                pytest.fail("second executor entered the Source lock")
    second.close()
    journal.close()


def test_retired_duplicate_does_not_bypass_high_water_stamp(tmp_path):
    journal = CommandJournal(tmp_path)
    old = command(1)
    journal.accept(old)
    journal.accept(command(2))
    with pytest.raises(RuntimeBlocked):
        journal.accept(old)
    journal.close()


def test_runtime_parser_starts_without_config_file():
    args = build_parser().parse_args([])
    assert args.once is False and args.dispatch_recovery is None
    with pytest.raises(SystemExit):
        build_parser().parse_args(["--config-file", "runtime.json"])


def test_heartbeat_writes_runtime_until(monkeypatch):
    monkeypatch.setenv("REFRAQ_STORE_BACKEND", "memory")
    get_settings.cache_clear()
    reset_source_store()
    heartbeat_runtime(valid_seconds=45)
    with transaction() as session:
        assert read(session, "site").status["runtime_until"] > 0
    get_settings.cache_clear()


def test_pairing_stage_is_returned_by_agent_poll(tmp_path, monkeypatch):
    monkeypatch.setenv("REFRAQ_STORE_BACKEND", "memory")
    monkeypatch.setenv("REFRAQ_SECRETS_MASTER_KEY", "offline-test-only")
    get_settings.cache_clear()
    reset_source_store()
    (tmp_path / "login.properties").write_text("username=capture\npassword=secret\n")
    name = "refraq_" + "a" * 24 + "_" + "b" * 32
    with transaction() as session:
        site = read(session, "site", lock=True)
        site.status = {"device": __import__("hashlib").sha256(b"device-token").hexdigest()}
        save(session, site)
        row = read(session, "source-one", lock=True)
        row.source_id = "source-one"
        stage(row, tmp_path, name)
        save(session, row)
    response = poll("device-token", [])
    assert name in response["keep"] and "login.properties" in response["updates"][name]
    get_settings.cache_clear()


def test_snapshot_notifications_advance_to_catching_up():
    profile = type("Profile", (), {"scope": {"connector_name": "orders"}, "collection_id": lambda self, table: table})()
    operation = str(__import__("uuid").uuid4())
    scan = dict(id=operation, binding={"qualified_table": "public.orders"}, cursor=0, state="snapshotting")
    records = [
        (0, {"id": operation}, {"id": operation, "type": "STARTED", "aggregate_type": "Incremental Snapshot",
                                "timestamp": 1, "additional_data": {"connector_name": "orders",
                                                                   "data_collections": "public.orders"}}),
        (1, {"id": operation}, {"id": operation, "type": "DATA_COLLECTIONS_RESOLVED", "aggregate_type": "Incremental Snapshot",
                                "timestamp": 2, "additional_data": {"connector_name": "orders",
                                                                   "data_collections": "public.orders"}}),
        (2, {"id": operation}, {"id": operation, "type": "TABLE_SCAN_COMPLETED", "aggregate_type": "Incremental Snapshot",
                                "timestamp": 3, "additional_data": {"connector_name": "orders",
                                                                   "scanned_collection": "public.orders",
                                                                   "status": "EMPTY", "total_rows_scanned": 0}}),
        (3, {"id": operation}, {"id": operation, "type": "COMPLETED", "aggregate_type": "Incremental Snapshot",
                                "timestamp": 4, "additional_data": {"connector_name": "orders"}}),
    ]
    advance(profile, scan, records)
    assert scan["state"] == "catching_up"
    assert signal_for(profile, "public.orders", operation)["data"]["data-collections"] == ["public\\.orders"]


def test_standard_target_is_the_runtime_delivery_adapter():
    from backend.metadata.capture.delivery_composition import SourceDelivery
    from backend.metadata.mirrors.standard_target import StandardTarget
    assert "target" in SourceDelivery.__init__.__code__.co_varnames
    assert hasattr(StandardTarget, "prepare") and hasattr(StandardTarget, "publish")
    assert CaptureRuntime.poll_once
