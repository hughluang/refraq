"""Independent capture runtime for the site-level standard CDC installation."""

import argparse
from contextlib import ExitStack, closing
from datetime import timedelta
import os
from hashlib import sha256
from pathlib import Path
import signal
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic

from sqlalchemy.engine import make_url

from backend.core.config import get_settings
from backend.core.time import format_instant, utc_now
from backend.metadata.capture.control import (
    assign_runtime_owner, reconcile_published_scope, record_applied_evidence, source_control_transaction,
)
from backend.metadata.capture.credential_delivery import material_bundle
from backend.metadata.capture.delivery_composition import open_standard_delivery
from backend.metadata.capture.engines import _REGISTRY
from backend.metadata.capture.faults import RETRY_SECONDS, observe_fault
from backend.metadata.capture.installation import provider_files, rewrite_connect_config
from backend.metadata.capture.material import client_files, kafka_settings
from backend.metadata.capture.runtime_adapters import ConnectLifecycle, PrivateHTTP
from backend.metadata.capture.runtime_store import RuntimeBlocked
from backend.metadata.capture.scope import AUTHORITY_KEYS, included_tables
from backend.metadata.capture.setup_store import read, save, site_setup, transport_for, unseal
from backend.metadata.capture.standard_profile import build_profile
from backend.metadata.capture.store import list_operations, load_binding
from backend.metadata.capture.stream import Streams
from backend.metadata.errors import SourceCaptureControlConflict
from backend.metadata.mirrors.composition import compose_mirrors
from backend.metadata.mirrors.service import read_dispatch_scope
from backend.metadata.mirrors.standard_target import configured_directory, runtime_directory


STATE_DIRECTORY = Path("/var/lib/refraq/capture")
INSTANCE = "capture-runtime"
HEARTBEAT_SECONDS = 45
DRAIN_SECONDS = 15


def state_directory():
    return configured_directory("REFRAQ_CAPTURE_STATE_DIR", STATE_DIRECTORY)


def _ref(kind, payload):
    return "sha256:" + sha256(f"{kind}:{payload}".encode()).hexdigest()


def _evidence(command, *, stopped=False, installed=None, retired=None):
    observed = utc_now().isoformat()
    evidence = {key: command[key] for key in AUTHORITY_KEYS}
    evidence.update(operation_id=command["operation_id"], observed_at=observed,
                    target_fence_ref=_ref("fence", command["operation_id"]),
                    owner_exclusion_ref=_ref("owner", command["runtime_instance_id"]))
    if stopped:
        evidence.update(retired_commands_rejected_ref=_ref("retired", retired),
                        task_stopped_ref=_ref("task", command["operation_id"]),
                        source_session_stopped_ref=_ref("session", command["operation_id"]),
                        inflight_drained_ref=_ref("drain", command["operation_id"]))
    else:
        evidence.update(credential_installed_ref=_ref("installed", installed),
                        credential_revoked_ref=_ref("retired", retired))
    return evidence


