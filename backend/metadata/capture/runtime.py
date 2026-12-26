"""Independent capture runtime for the site-level standard CDC installation."""

import argparse
import os
from hashlib import sha256
from pathlib import Path
import signal
from threading import Event

from sqlalchemy.engine import make_url

from backend.core.config import get_settings
from backend.core.time import utc_now
from backend.metadata.capture.control import (
    assign_runtime_owner, reconcile_published_scope, record_applied_evidence, source_control_transaction,
)
from backend.metadata.capture.delivery_composition import open_standard_delivery
from backend.metadata.capture.engines import _REGISTRY
from backend.metadata.capture.installation import provider_files, rewrite_connect_config
from backend.metadata.capture.material import client_files, kafka_settings
from backend.metadata.capture.pairing import stage
from backend.metadata.capture.runtime_adapters import ConnectLifecycle, PrivateHTTP
from backend.metadata.capture.runtime_store import CommandJournal, RuntimeBlocked
from backend.metadata.capture.scope import AUTHORITY_KEYS, included_tables
from backend.metadata.capture.setup_store import read, save, site_setup, transaction, transport_for, unseal
from backend.metadata.capture.standard_profile import build_profile
from backend.metadata.capture.store import list_operations, load_binding
from backend.metadata.capture.stream import Streams
from backend.metadata.errors import SourceCaptureControlConflict
from backend.metadata.mirrors.composition import compose_mirrors
from backend.metadata.mirrors.service import read_dispatch_scope
from backend.metadata.sources.store import get_source_store


STATE_DIRECTORY = Path("/var/lib/refraq/capture")
INSTANCE = "capture-runtime"
HEARTBEAT_SECONDS = 45


def _ref(kind, payload):
    return "sha256:" + sha256(f"{kind}:{payload}".encode()).hexdigest()


def _evidence(command, *, stopped=False):
    observed = utc_now().isoformat()
    evidence = {key: command[key] for key in AUTHORITY_KEYS}
    evidence.update(operation_id=command["operation_id"], observed_at=observed,
                    target_fence_ref=_ref("fence", command["operation_id"]),
                    owner_exclusion_ref=_ref("owner", command["runtime_instance_id"]))
    if stopped:
        evidence.update(retired_commands_rejected_ref=_ref("retired", command["operation_id"]),
                        task_stopped_ref=_ref("task", command["operation_id"]),
                        source_session_stopped_ref=_ref("session", command["operation_id"]),
                        inflight_drained_ref=_ref("drain", command["operation_id"]))
    else:
        evidence.update(credential_installed_ref=_ref("installed", command["operation_id"]),
                        credential_revoked_ref=_ref("revoked", command["operation_id"]))
    return evidence


