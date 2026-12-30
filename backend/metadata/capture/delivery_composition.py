"""Standard CDC delivery: snapshot a table, then apply live Debezium records."""

from dataclasses import asdict
from datetime import UTC, datetime
from hashlib import sha256
import json
from time import monotonic
from types import SimpleNamespace
from uuid import uuid4

from backend.metadata.capture.continuity import observe_reopen_continuity
from backend.metadata.capture.control import source_control_transaction
from backend.metadata.capture.engines import engine_for_entry
from backend.metadata.capture.runtime_store import RuntimeBlocked
from backend.metadata.capture.snapshot import advance, signal_for
from backend.metadata.capture.source_clock import observe as observe_source_clock
from backend.metadata.capture.standard_profile import submit_signal, table_metadata
from backend.metadata.capture.store import load_binding, save_binding
from backend.metadata.capture.stream import decode_batch, unpack
from backend.metadata.mirrors.application import Application
from backend.metadata.mirrors.composition import compose_mirrors
from backend.metadata.catalog.store import get_catalog_store
from backend.metadata.mirrors.lifecycle import current_open
from backend.metadata.mirrors import journal, progress
from backend.metadata.mirrors.history import History
from backend.metadata.mirrors.reconciliation import (
    confirm_retained_opens, initial_history_epoch, project_standard_publication,
    record_continuity_receipt, request_reopen_baseline,
)
from backend.metadata.mirrors.service import find_mirror, storage
from backend.metadata.mirrors.standard_target import StandardTarget
from backend.metadata.mirrors.types import Authority, PartitionIdentity
from backend.core.config import get_settings
from backend.core.db import get_session_factory
from backend.core.time import format_instant, utc_now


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


def _payload(message):
    if not message.value():
        return None
    try:
        payload = unpack(message.value())
    except Exception:
        return False
    return payload if isinstance(payload, dict) else False


def _live_source_ms(message):
    payload = _payload(message)
    if payload is False:
        return False
    if not payload:
        return None
    source = payload.get("source") if isinstance(payload.get("source"), dict) else {}
    if payload.get("op") not in {"c", "u", "d"} or source.get("snapshot") not in (False, "false"):
        return None
    stamp = source.get("ts_ms")
    return stamp if type(stamp) is int else None


def _batch_facts(messages):
    live_changes, latest, last_live = 0, None, None
    for message in messages:
        payload = _payload(message)
        if not payload or payload is False:
            continue
        source = payload.get("source") if isinstance(payload.get("source"), dict) else {}
        stamp = source.get("ts_ms")
        if type(stamp) is int and (latest is None or stamp > latest):
            latest = stamp
        if payload.get("op") in {"c", "u", "d"} and source.get("snapshot") in (False, "false"):
            live_changes += 1
            if type(stamp) is int:
                last_live = stamp
    return live_changes, latest, last_live


def _topic(engine, profile, table):
    schema, name = table.split(".")
    return engine.topic(dict(name=profile.scope["topic_prefix"], schema=schema, table=name,
                             db=profile.scope["database"]))


