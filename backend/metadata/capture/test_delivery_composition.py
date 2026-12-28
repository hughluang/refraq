"""Standard delivery binds snapshot publication to StandardTarget."""

from contextlib import contextmanager
from types import SimpleNamespace

from backend.metadata.capture import delivery_composition
from backend.metadata.capture.delivery_composition import SourceDelivery, _batch_facts, target_authority
from backend.metadata.capture.runtime import drain
from backend.metadata.mirrors.standard_target import StandardTarget


class _Message:
    def __init__(self, offset, value):
        self._offset = offset
        self._value = value

    def offset(self):
        return self._offset

    def value(self):
        return self._value


def test_batch_facts_count_only_live_changes():
    snapshot = _Message(1, b'{"op":"r","source":{"ts_ms":1000,"snapshot":true}}')
    live = _Message(2, b'{"op":"u","source":{"ts_ms":2000,"snapshot":false}}')
    assert _batch_facts([snapshot, live]) == (1, 2000, 2000)


def test_recent_live_source_ms_treats_undecodable_payload_as_read_failure():
    delivery = SourceDelivery(source_id="src", profile=SimpleNamespace(
        scope={"topic_prefix": "orders", "database": "shop"}, engine_code="postgresql", snapshot={}),
        streams=SimpleNamespace(
            close=lambda: None,
            bounds=lambda topic, identity: (0, 2),
            messages=lambda topic, identity, cursor: [_Message(1, b"not-json")],
        ),
        target=SimpleNamespace(), application=None, source=None)
    assert delivery._recent_live_source_ms("orders.shop.public.orders", {"partition": 0}, 1) is False


def test_recent_live_source_ms_reads_the_last_applied_live_change():
    delivery = SourceDelivery(source_id="src", profile=SimpleNamespace(
        scope={"topic_prefix": "orders", "database": "shop"}, engine_code="postgresql", snapshot={}),
        streams=SimpleNamespace(
            close=lambda: None,
            bounds=lambda topic, identity: (0, 4),
            messages=lambda topic, identity, cursor: [
                _Message(1, b'{"op":"r","source":{"ts_ms":1000,"snapshot":true}}'),
                _Message(2, b'{"op":"c","source":{"ts_ms":3000,"snapshot":false}}'),
                _Message(3, b'{"op":"r","source":{"ts_ms":4000,"snapshot":true}}'),
            ],
        ),
        target=SimpleNamespace(), application=None, source=None)
    assert delivery._recent_live_source_ms("orders.shop.public.orders", {"partition": 0}, 3) == 3000


def test_target_authority_maps_binding_id():
    state = dict(source_id="src", binding_id="cap", owner_epoch=1, runtime_instance_id="runtime",
                 control_revision=2, credential_revision=3, capture_generation=4)
    assert target_authority(state)["resource_binding_id"] == "cap"
    assert target_authority(state)["capture_generation"] == "4"


def test_delivery_holds_standard_target():
    delivery = SourceDelivery(source_id="src", profile=SimpleNamespace(scope={}, engine_code="postgresql", snapshot={}),
                              streams=SimpleNamespace(close=lambda: None), target=StandardTarget(engine=None),
                              application=SimpleNamespace(), source=SimpleNamespace(id="src"))
    assert isinstance(delivery.target, StandardTarget)
    delivery.close()


def test_rotated_live_task_resumes_from_target_offset(monkeypatch):

    observed = []
    partition = {"runtime_cluster_id": "cluster", "topic_incarnation_id": "topic", "partition": 0}
    target = SimpleNamespace(metadata=lambda gid: {"applied_offset": 71, "partition_identity": partition})
    delivery = SourceDelivery(source_id="src", profile=SimpleNamespace(
        scope={"topic_prefix": "orders", "database": "shop"}, engine_code="postgresql"),
        streams=SimpleNamespace(bounds=lambda topic, identity: (0, 72)), target=target,
        application=None, source=None)
    monkeypatch.setattr(delivery, "_apply", lambda *args, **kwargs: observed.append((args, kwargs)))
    entry = {"qualified_table": "public.orders"}
    state = {"credential_revision": 3}
    assert delivery._live(state, entry, {"published_generation_id": "original"}) is False
    assert observed == [((state, entry, "original", partition, 72), {"origin": "live"})]


