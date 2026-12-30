"""Standard CDC reopen continuity uses target, Kafka and source-log facts."""

from types import SimpleNamespace

from backend.metadata.capture.continuity import observe_reopen_continuity
from backend.metadata.capture.engines import engine_for_entry


PARTITION = {"runtime_cluster_id": "cluster", "topic_incarnation_id": "topic", "partition": 0}
PROFILE = SimpleNamespace(scope={"topic_prefix": "orders", "database": "shop"}, tls={})
ENGINE = engine_for_entry({"postgresql_profile": {}})
MSSQL = engine_for_entry({"mssql_profile": {}})


class _Message:
    def __init__(self, offset, value):
        self._offset = offset
        self._value = value

    def offset(self):
        return self._offset

    def value(self):
        return self._value


def _observe(*, metadata, identity=PARTITION, bounds=(0, 12), messages=None, source=None, engine=ENGINE, table="public.orders"):
    streams = SimpleNamespace(
        identity=lambda topic: identity,
        bounds=lambda topic, current: bounds,
        messages=lambda topic, current, cursor: messages or [],
    )
    return observe_reopen_continuity(
        streams=streams, target=SimpleNamespace(metadata=lambda generation_id: metadata),
        source=source, profile=PROFILE, engine=engine, table=table, generation_id="generation")


def test_matching_partition_and_retained_offset_are_continuous():
    decision = _observe(metadata=dict(status="published", partition_identity=PARTITION, applied_offset=10, history_epoch="epoch"))
    assert decision["result"] == "continuous"
    assert decision["partition_identity"] == PARTITION
    assert decision["start_offset"] == 11


def test_recreated_partition_is_a_gap_when_the_new_boundary_is_known():
    current = dict(PARTITION, topic_incarnation_id="fresh")
    decision = _observe(
        metadata=dict(status="published", partition_identity=PARTITION, applied_offset=10, history_epoch="epoch"),
        identity=current, bounds=(0, 4))
    assert decision["result"] == "gap"
    assert decision["partition_identity"] == current
    assert decision["start_offset"] == 3


def test_expired_retained_offset_is_a_gap():
    decision = _observe(
        metadata=dict(status="published", partition_identity=PARTITION, applied_offset=10, history_epoch="epoch"),
        bounds=(12, 20))
    assert decision["result"] == "gap"
    assert decision["evidence"]["reason"] == "retained_offset_expired"


def test_unreadable_target_or_stream_stays_unknown():
    missing = _observe(metadata=None)
    assert missing["result"] == "unknown"
    broken = observe_reopen_continuity(
        streams=SimpleNamespace(identity=lambda topic: (_ for _ in ()).throw(RuntimeError("down"))),
        target=SimpleNamespace(metadata=lambda generation_id: dict(
            status="published", partition_identity=PARTITION, applied_offset=10)),
        source=None, profile=PROFILE, engine=ENGINE, table="public.orders", generation_id="generation")
    assert broken["result"] == "unknown"


def test_mssql_retention_gap_and_unconfirmed_log_stay_distinct(monkeypatch):
    metadata = dict(status="published", partition_identity=PARTITION, applied_offset=10, history_epoch="epoch")
    message = _Message(10, b'{"source":{"commit_lsn":"00000027:00000ac0:0003"}}')
    source = SimpleNamespace(engine="mssql")
    monkeypatch.setattr("backend.metadata.capture.continuity._mssql_retention",
                        lambda source, tls, table: dict(min_lsn="0000002700000ac00004", max_lsn="0000002700000ac00010"))
    gap = _observe(metadata=metadata, messages=[message], source=source, engine=MSSQL, table="dbo.orders")
    assert gap["result"] == "gap"
    monkeypatch.setattr("backend.metadata.capture.continuity._mssql_retention",
                        lambda source, tls, table: dict(min_lsn="0000002700000ac00001", max_lsn="0000002700000ac00010"))
    continuous = _observe(metadata=metadata, messages=[message], source=source, engine=MSSQL, table="dbo.orders")
    assert continuous["result"] == "continuous"
    monkeypatch.setattr("backend.metadata.capture.continuity._mssql_retention", lambda source, tls, table: None)
    unknown = _observe(metadata=metadata, messages=[message], source=source, engine=MSSQL, table="dbo.orders")
    assert unknown["result"] == "unknown"
