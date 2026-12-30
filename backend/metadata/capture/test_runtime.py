"""Offline runtime boundary tests; no external services are started."""

import os

import pytest

from backend.core.config import get_settings
from backend.core.time import utc_now
from backend.metadata.capture.credential_protocol import bundle_files
from backend.metadata.capture.credential_store import CredentialStore
from backend.metadata.capture.runtime import CaptureRuntime, build_parser
from backend.metadata.capture.runtime_store import CommandJournal, RuntimeBlocked
from backend.metadata.capture.setup_store import heartbeat_runtime, read, transaction
from backend.metadata.capture.snapshot import advance, signal_for
from backend.metadata.sources.store import reset_source_store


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


def test_publish_is_atomic_idempotent_and_scoped(tmp_path, monkeypatch):
    shared = tmp_path / "volume"
    store = CredentialStore(shared, os.getgid() or 19042)
    assert store.probe(lambda _: None) == "fail"
    shared.mkdir()
    shared.chmod(0o755)
    assert store.probe(lambda _: None) == "pass"
    connector = "refraq_" + "a" * 24
    private = tmp_path / "private"
    private.mkdir()
    from backend.metadata.capture.material import install
    def bundle(prefix, version):
        path = private / (prefix + "_" + version * 32)
        path.mkdir()
        install(path, "login.properties", "fixture")
        install(path, "source.ca", "ca")
        install(path, "connect.key", "never export")
        return path
    first = bundle(connector, "1")
    second = bundle(connector, "2")
    other = bundle("refraq_" + "b" * 24, "1")
    for path in (first, first, other):
        store.install(path.name, bundle_files(path))
        dest = store.root / path.name
        assert {f.name for f in dest.iterdir()} == {"login.properties", "source.ca"}
        assert dest.stat().st_mode & 0o7777 == 0o2750
        assert (dest / "login.properties").stat().st_mode & 0o777 == 0o640
    with monkeypatch.context() as patch:
        patch.setattr(type(second), "rename", lambda *_: (_ for _ in ()).throw(OSError()))
        with pytest.raises(OSError):
            store.install(second.name, bundle_files(second))
    assert not (store.root / second.name).exists()
    assert (store.root / first.name).exists()
    store.install(second.name, bundle_files(second))
    store.remove(first.name)
    assert first.exists() and not (store.root / first.name).exists()
    assert second.exists() and other.exists()
    store.remove(second.name)
    assert list(store.root.iterdir()) == [store.root / other.name]
    (store.root / other.name / "login.properties").write_text("changed")
    with pytest.raises(RuntimeBlocked, match="credential_revision_conflict"):
        store.install(other.name, bundle_files(other))
    store.root.chmod(0o777)
    assert store.probe(lambda _: None) == "fail"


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


def test_only_not_found_confirms_connector_absence():
    import httpx
    from backend.metadata.capture.runtime_adapters import PrivateHTTP

    http = PrivateHTTP.__new__(PrivateHTTP)
    http.limit = 1024
    replies = iter([httpx.Response(200, content=b"null"), httpx.Response(204), httpx.Response(404)])
    with httpx.Client(base_url="https://connect.invalid",
                      transport=httpx.MockTransport(lambda _: next(replies))) as client:
        http.client = client
        for _ in range(2):
            with pytest.raises(RuntimeBlocked, match="private_http_unconfirmed"):
                http.request("GET", "/status", missing=True)
        assert http.request("GET", "/status", missing=True) is None
    replies = iter([httpx.Response(400, content=b'{"error_code":400,"message":"Failed to validate the server name"}')])
    with httpx.Client(base_url="https://connect.invalid",
                      transport=httpx.MockTransport(lambda _: next(replies))) as client:
        http.client = client
        with pytest.raises(RuntimeBlocked, match="source_tls_hostname"):
            http.request("PUT", "/config", {})