def test_published_tables_move_while_a_new_table_copies(monkeypatch):
    calls = []
    delivery = SourceDelivery(source_id="src", profile=SimpleNamespace(
        scope={"topic_prefix": "orders", "database": "shop"}, engine_code="postgresql", snapshot={}),
        streams=SimpleNamespace(close=lambda: None), target=SimpleNamespace(), application=None, source=None)
    delivery.fence = ("command", "receipt")
    state = {"desired": "configured", "applied_revision": 1, "control_revision": 1,
             "allocation": {"command": {"operation_id": "command"}},
             "published_scope": [
                 {"included": True, "mirror_id": "published", "qualified_table": "public.orders"},
                 {"included": True, "mirror_id": "copying", "qualified_table": "public.items"},
             ], "incremental_snapshots": {}}
    mirrors = {
        "published": {"id": "published", "enabled": True, "published_generation_id": "generation",
                      "control": {"control_revision": 1}},
        "copying": {"id": "copying", "enabled": True, "published_generation_id": None,
                    "control": {"control_revision": 1}},
    }

    @contextmanager
    def transaction(source_id):
        yield None, SimpleNamespace()

    class Store:
        def transaction(self):
            @contextmanager
            def open_session():
                yield None
            return open_session()

        def ops(self, session, mirror_id):
            state = "applied" if mirror_id == "published" else "pending"
            receipt = {"generation_id": "generation"} if mirror_id == "published" else {}
            return [{"kind": "open", "state": state, "control_revision": 1, "id": "open-" + mirror_id,
                     "publication_receipt": receipt}]

    def live(state, entry, mirror):
        calls.append(("live", entry["qualified_table"]))
        return entry["qualified_table"] == "public.orders"

    def snapshot(state, entry, mirror, operation, ledger):
        calls.append(("copy", entry["qualified_table"]))
        return "pending"

    monkeypatch.setattr(delivery_composition, "table_metadata", lambda profile, source: {})
    monkeypatch.setattr(delivery_composition, "source_control_transaction", transaction)
    monkeypatch.setattr(delivery_composition, "load_binding", lambda session, source_id: state)
    monkeypatch.setattr(delivery_composition, "storage", lambda: Store())
    monkeypatch.setattr(delivery_composition, "find_mirror", lambda session, mirror_id: mirrors[mirror_id])
    monkeypatch.setattr(delivery, "_live", live)
    monkeypatch.setattr(delivery, "_snapshot", snapshot)
    assert delivery.poll_once() == "pending"
    assert calls == [("live", "public.orders"), ("copy", "public.items")]
    assert delivery.backlog is True


def test_drain_continues_while_messages_wait_and_stops_when_revision_changes():
    calls = []

    class Delivery:
        backlog = True

        def poll_once(self):
            calls.append("poll")
            if calls.count("poll") == 3:
                self.backlog = False
            return "pending"

    def revision_check():
        calls.append("check")
        if calls.count("check") == 2:
            raise RuntimeError("stale_authority")

    delivery = Delivery()
    assert drain(delivery, revision_check=lambda: calls.append("check"), seconds=5) == "pending"
    assert calls == ["poll", "check", "poll", "check", "poll"]

    calls.clear()
    delivery.backlog = True
    try:
        drain(delivery, revision_check=revision_check, seconds=5)
    except RuntimeError as exc:
        assert str(exc) == "stale_authority"
    else:
        raise AssertionError("revision change must stop the drain")
    assert calls == ["poll", "check", "poll", "check"]