class SourceDelivery:
    def __init__(self, *, source_id, profile, streams, target, application, source, catalog=None, history=None):
        self.source_id = source_id
        self.profile = profile
        self.streams = streams
        self.target = target
        self.application = application
        self.source = source
        self.catalog = catalog
        self.history = history
        self.engine = engine_for_entry({self.profile.engine_code + "_profile": {}})
        self.manifests = None
        self.fence = None
        self.backlog = False
        self.last_apply = dict(messages=0, live_changes=0, last_source_ms=None, last_live_ms=None)
        self.clock = None
        self.clock_checked = 0
        self.row_counts = {}
        self.applies = {}
        self.last_changes = {}

    def close(self):
        self.streams.close()

    def prepare_authority(self, command):
        """Advance existing mirrors as well as new copies without changing their offsets."""
        operation = command["operation_id"]
        if self.fence and self.fence[0] == operation:
            return self.fence[1]
        requests = []
        store = storage()
        with store.transaction() as session:
            for entry in command["published_scope"]:
                if not entry["included"]:
                    continue
                mid = entry["mirror_id"]
                mirror = find_mirror(session, mid)
                if not mirror["enabled"] or mirror["control"]["control_revision"] != entry["mirror_revision"]:
                    raise RuntimeBlocked("published_scope_changed")
                pending = current_open(mirror, store.ops(session, mid))
                epoch = ((pending or {}).get("reopen_baseline") or {}).get("history_epoch")
                requests.append(dict(mirror_id=mid, table_identity=entry["table_identity"],
                                     history_epoch=epoch or mirror.get("history_epoch") or initial_history_epoch(mid),
                                     operation_id=operation, authority=target_authority(command)))
        receipts = [self.target.prepare(**request) for request in requests]
        if not receipts or not all(receipts):
            raise RuntimeBlocked("capture_evidence_rejected")
        self.fence = (operation, "sha256:" + _fingerprint(receipts))
        self.manifests = None
        return self.fence[1]

    def poll_once(self):
        self.manifests = self.manifests or table_metadata(self.profile, self.source)
        with source_control_transaction(self.source_id) as (session, source):
            self.source = source
            state = load_binding(session, self.source_id)
            if state is None or state.get("desired") != "configured":
                return "idle"
            command = state.get("allocation", {}).get("command", {})
            if (not self.fence or command.get("operation_id") != self.fence[0]
                    or state.get("applied_revision") != state["control_revision"]):
                raise RuntimeBlocked("stale_authority")
            scope = state.get("published_scope", [])
            ledger = dict(state.get("incremental_snapshots") or {})
        pending = []
        published = []
        reopening = []
        store = storage()
        with store.transaction() as session:
            for entry in scope:
                if not entry["included"]:
                    continue
                mirror = find_mirror(session, entry["mirror_id"])
                operation = current_open(mirror, store.ops(session, entry["mirror_id"]))
                if operation is None:
                    continue
                if (operation["state"] == "pending" and mirror.get("published_generation_id")
                        and not operation.get("reopen_baseline")):
                    reopening.append((entry, mirror, operation))
                elif operation["state"] == "pending" or not mirror.get("published_generation_id"):
                    pending.append((entry, mirror, operation))
                else:
                    published.append((entry, mirror, operation))
        # Keep published tables moving while one new table copies. One Source still
        # copies only its first pending table.
        self.applies = {}
        self.last_apply = dict(messages=0, live_changes=0, last_source_ms=None, last_live_ms=None)
        self.backlog = any(self._live(state, entry, mirror) for entry, mirror, _ in published)
        waiting = []
        for entry, mirror, operation in reopening:
            outcome = self._resume(state, scope, entry, mirror, operation)
            if outcome == "retained":
                published.append((entry, mirror, operation))
                self.backlog = self._live(state, entry, mirror) or self.backlog
            elif outcome == "baseline":
                pending.append((entry, mirror, self._current_operation(mirror) or operation))
            else:
                waiting.append((entry, mirror, operation))
        result = "idle"
        if pending:
            entry, mirror, operation = pending[0]
            result = self._snapshot(state, entry, mirror, operation, ledger)
            result = "pending" if result == "pending" or self.backlog else result
        elif waiting or self.backlog:
            result = "pending"
        self._record_progress(state, published, pending, ledger, waiting)
        return result

    def _published_open(self, mirror, operations):
        generation = mirror.get("published_generation_id")
        matches = [op for op in operations if op["kind"] == "open" and op["state"] == "applied"
                   and op.get("publication_receipt", {}).get("generation_id") == generation]
        return matches[0] if len(matches) == 1 else None

    def _resume(self, state, scope, entry, mirror, operation):
        store = storage()
        with store.transaction() as session:
            operations = store.ops(session, mirror["id"])
            check = journal.recheck_request(operations, mirror)
            published = self._published_open(mirror, operations)
        if check is None or published is None:
            return "unknown"
        decision = observe_reopen_continuity(
            streams=self.streams, target=self.target, source=self.source, profile=self.profile,
            engine=self.engine, table=entry["qualified_table"], generation_id=mirror["published_generation_id"])
        authority = _authority(state)
        if decision["result"] == "unknown":
            record_continuity_receipt(authority=authority, scope=scope, mirror_id=mirror["id"], check_id=check["id"],
                                      decision=decision, published_operation_id=published["id"])
            return "unknown"
        if decision["result"] == "continuous":
            receipt = published.get("publication_receipt") or {}
            candidate = SimpleNamespace(
                mirror_id=mirror["id"], operation_id=published["id"], generation_id=mirror["published_generation_id"],
                certificate_ref=receipt.get("certificate_ref"),
                binding=SimpleNamespace(authority=Authority(**(receipt.get("authority") or target_authority(state))),
                                        history_epoch=mirror.get("history_epoch"),
                                        table_identity=entry["table_identity"]))
            confirm_retained_opens(authority=authority, published_scope=scope, candidates=[candidate],
                                   decisions={mirror["id"]: decision}, checks={mirror["id"]: check["id"]})
            return "retained"
        if (self.history is None or not isinstance(decision.get("partition_identity"), dict)
                or type(decision.get("start_offset")) is not int):
            record_continuity_receipt(authority=authority, scope=scope, mirror_id=mirror["id"], check_id=check["id"],
                                      decision=dict(decision, result="unknown"), published_operation_id=published["id"])
            return "unknown"
        request_reopen_baseline(
            authority=authority, published_scope=scope, mirror_id=mirror["id"],
            mirror_revision=mirror["control"]["control_revision"], operation_id=operation["id"],
            evidence_ref=decision["evidence_ref"], partition_identity=decision["partition_identity"],
            start_offset=decision["start_offset"], history=self.history, check_id=check["id"],
            observed_at=decision["observed_at"])
        return "baseline"

    def _current_operation(self, mirror):
        store = storage()
        with store.transaction() as session:
            current = find_mirror(session, mirror["id"])
            return current_open(current, store.ops(session, mirror["id"]))

    def _snapshot(self, state, entry, mirror, operation, ledger):
        table = entry["qualified_table"]
        manifest = self.manifests[table]
        authority = target_authority(state)
        baseline = operation.get("reopen_baseline") or {}
        epoch = baseline.get("history_epoch") or mirror.get("history_epoch") or initial_history_epoch(entry["mirror_id"])
        topic = _topic(self.engine, self.profile, table)
        identity = self.streams.identity(topic, create=True)
        low, end = self.streams.bounds(topic, identity)
        start_offset = baseline.get("start_offset") if type(baseline.get("start_offset")) is int else end - 1
        if baseline.get("partition_identity") and baseline["partition_identity"] != identity:
            raise RuntimeBlocked("delivery_partition_identity_mismatch")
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
        self.applies[mirror["id"]] = dict(self.last_apply)
        notes = self._notifications(scan)
        if notes:
            advance(self.profile, scan, notes)
            ledger["generations"][operation["id"]] = scan
            self._save_ledger(ledger)
        if scan.get("state") != "catching_up":
            metadata = self.target.metadata(generation_id)
            applied = metadata["applied_offset"] if isinstance(metadata, dict) else applied
            self.backlog = self.backlog or self._behind(topic, identity, applied)
            return "pending"
        metadata = self.target.metadata(generation_id)
        applied = metadata["applied_offset"]
        _, boundary = self.streams.bounds(topic, identity)
        if applied + 1 < boundary:
            self._apply(state, entry, generation_id, identity, applied + 1, origin="baseline")
            metadata = self.target.metadata(generation_id)
            applied = metadata["applied_offset"]
        if applied + 1 != boundary:
            self.backlog = True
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
        topic = _topic(self.engine, self.profile, entry["qualified_table"])
        self._apply(state, entry, generation_id, identity, applied + 1, origin="live")
        self.applies[mirror.get("id") or generation_id] = dict(self.last_apply)
        return self._behind(topic, identity, self.target.metadata(generation_id)["applied_offset"])

    def _behind(self, topic, identity, applied):
        _, end = self.streams.bounds(topic, identity if isinstance(identity, dict) else asdict(identity))
        return applied + 1 < end

    def _apply(self, state, entry, generation_id, identity, cursor, *, origin):
        topic = _topic(self.engine, self.profile, entry["qualified_table"])
        messages = self.streams.messages(topic, identity if isinstance(identity, dict) else asdict(identity), cursor)
        if not messages:
            self.last_apply = dict(messages=0, live_changes=0, last_source_ms=None, last_live_ms=None)
            return 0
        records = decode_batch(messages, self.engine, self.profile, entry, self.manifests[entry["qualified_table"]],
                               str(state["capture_generation"]))
        partition = identity if isinstance(identity, PartitionIdentity) else PartitionIdentity(**identity)
        self.application.apply_batch(authority=_authority(state), generation_id=generation_id,
                                     partition_identity=partition, records=records)
        live_changes, last_source_ms, last_live_ms = _batch_facts(messages)
        self.last_apply = dict(messages=len(messages), live_changes=live_changes, last_source_ms=last_source_ms,
                               last_live_ms=last_live_ms)
        return len(messages)

    def _source_clock(self):
        if self.clock and monotonic() - self.clock_checked < 60:
            return self.clock
        try:
            self.clock = observe_source_clock(self.source, getattr(self.profile, "tls", {}))
        except Exception as exc:
            print(f"capture progress clock failed: {type(exc).__name__}", flush=True)
            self.clock = self.clock or dict(supported=self.source.engine == "mssql", stalled=False, stall_reason=None,
                                            log_through=None)
        self.clock_checked = monotonic()
        return self.clock

    def _row_count(self, mirror_id):
        cached = self.row_counts.get(mirror_id)
        if cached and monotonic() - cached[0] < 600:
            return cached[1], cached[2]
        try:
            sample = self.target.row_count(mirror_id)
        except Exception:
            return (cached[1], cached[2]) if cached else (None, None)
        if not isinstance(sample, dict):
            return (cached[1], cached[2]) if cached else (None, None)
        observed = sample.get("observed_at")
        if hasattr(observed, "isoformat"):
            observed = format_instant(observed)
        self.row_counts[mirror_id] = (monotonic(), sample.get("row_count"), observed)
        return sample.get("row_count"), observed

    def _record_progress(self, state, published, pending, ledger, waiting=()):
        try:
            clock = self._source_clock()
            now = format_instant(utc_now())
            holder = pending[0][0]["qualified_table"] if pending else None
            with source_control_transaction(self.source_id) as (session, _):
                ledger = dict((load_binding(session, self.source_id) or {}).get("incremental_snapshots") or {})
            for entry, mirror, operation in published:
                self._record_table(entry, mirror, operation, ledger, clock, now, phase="syncing")
            for entry, mirror, operation in waiting:
                self._record_table(entry, mirror, operation, ledger, clock, now, phase="copying")
            if pending:
                entry, mirror, operation = pending[0]
                self._record_table(entry, mirror, operation, ledger, clock, now, phase="copying")
                for entry, mirror, operation in pending[1:]:
                    progress.record(mirror["id"], dict(
                        observed_at=now, phase="waiting", written=None, received=None, total=None, total_source=None,
                        pending=None, data_through=None, data_through_supported=clock.get("supported") is True,
                        last_change_at=None, last_commit_at=None, live_changes=0, waiting_for=holder,
                        source_stalled=bool(clock.get("stalled")), source_stall_reason=clock.get("stall_reason"),
                        row_count=None,
                    ))
        except Exception as exc:
            print(f"capture progress write failed: {type(exc).__name__}", flush=True)

    def _record_table(self, entry, mirror, operation, ledger, clock, now, *, phase):
        generation_id = mirror.get("published_generation_id")
        scan = (ledger.get("generations") or {}).get(operation["id"]) if operation else None
        if phase == "copying" and scan:
            generation_id = scan.get("binding", {}).get("generation_id") or generation_id
        metadata = self.target.metadata(generation_id) if generation_id else None
        if not isinstance(metadata, dict):
            metadata = {}
        applied = metadata.get("applied_offset")
        start = metadata.get("start_offset")
        topic = _topic(self.engine, self.profile, entry["qualified_table"])
        identity = metadata.get("partition_identity")
        end = None
        bounds_failed = False
        if identity is not None:
            try:
                _, end = self.streams.bounds(topic, identity if isinstance(identity, dict) else asdict(identity))
            except Exception:
                bounds_failed = True
        written = applied - start if type(applied) is int and type(start) is int else None
        received = end - 1 - start if type(end) is int and type(start) is int else None
        pending = end - applied - 1 if type(end) is int and type(applied) is int else None
        total, total_source = None, None
        scan_rows = (scan or {}).get("scan", {}).get("rows")
        if type(scan_rows) is int:
            total, total_source = scan_rows, "scan"
        elif self.catalog is not None:
            catalog = self.catalog.get_object(mirror["object_id"])
            if catalog and type(catalog.estimated_rows) is int:
                total, total_source = catalog.estimated_rows, "catalog"
        applied_batch = self.applies.get(mirror["id"]) or {}
        last_ms = applied_batch.get("last_live_ms")
        if type(last_ms) is not int:
            cached = self.last_changes.get(mirror["id"], "missing")
            if cached == "missing":
                cached = self._recent_live_source_ms(topic, identity, applied)
                if cached is not False:
                    self.last_changes[mirror["id"]] = cached
            last_ms = None if cached in ("missing", False) else cached
        elif type(last_ms) is int:
            self.last_changes[mirror["id"]] = last_ms
        last_change = format_instant(datetime.fromtimestamp(last_ms / 1000, UTC)) if type(last_ms) is int else None
        supported = clock.get("supported") is True
        applied_ms = applied_batch.get("last_source_ms")
        applied_through = format_instant(datetime.fromtimestamp(applied_ms / 1000, UTC)) if type(applied_ms) is int else last_change
        if pending and pending > 0:
            data_through = applied_through
        elif bounds_failed:
            data_through = applied_through
        elif supported:
            data_through = clock.get("log_through")
        else:
            data_through = None
        row_count, row_count_at = (None, None)
        if phase == "syncing":
            row_count, row_count_at = self._row_count(mirror["id"])
        commit = metadata.get("last_target_commit_at")
        if hasattr(commit, "isoformat"):
            commit = format_instant(commit)
        progress.record(mirror["id"], dict(
            observed_at=now, phase=phase, written=written, received=received, total=total, total_source=total_source,
            pending=pending, data_through=data_through, data_through_supported=supported,
            last_change_at=last_change,
            last_commit_at=now if applied_batch.get("messages") else None,
            live_changes=applied_batch.get("live_changes") or 0,
            waiting_for=None, source_stalled=bool(clock.get("stalled")), source_stall_reason=clock.get("stall_reason"),
            row_count=row_count, row_count_at=row_count_at,
        ))

    def _recent_live_source_ms(self, topic, identity, applied):
        """Return the latest live change time in the last applied window, or False on read failure."""
        if type(applied) is not int or applied < 0 or identity is None:
            return None
        ident = identity if isinstance(identity, dict) else asdict(identity)
        try:
            low, _ = self.streams.bounds(topic, ident)
            messages = self.streams.messages(topic, ident, max(low, applied - 249))
        except Exception:
            return False
        for message in reversed(messages):
            if message.offset() > applied:
                continue
            stamp = _live_source_ms(message)
            if stamp is False:
                return False
            if type(stamp) is int:
                return stamp
        return None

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
    history = History(session_factory=get_session_factory(), target=adapters.history_target)
    return SourceDelivery(source_id=source.id, profile=profile, streams=streams,
                          target=StandardTarget(adapters.applier), application=Application(adapters.applier),
                          source=source, catalog=get_catalog_store(), history=history)
