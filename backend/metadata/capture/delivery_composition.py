"""Standard CDC delivery: snapshot a table, then apply live Debezium records."""

from dataclasses import asdict
from hashlib import sha256
import json
from uuid import uuid4

from backend.metadata.capture.control import source_control_transaction
from backend.metadata.capture.engines import engine_for_entry
from backend.metadata.capture.runtime_store import RuntimeBlocked
from backend.metadata.capture.snapshot import advance, signal_for
from backend.metadata.capture.standard_profile import submit_signal, table_metadata
from backend.metadata.capture.store import load_binding, save_binding
from backend.metadata.capture.stream import decode_batch, unpack
from backend.metadata.mirrors.application import Application
from backend.metadata.mirrors.composition import compose_mirrors
from backend.metadata.mirrors.lifecycle import current_open
from backend.metadata.mirrors.reconciliation import initial_history_epoch, project_standard_publication
from backend.metadata.mirrors.service import find_mirror, storage
from backend.metadata.mirrors.standard_target import StandardTarget
from backend.metadata.mirrors.types import Authority, PartitionIdentity
from backend.core.config import get_settings


def applier_engine(settings=None):
    adapters = compose_mirrors(settings or get_settings())
    if adapters is None:
        raise RuntimeBlocked("recovery_target_unavailable")
    return adapters.applier


def target_authority(state):
    return dict(source_id=state["source_id"], resource_binding_id=state["binding_id"],
                owner_epoch=state["owner_epoch"], runtime_instance_id=state["runtime_instance_id"],
                control_revision=state["control_revision"], credential_revision=state["credential_revision"],
                capture_generation=str(state["capture_generation"]))


def _authority(state):
    values = target_authority(state)
    return Authority(**values)