class CaptureRuntime:
    def __init__(self, *, journal, instance, directory, credentials):
        self.credentials = credentials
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
            current["resources"].close()

    def poll_once(self, source_id):
        return self.poll_source(source_id)

    def poll_source(self, source_id, *, containment_only=False):
        with self.journal.source_lock(source_id):
            reconcile_published_scope(source_id)
            site_revision, site = site_setup(preview=True)
            if not site.get("configured"):
                self._drop(source_id)
                return "idle"
            with source_control_transaction(source_id) as (session, source):
                state = load_binding(session, source_id)
                if state is None:
                    return "idle"
                row = read(session, source_id)
                setup = unseal(row)
                stamp = [source.capture_revision, row.revision, site_revision, state["control_revision"]]
                tables = [entry["qualified_table"] for entry in included_tables(
                    read_dispatch_scope(session, source_id, state=state))]
                enabled = source.status == "active" and source.capture_credential_ciphertext and tables
            try:
                if not enabled or state["desired"] == "stopped":
                    return self._stop(source_id, site, stamp)
                if containment_only:
                    return "idle"
                delivery = self._run(source, site, setup, tables, stamp)
            except Exception as exc:
                self._observe_fault(source_id, stamp, exc)
                raise
            # Downstream delivery faults are separate from credential installation.
            try:
                result = drain(delivery, revision_check=lambda: require_current(source_id, stamp))
            except Exception as exc:
                self._observe_fault(source_id, stamp, exc, field="apply")
                raise
            observe(source_id, stamp, "applied", field="apply", clear=True)
            return result

    def _clients(self, source, profile, site, work, transport, version):
        current = self.live.get(source.id)
        if current and current["version"] == version:
            return current
        with ExitStack() as resources:
            private = Path(resources.enter_context(TemporaryDirectory(dir=work)))
            http = resources.enter_context(closing(connect_http(private, site)))
            connect = ConnectLifecycle(http, transport["connector_name"])
            adapters = compose_mirrors(get_settings())
            if adapters is None:
                raise RuntimeBlocked("recovery_target_unavailable")
            resources.callback(adapters.close)
            kafka = kafka_settings(private, site["bootstrap_servers"], site["identities"].get("kafka", {}))
            streams = Streams(kafka, "refraq-" + source.id, site["cluster_id"])
            resources.callback(streams.close)
            delivery = open_standard_delivery(source=source, profile=profile, streams=streams, adapters=adapters)
            self._drop(source.id)
            current = dict(version=version, connect=connect, delivery=delivery, resources=resources.pop_all())
            self.live[source.id] = current
            return current

    def _run(self, source, site, setup, tables, stamp):
        source_id = source.id
        engine = _REGISTRY[source.engine]
        transport = transport_for(site, source_id)
        work = self.directory / source_id
        work.mkdir(mode=0o700, exist_ok=True)
        history = site.get("history_revision", 0) if source.engine != "postgresql" else 0
        logical = transport["connector_name"] + "_" + sha256(
            f"{stamp[0]}:{stamp[1]}:{history}".encode()).hexdigest()[:32]
        with material_bundle(self.journal, work, transport["connector_name"], logical) as bundle:
            revision = bundle.name
            tls, schema, refs, dest = provider_files(bundle, source, engine, site, setup, transport, revision)
        profile = build_profile(source, tables, transport, tls, schema, {"partition": 0})
        command = assign_runtime_owner(source_id=source_id, runtime_instance_id=self.instance,
                                       profile_scope=profile.scope, material_revision=revision, setup_stamp=stamp)
        stamp[3] = command["control_revision"]
        require_current(source_id, stamp)
        phase = self.journal.accept(command)
        config = rewrite_connect_config(profile.configuration(command, source, refs), engine, dest)
        continued = None
        try:
            installed = self.credentials.publish(site, command, bundle, source.engine, stamp[2], applied=phase == "applied")
        except RuntimeBlocked as exc:
            # Do not reconfigure on uncertain delivery. Already-running tasks may continue
            # only under the same command, observed configuration and target fence.
            if phase != "applied" or not self.credentials.can_continue(command, revision, stamp[2], exc):
                raise
            installed = None
            continued = exc
        current = self._clients(source, profile, site, work, transport, (revision, stamp[2]))
        connect = current["connect"]
        require_current(source_id, stamp)
        if installed is None:
            if not connect.configured(config) or not connect.running():
                raise RuntimeBlocked("credential_store")
            self._observe_fault(source_id, stamp, continued)
        else:
            self._apply(connect, config, command, phase, stamp)
        require_current(source_id, stamp)
        fence = current["delivery"].prepare_authority(command)
        require_current(source_id, stamp)
        if phase != "applied":
            retired = self.credentials.retire(site, command, work, keep=revision)
            evidence = _evidence(command, installed=installed, retired=retired)
            evidence["target_fence_ref"] = fence
            self._ack(command, stamp, evidence)
        if installed is not None:
            observe(source_id, stamp, "applied")
        current["delivery"].source = source
        current["delivery"].profile = profile
        return current["delivery"]

    def _due(self, command):
        retry_at, code = self.journal.held(command)
        return retry_at is None or retry_at <= utc_now().timestamp(), code

    def _hold(self, command, exc):
        code, _ = observe_fault(exc)
        self.journal.hold(command, code or "unconfirmed", utc_now().timestamp() + RETRY_SECONDS)

    def _observe_fault(self, source_id, stamp, exc, *, field="delivery"):
        code, status = observe_fault(exc)
        if code is None:
            return
        observe(source_id, stamp, "unknown" if code == "unconfirmed" else "failed", code, field=field, http_status=status)

    def _apply(self, connect, config, command, phase, stamp):
        # Observe the old task stopped before rotating its file reference. A RUNNING
        # response immediately after PUT could otherwise describe the previous task.
        existing = connect.configuration()
        if existing != config and existing != {**config, "name": connect.name}:
            due, held = self._due(command)
            if not due:
                raise RuntimeBlocked(held or "configuration_outcome_uncertain")
            if existing is not None and existing.get("database.password") != config["database.password"]:
                if not connect.stopped():
                    if phase in {"pending", "uncertain", "stopping"}:
                        require_current(command["source_id"], stamp)
                        self.journal.mark(command, "stopping")
                        connect.stop()
                    if not connect.stopped():
                        raise RuntimeBlocked("stop_outcome_uncertain")
            require_current(command["source_id"], stamp)
            self.journal.mark(command, "uncertain")
            try:
                connect.configure(config)
            except Exception as exc:
                self._hold(command, exc)
                raise
            if not connect.configured(config):
                self.journal.hold(command, "unconfirmed", utc_now().timestamp() + RETRY_SECONDS)
                raise RuntimeBlocked("configuration_outcome_uncertain")
            self.journal.release(command)
        if not connect.running():
            # A connector that already reached applied stays stopped until an operator resumes it.
            if phase in {"observed", "applied"}:
                raise RuntimeBlocked("resume_outcome_uncertain")
            due, held = self._due(command)
            if phase == "resume_uncertain" and not due:
                raise RuntimeBlocked(held or "resume_outcome_uncertain")
            if not connect.stopped():
                raise RuntimeBlocked("resume_outcome_uncertain")
            require_current(command["source_id"], stamp)
            self.journal.mark(command, "resume_uncertain")
            try:
                connect.resume()
            except Exception as exc:
                self._hold(command, exc)
                raise
            if not connect.running():
                self.journal.hold(command, "unconfirmed", utc_now().timestamp() + RETRY_SECONDS)
                raise RuntimeBlocked("resume_outcome_uncertain")
            self.journal.release(command)
        if not connect.configured(config):
            raise RuntimeBlocked("configuration_outcome_uncertain")

    def _ack(self, command, stamp, evidence):
        source_id = command["source_id"]
        try:
            record_applied_evidence(source_id=source_id, operation_id=command["operation_id"],
                                    evidence=evidence, setup_stamp=stamp)
        except SourceCaptureControlConflict:
            # Restart after committing evidence but before marking the local journal.
            with source_control_transaction(source_id) as (session, _):
                state = load_binding(session, source_id)
                if not state or state.get("applied_revision") != command["control_revision"]:
                    raise RuntimeBlocked("capture_evidence_rejected") from None
            require_current(source_id, stamp)
        self.journal.mark(command, "applied")

    def _stop(self, source_id, site, stamp):
        with source_control_transaction(source_id) as (session, _):
            state = load_binding(session, source_id)
            if state is None:
                return "idle"
            commands = [op["command"] for op in list_operations(session, source_id)
                        if op["evidence"] is None and all(op["command"].get(key) == state.get(key) for key in AUTHORITY_KEYS)]
            command = commands[0] if len(commands) == 1 else None
        if command is None or command["kind"] != "stop":
            self._drop(source_id)
            return "idle"
        work = self.directory / source_id
        work.mkdir(mode=0o700, exist_ok=True)
        connector = transport_for(site, source_id)["connector_name"]
        phase = self.journal.accept(command)
        with TemporaryDirectory(dir=work) as private, closing(connect_http(private, site)) as http:
            connect = ConnectLifecycle(http, connector)
            if connect.exists() and not connect.stopped():
                due, held = self._due(command)
                if phase != "pending" and not due:
                    raise RuntimeBlocked(held or "stop_outcome_uncertain")
                require_current(source_id, stamp)
                self.journal.mark(command, "uncertain")
                try:
                    connect.stop()
                except Exception as exc:
                    self._hold(command, exc)
                    raise
                if not connect.stopped():
                    self.journal.hold(command, "unconfirmed", utc_now().timestamp() + RETRY_SECONDS)
                    return "pending"
                self.journal.release(command)
        require_current(source_id, stamp)
        self._drop(source_id)
        retired = self.credentials.retire(site, command, work)
        self._ack(command, stamp, _evidence(command, stopped=True, retired=retired))
        return "applied"


