"""Observe standard CDC coverage for a published Mirror reopen."""

from hashlib import sha256
import json

from sqlalchemy import text

from backend.core.time import format_instant, utc_now
from backend.metadata.capture.observations import MSSQL_INSTANCES_SQL
from backend.metadata.capture.runtime_store import RuntimeBlocked
from backend.metadata.capture.standard_profile import source_connection
from backend.metadata.capture.stream import unpack


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def evidence_ref(evidence):
    return "sha256:" + sha256(_canonical(evidence).encode()).hexdigest()


def _decision(result, evidence):
    payload = dict(evidence, result=result)
    return dict(result=result, observed_at=format_instant(utc_now()), evidence_ref=evidence_ref(payload),
                partition_identity=evidence.get("partition_identity"), start_offset=evidence.get("start_offset"),
                evidence=payload)


def _partition(value):
    if not isinstance(value, dict):
        return None
    keys = ("runtime_cluster_id", "topic_incarnation_id", "partition")
    if any(key not in value for key in keys):
        return None
    return {key: value[key] for key in keys}


def _lsn(value):
    if isinstance(value, memoryview):
        value = value.tobytes()
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, str) and value:
        text = value.lower().removeprefix("0x").replace(":", "")
        return text or None
    return None


def _mssql_retention(source, tls, table):
    with source_connection(source, tls) as connection:
        instance = connection.execute(text(MSSQL_INSTANCES_SQL), {"table": table}).scalar()
        if not instance:
            return None
        minimum = connection.execute(text("SELECT sys.fn_cdc_get_min_lsn(:instance)"), {"instance": instance}).scalar()
        maximum = connection.execute(text("SELECT sys.fn_cdc_get_max_lsn()")).scalar()
    return dict(capture_instance=instance, min_lsn=_lsn(minimum), max_lsn=_lsn(maximum))


def _applied_lsn(streams, topic, identity, applied):
    if type(applied) is not int or applied < 0:
        return None
    messages = streams.messages(topic, identity, applied)
    if not messages or messages[0].offset() != applied:
        return None
    raw = messages[0].value()
    if not raw:
        return None
    payload = unpack(raw)
    source = payload.get("source") if isinstance(payload, dict) and isinstance(payload.get("source"), dict) else {}
    return _lsn(source.get("commit_lsn") or source.get("change_lsn"))


def observe_reopen_continuity(*, streams, target, source, profile, engine, table, generation_id):
    """Return continuous, gap or unknown from target, Kafka and source-log facts."""
    evidence = dict(table=table, generation_id=generation_id)
    try:
        metadata = target.metadata(generation_id)
    except Exception:
        return _decision("unknown", dict(evidence, reason="target_unreadable"))
    if not isinstance(metadata, dict) or metadata.get("status") != "published":
        return _decision("unknown", dict(evidence, reason="published_metadata_missing"))
    stored = _partition(metadata.get("partition_identity"))
    applied = metadata.get("applied_offset")
    evidence.update(partition_identity=stored, applied_offset=applied, history_epoch=metadata.get("history_epoch"))
    if stored is None or type(applied) is not int:
        return _decision("unknown", dict(evidence, reason="published_position_missing"))
    topic = engine.topic(dict(name=profile.scope["topic_prefix"], schema=table.split(".")[0], table=table.split(".")[1],
                              db=profile.scope["database"]))
    try:
        current = _partition(streams.identity(topic))
        low, end = streams.bounds(topic, current)
    except RuntimeBlocked as exc:
        return _decision("unknown", dict(evidence, reason=exc.args[0] if exc.args else "stream_unreadable"))
    except Exception:
        return _decision("unknown", dict(evidence, reason="stream_unreadable"))
    evidence.update(current_partition=current, low=low, end=end, start_offset=end - 1)
    if current is None:
        return _decision("unknown", dict(evidence, reason="partition_unreadable"))
    if current != stored:
        return _gap(evidence, applied=applied, reason="partition_recreated", partition=current, compare_applied=False)
    if low > applied + 1:
        return _gap(evidence, applied=applied, reason="retained_offset_expired", partition=stored)
    if source is not None and getattr(source, "engine", None) == "mssql":
        try:
            retention = _mssql_retention(source, getattr(profile, "tls", {}), table)
            applied_lsn = _applied_lsn(streams, topic, current, applied)
        except Exception:
            return _decision("unknown", dict(evidence, reason="source_log_unreadable"))
        evidence.update(retention=retention, applied_lsn=applied_lsn)
        if not retention or not retention.get("min_lsn") or not applied_lsn:
            return _decision("unknown", dict(evidence, reason="source_log_unconfirmed"))
        if len(applied_lsn) != len(retention["min_lsn"]):
            return _decision("unknown", dict(evidence, reason="source_log_unconfirmed"))
        if applied_lsn < retention["min_lsn"]:
            return _gap(evidence, applied=applied, reason="source_log_expired", partition=stored)
    return _decision("continuous", evidence)


def _gap(evidence, *, applied, reason, partition, compare_applied=True):
    start = evidence.get("start_offset")
    if type(start) is not int or partition is None or (compare_applied and (type(applied) is not int or start < applied)):
        return _decision("unknown", dict(evidence, reason="replacement_boundary_unconfirmed"))
    return _decision("gap", dict(evidence, partition_identity=partition, reason=reason))