def _fingerprint(manifest):
    return sha256(json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _topic(engine, profile, table):
    schema, name = table.split(".")
    return engine.topic(dict(name=profile.scope["topic_prefix"], schema=schema, table=name,
                             db=profile.scope["database"]))


class SourceDelivery:
    def __init__(self, *, source_id, profile, streams, target, application, source):
        self.source_id = source_id
        self.profile = profile
        self.streams = streams
        self.target = target
        self.application = application
        self.source = source
        self.engine = engine_for_entry({self.profile.engine_code + "_profile": {}})
        self.manifests = None

    def close(self):
        self.streams.close()

    def poll_once(self):
        self.manifests = self.manifests or table_metadata(self.profile, self.source)
        with source_control_transaction(self.source_id) as (session, source):
            self.source = source
            state = load_binding(session, self.source_id)
            if state is None or state.get("desired") != "configured":
                return "idle"
            scope = state.get("published_scope", [])
            ledger = dict(state.get("incremental_snapshots") or {})
        pending = []
        published = []
        store = storage()
        with store.transaction() as session:
            for entry in scope:
                if not entry["included"]:
                    continue
                mirror = find_mirror(session, entry["mirror_id"])
                operation = current_open(mirror, store.ops(session, entry["mirror_id"]))
                if operation is None:
                    continue
                if operation["state"] == "pending" or not mirror.get("published_generation_id"):
                    pending.append((entry, mirror, operation))
                else:
                    published.append((entry, mirror, operation))
        if pending:
            entry, mirror, operation = pending[0]
            return self._snapshot(state, entry, mirror, operation, ledger)
        for entry, mirror, operation in published:
            self._live(state, entry, mirror)
        return "idle"

    def _snapshot(self, state, entry, mirror, operation, ledger):
        table = entry["qualified_table"]
        manifest = self.manifests[table]
        authority = target_authority(state)
        epoch = mirror.get("history_epoch") or initial_history_epoch(entry["mirror_id"])
        self.target.prepare(mirror_id=entry["mirror_id"], table_identity=entry["table_identity"],
                            history_epoch=epoch, operation_id=operation["id"], authority=authority)
        topic = _topic(self.engine, self.profile, table)
        identity = self.streams.identity(topic, create=True)
        low, end = self.streams.bounds(topic, identity)
        start_offset = end - 1
        scan = ledger.get("generations", {}).get(operation["id"])
        if scan is None:
            generation_id = uuid4().hex
            self.target.allocate(mirror_id=entry["mirror_id"], generation_id=generation_id, authority=authority,
                                 table_identity=entry["table_identity"], history_epoch=epoch,
                                 operation_id=operation["id"], schema_fingerprint=_fingerprint(manifest),
                                 columns=manifest["columns"], key_columns=manifest["key_columns"],
                                 partition_identity=identity, start_offset=start_offset)
            signal = signal_for(self.profile, table, str(uuid4()))
            submit_signal(self.profile, self.source, signal)
            scan = dict(id=signal["id"], binding=dict(qualified_table=table, generation_id=generation_id,
                                                     mirror_id=entry["mirror_id"]),
                        cursor=self._notification_cursor(), state="snapshotting")
            ledger = dict(ledger, active=operation["id"], generations={**ledger.get("generations", {}), operation["id"]: scan})
            self._save_ledger(ledger)
        generation_id = scan["binding"]["generation_id"]
        metadata = self.target.metadata(generation_id)
        applied = metadata["applied_offset"] if isinstance(metadata, dict) else start_offset
        self._apply(state, entry, generation_id, identity, applied + 1, origin="baseline")
        notes = self._notifications(scan)
        if notes:
            advance(self.profile, scan, notes)
            ledger["generations"][operation["id"]] = scan
            self._save_ledger(ledger)
        if scan.get("state") != "catching_up":
            return "pending"
        metadata = self.target.metadata(generation_id)
        applied = metadata["applied_offset"]
        _, boundary = self.streams.bounds(topic, identity)
        if applied + 1 < boundary:
            self._apply(state, entry, generation_id, identity, applied + 1, origin="baseline")
            metadata = self.target.metadata(generation_id)
            applied = metadata["applied_offset"]
        if applied + 1 != boundary:
            return "pending"
        self.target.publish(authority=authority, generation_id=generation_id, operation_id=operation["id"],
                            end_exclusive=boundary)
        project_standard_publication(mirror_id=entry["mirror_id"], operation_id=operation["id"],
                                     generation_id=generation_id, observe=self.target.observe)
        ledger["active"] = None
        scan["state"] = "published"
        ledger["generations"][operation["id"]] = scan
        self._save_ledger(ledger)
        return "applied"

    def _live(self, state, entry, mirror):
        generation_id = mirror["published_generation_id"]
        metadata = self.target.metadata(generation_id)
        if not isinstance(metadata, dict):
            raise RuntimeBlocked("capture_delivery_blocked")
        topic = _topic(self.engine, self.profile, entry["qualified_table"])
        identity = metadata.get("partition_identity") or self.streams.identity(topic)
        applied = metadata["applied_offset"]
        self._apply(state, entry, generation_id, identity, applied + 1, origin="live")

    def _apply(self, state, entry, generation_id, identity, cursor, *, origin):
        topic = _topic(self.engine, self.profile, entry["qualified_table"])
        messages = self.streams.messages(topic, identity if isinstance(identity, dict) else asdict(identity), cursor)
        if not messages:
            return
        records = decode_batch(messages, self.engine, self.profile, entry, self.manifests[entry["qualified_table"]],
                               str(state["capture_generation"]))
        partition = identity if isinstance(identity, PartitionIdentity) else PartitionIdentity(**identity)
        self.application.apply_batch(authority=_authority(state), generation_id=generation_id,
                                     partition_identity=partition, records=records)

    def _notification_cursor(self):
        snapshot = self.profile.snapshot
        identity = self.streams.identity(snapshot["notification_topic"], create=True)
        _, end = self.streams.bounds(snapshot["notification_topic"], identity)
        return end

    def _notifications(self, scan):
        snapshot = self.profile.snapshot
        identity = self.streams.identity(snapshot["notification_topic"])
        messages = self.streams.messages(snapshot["notification_topic"], identity, scan["cursor"])
        records = []
        for msg in messages:
            key = unpack(msg.key()) if msg.key() else None
            value = unpack(msg.value()) if msg.value() else None
            records.append((msg.offset(), key, value))
        return records

    def _save_ledger(self, ledger):
        with source_control_transaction(self.source_id) as (session, _):
            state = load_binding(session, self.source_id)
            state["incremental_snapshots"] = ledger
            save_binding(session, state)


def open_standard_delivery(*, source, profile, streams, adapters):
    return SourceDelivery(source_id=source.id, profile=profile, streams=streams,
                          target=StandardTarget(adapters.applier), application=Application(adapters.applier),
                          source=source)