def drain(delivery, *, revision_check, seconds=DRAIN_SECONDS):
    """Apply further batches while messages are waiting, then yield to other Sources."""
    result = delivery.poll_once()
    deadline = monotonic() + seconds
    while getattr(delivery, "backlog", False) and monotonic() < deadline:
        revision_check()
        result = delivery.poll_once()
    return result


def require_current(source_id, stamp):
    with source_control_transaction(source_id) as (session, source):
        binding = load_binding(session, source_id)
        if not binding or stamp != [source.capture_revision, read(session, source_id).revision,
                                    read(session, "site").revision, binding["control_revision"]]:
            raise RuntimeBlocked("stale_authority")


def observe(source_id, stamp, state, error_code=None, *, field="delivery", http_status=None, clear=False):
    with source_control_transaction(source_id) as (session, source):
        row = read(session, source_id, lock=True)
        binding = load_binding(session, source_id)
        site = read(session, "site")
        if not binding or stamp != [source.capture_revision, row.revision, site.revision,
                                    binding["control_revision"]]:
            raise RuntimeBlocked("stale_authority")
        now = utc_now()
        if clear:
            status = dict(row.status)
            status.pop(field, None)
            row.status = status
            save(session, row)
            return
        previous = row.status.get(field) or {}
        same = (previous.get("stamp") == stamp and previous.get("state") == state
                and previous.get("error_code") == error_code)
        first_at = previous.get("first_at") if same and previous.get("first_at") else format_instant(now)
        retry_at = None
        if state in {"failed", "unknown"} and error_code:
            retry_at = previous.get("retry_at") if same and previous.get("retry_at") else format_instant(
                now + timedelta(seconds=RETRY_SECONDS))
        payload = dict(stamp=stamp, scope=":".join(str(part) for part in stamp), state=state,
                       error_code=error_code, observed_at=format_instant(now),
                       until=now.timestamp() + HEARTBEAT_SECONDS, first_at=first_at, retry_at=retry_at,
                       http_status=http_status if http_status is not None else previous.get("http_status") if same else None)
        row.status = dict(row.status, **{field: payload})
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
        path = runtime_directory() / "management.url"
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
        login = runtime_directory() / "management.url"
        if login.exists():
            os.environ.pop("DATABASE_URL", None)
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