class CaptureRuntime:
    def __init__(self, *, journal, instance, directory):
        self.journal = journal
        self.instance = instance
        self.directory = Path(directory)
        self.live = {}

    def close(self):
        for source_id in list(self.live):
            self._drop(source_id)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def _drop(self, source_id):
        current = self.live.pop(source_id, None)
        if current:
            current["delivery"].close()
            current["http"].close()
            current["adapters"].close()

    def poll_once(self, source_id):
        return self.poll_source(source_id)

    def poll_source(self, source_id, *, containment_only=False):
        with self.journal.source_lock(source_id):
            reconcile_published_scope(source_id)
            _, site = site_setup(preview=True)
            if not site.get("enabled"):
                self._drop(source_id)
                return "idle"
            with source_control_transaction(source_id) as (session, source):
                state = load_binding(session, source_id)
                if state is None:
                    return "idle"
                tables = [entry["qualified_table"] for entry in included_tables(
                    read_dispatch_scope(session, source_id, state=state))]
                enabled = (source.status == "active" and source.capture_credential_ciphertext and tables)
            if not enabled or state.get("desired") == "stopped":
                return self._stop(source_id)
            if containment_only:
                return "idle"
            return self._run(source_id, site, tables)

    def _run(self, source_id, site, tables):
        source = get_source_store().get_source(source_id)
        engine = _REGISTRY[source.engine]
        transport = transport_for(site, source_id)
        work = self.directory / source_id
        work.mkdir(mode=0o700, exist_ok=True)
        revision = transport["connector_name"] + "_" + sha256(
            f"{source.capture_revision}:{read_revision(source_id)}".encode()).hexdigest()[:32]
        bundle = work / revision
        bundle.mkdir(mode=0o700, exist_ok=True)
        setup = source_setup(source_id)
        tls, schema, refs, dest = provider_files(bundle, source, engine, site, setup, transport, revision)
        profile = build_profile(source, tables, transport, tls, schema, {"partition": 0})
        command = assign_runtime_owner(source_id=source_id, runtime_instance_id=self.instance,
                                       profile_scope=profile.scope)
        staged = stage_revision(source_id, bundle, revision)
        if not staged:
            return "pending"
        config = rewrite_connect_config(profile.configuration(command, source, refs), engine, dest)
        current = self.live.get(source_id)
        if current is None or current["revision"] != revision:
            self._drop(source_id)
            http = connect_http(work, site)
            connect = ConnectLifecycle(http, transport["connector_name"])
            adapters = compose_mirrors(get_settings())
            if adapters is None:
                http.close()
                raise RuntimeBlocked("recovery_target_unavailable")
            kafka = kafka_settings(work, site["bootstrap_servers"], site["identities"]["kafka"])
            streams = Streams(kafka, "refraq-" + source_id, site["cluster_id"])
            delivery = open_standard_delivery(source=source, profile=profile, streams=streams, adapters=adapters)
            self.live[source_id] = dict(revision=revision, http=http, connect=connect, adapters=adapters,
                                        delivery=delivery, profile=profile)
            current = self.live[source_id]
        connect = current["connect"]
        phase = self.journal.accept(command)
        if not connect.configured(config):
            if phase != "pending":
                raise RuntimeBlocked("configuration_outcome_uncertain")
            self.journal.mark(command, "uncertain")
            connect.configure(config)
            if not connect.configured(config):
                raise RuntimeBlocked("configuration_outcome_uncertain")
        if not connect.running():
            if phase in {"resume_uncertain", "observed", "applied"}:
                raise RuntimeBlocked("resume_outcome_uncertain")
            self.journal.mark(command, "resume_uncertain")
            connect.resume()
            if not connect.running():
                raise RuntimeBlocked("resume_outcome_uncertain")
        mark_live(source_id, revision)
        try:
            record_applied_evidence(source_id=source_id, operation_id=command["operation_id"],
                                    evidence=_evidence(command))
        except SourceCaptureControlConflict:
            with source_control_transaction(source_id) as (session, _):
                state = load_binding(session, source_id)
                if state.get("applied_revision") != command["control_revision"]:
                    raise RuntimeBlocked("capture_evidence_rejected") from None
        self.journal.mark(command, "applied")
        current["delivery"].source = source
        current["delivery"].profile = profile
        return current["delivery"].poll_once()

    def _stop(self, source_id):
        with source_control_transaction(source_id) as (session, source):
            state = load_binding(session, source_id)
            if state is None:
                return "idle"
            commands = [op["command"] for op in list_operations(session, source_id)
                        if op["evidence"] is None and all(op["command"].get(key) == state.get(key) for key in AUTHORITY_KEYS)]
            command = commands[0] if len(commands) == 1 else None
        if command is None or command["kind"] != "stop":
            self._drop(source_id)
            return "idle"
        current = self.live.get(source_id)
        if current is None:
            _, site = site_setup(preview=True)
            transport = transport_for(site, source_id)
            http = connect_http(self.directory / source_id, site)
            connect = ConnectLifecycle(http, transport["connector_name"])
        else:
            connect, http = current["connect"], current["http"]
        phase = self.journal.accept(command)
        if connect.exists() and not connect.stopped():
            if phase in {"uncertain", "observed", "applied"}:
                raise RuntimeBlocked("stop_outcome_uncertain")
            self.journal.mark(command, "uncertain")
            connect.stop()
            if not connect.stopped():
                if current is None:
                    http.close()
                return "pending"
        try:
            record_applied_evidence(source_id=source_id, operation_id=command["operation_id"],
                                    evidence=_evidence(command, stopped=True))
        except SourceCaptureControlConflict:
            raise RuntimeBlocked("capture_evidence_rejected") from None
        self.journal.mark(command, "applied")
        clear_live(source_id)
        self._drop(source_id)
        if current is None:
            http.close()
        return "applied"


def read_revision(source_id):
    with transaction() as session:
        return read(session, source_id).revision


def source_setup(source_id):
    with transaction() as session:
        return unseal(read(session, source_id))


def stage_revision(source_id, directory, name):
    with transaction() as session:
        row = read(session, source_id, lock=True)
        if row.status.get("installed") == name and row.status.get("staged") == name:
            return True
        stage(row, directory, name)
        save(session, row)
        return row.status.get("installed") == name


def mark_live(source_id, name):
    with transaction() as session:
        row = read(session, source_id, lock=True)
        row.status = dict(row.status, live=name)
        save(session, row)


def clear_live(source_id):
    with transaction() as session:
        row = read(session, source_id, lock=True)
        status = dict(row.status)
        status.pop("live", None)
        row.status = status
        save(session, row)


def connect_http(directory, site):
    directory = Path(directory)
    directory.mkdir(mode=0o700, exist_ok=True)
    files = client_files(directory, "connect", site["identities"]["connect"])
    return PrivateHTTP(origin=site["connect_origin"], timeout_seconds=5, max_response_bytes=1048576, **files)


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--dispatch-recovery", metavar="OPERATION_ID")
    return parser


def load_management_url():
    value = os.environ.get("DATABASE_URL")
    if not value:
        path = Path("/run/refraq-capture/management.url")
        value = path.read_text().strip()
    url = make_url(value)
    if url.get_backend_name() != "postgresql":
        raise RuntimeBlocked("management_database_required")
    return value


def main():
    from backend.metadata.capture.supervisor import supervise

    args = build_parser().parse_args()
    stopping = Event()
    handlers = {}
    try:
        for signum in (signal.SIGTERM, signal.SIGINT):
            handlers[signum] = signal.signal(signum, lambda *_: stopping.set())
        os.environ["DATABASE_URL"] = load_management_url()
        os.environ.setdefault("REFRAQ_STORE_BACKEND", "persistent")
        get_settings.cache_clear()
        return supervise(args, stopping)
    except Exception:
        print("capture_runtime_blocked", flush=True)
        return 2
    finally:
        for signum, handler in handlers.items():
            signal.signal(signum, handler)


if __name__ == "__main__":
    raise SystemExit(main())
