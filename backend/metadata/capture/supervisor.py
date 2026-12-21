"""Discover assignments from Management and reconcile independently per Source."""

import re
import shutil
from contextlib import ExitStack, closing
from hashlib import sha256
from tempfile import TemporaryDirectory

import psycopg
from backend.core.config import get_settings
from backend.core.db import get_session_factory, session_scope
from backend.metadata.capture import ca_library
from backend.metadata.capture.control import (
    reconcile_published_scope,
    source_control_transaction,
)
from backend.metadata.capture.diagnostics import RuntimeDiagnostics
from backend.metadata.capture.engines import _REGISTRY
from backend.metadata.capture.installation import (
    ensure_owner,
    installation,
    recover_owner,
    verify_services,
)
from backend.metadata.capture.material import install
from backend.metadata.capture.precheck import resolve_capture_login
from backend.metadata.capture.recovery_dispatch import dispatch_recovery
from backend.metadata.capture.runtime_store import (
    REPORTED_FAULTS,
    CommandJournal,
    RuntimeBlocked,
)
from backend.metadata.capture.setup_store import observe, read, reserve, unseal
from backend.metadata.capture.store import load_binding
from backend.metadata.capture.transport_check import check_transport
from backend.metadata.capture.transport_config import CaptureTransport
from backend.metadata.mirrors.composition import compose_diagnostics, compose_mirrors
from backend.metadata.mirrors.diagnostic_schemas import DiagnosticPolicy
from backend.metadata.mirrors.recovery_store import RecoveryRow
from backend.metadata.mirrors.service import read_dispatch_scope
from backend.metadata.sources.access import decrypt_access_blob
from sqlalchemy import select


def probe_login(source, directory, data):
    access = decrypt_access_blob(source.access_ciphertext)
    user, password, origin = resolve_capture_login(
        request_username=None,
        request_password=None,
        stored_ciphertext=source.capture_credential_ciphertext,
        access=access,
    )
    if origin != "stored":
        raise RuntimeBlocked("credential_unavailable")
    ca = install(directory, "probe.ca", data["identities"]["source"]["ca"])
    endpoint = dict(host=access["host"], port=access["port"], password=password)
    if source.engine == "postgresql":
        with psycopg.connect(
            **endpoint,
            user=user,
            dbname=access["database"],
            sslmode="verify-full",
            sslrootcert=ca,
            connect_timeout=10,
        ):
            return
    options = {"service_name": access["service_name"]} if source.engine == "oracle" else {}
    with _REGISTRY[source.engine].profile.default_connect(
        **endpoint, username=user, database=access.get("database"), tls={"ca_file": ca}, timeout=10, **options
    ):
        pass


def probe(source, site, data, request, directory, report):
    """Read-only. No installation, assignment authorization or connector writes."""
    ids = {}
    result = check_transport(
        source.engine,
        CaptureTransport(**data["transport"]),
        identities=data["identities"],
        runtime=True,
        cluster_ids=ids,
    )
    report["transport"] = result.model_dump(mode="json")
    request["cluster_id"] = ids.get("kafka")
    report["source"] = report["target"] = "unavailable"
    if source.capture_credential_ciphertext:
        try:
            probe_login(source, directory, data)
            report["source"] = "verified"
        except Exception:
            report["source"] = "blocked"
    if site.get("target"):
        try:
            with closing(compose_mirrors(get_settings(), target=site["target"])):
                report["target"] = "verified"
        except Exception:
            report["target"] = "blocked"
    services = verify_services(directory, data, site, request, {"source_id": source.id}, report)
    if (
        not data["identities"].get("kafka")
        or not data["identities"].get("connect", {}).get("key")
        or result.kafka != "reachable"
        or result.cluster_mismatch
        or not request["cluster_id"]
        or result.connect_tls != "verified"
        or result.plugin != "installed"
        or report["target"] != "verified"
        or report["source"] != "verified"
    ):
        raise RuntimeBlocked("readiness_unknown_or_failed")
    return services


class Supervisor:
    def __init__(self, journal, instance, assemble):
        self.journal, self.instance, self.assemble = journal, instance, assemble
        self.live = {}
        self.diagnostics = None

    def remove(self, sid):
        existing = self.live.pop(sid, None)
        if existing:
            existing[2].close()

    def close(self):
        for sid in list(self.live):
            self.remove(sid)

    def tick(self, sid, *, recovery=None):
        reconcile_published_scope(sid)
        with source_control_transaction(sid) as (session, source):
            row, site_row = read(session, sid), read(session, "site")
            if row.status.get("instance") != self.instance:
                self.remove(sid)
                return False
            data = ca_library.resolve(session, sid, unseal(row))
            site = unseal(site_row)
            state = load_binding(session, sid) or {}
            tables = read_dispatch_scope(session, sid, state=state) if state else []
            stamp = [row.revision, site_row.revision, source.capture_revision]
            status = dict(row.status)
            ticket = status.get("request")
            if status.get("stamp") != stamp:
                status.pop("report", None)
            explicit = recovery is not None
            if session is not None and not recovery and get_settings().mirror_recovery_retry_delays_seconds:
                operations = session.scalars(
                    select(RecoveryRow).where(RecoveryRow.source_id == sid).order_by(RecoveryRow.operation_id)
                )
                recovery = next(
                    (
                        op.operation_id
                        for op in operations
                        if op.journal.get("state") in ("pending", "invalidated", "submitting", "dispatched")
                        and op.journal["request"]["action"] in ("retry", "run_now")
                        and op.operation_id != state.get("allocation", {}).get("command", {}).get("operation_id")
                    ),
                    None,
                )
        observed = (sid, self.instance, stamp, ticket)
        key = (stamp, tables, status.get("provider_revision"), status.get("cluster_id"))
        current = self.live.get(sid)
        enabled = (
            source.status == "active"
            and source.capture_credential_ciphertext
            and any(r["included"] for r in tables)
        )
        report = {}
        try:
            if (
                state.get("desired") == "stopped"
                and state.get("owner_epoch")
                and not state.get("stop_ack")
                and not enabled
            ):
                self._stop(sid, state, site, data, current)
                with source_control_transaction(sid) as (session, _):
                    stopped = (load_binding(session, sid) or {}).get("stop_ack")
                observe(*observed, "stopped" if stopped else "pending")
                return True
            if ticket and not status.get("report") and not explicit:
                request = self._request(data, stamp, source, tables)
                with TemporaryDirectory(dir=self.journal.directory) as directory:
                    probe(source, site, data, request, directory, report)
                    if key[3] and key[3] != request["cluster_id"]:
                        raise RuntimeBlocked("configured_scope_mismatch")
                observe(*observed, "verified", report=report)
                return True
            if not enabled:
                if explicit:
                    return False
                self.remove(sid)
                observe(*observed, "idle")
                return True
            if current is None or key[:3] != current[0][:3]:
                self._load(source, state, data, site, tables, observed, report, key)
            runtime = self.live[sid][1]
            if recovery:
                result = dispatch_recovery(
                    settings=get_settings(),
                    session_factory=get_session_factory(),
                    operation_id=recovery,
                    source_id=sid,
                    signals=runtime.signals,
                )
                if result == "dispatched":
                    recover_owner(sid, runtime, recovery)
                if explicit or result in {"invalidated", "submitting"}:
                    return result in {"invalidated", "dispatched", "applied"}
            if not observe(*observed, None):
                return False
            ensure_owner(sid, runtime)
            result = runtime.poll_once(sid)
            if self.diagnostics:
                try:
                    self.diagnostics.sample_source(sid, runtime)
                except Exception:
                    print("capture_diagnostic_sample_unavailable", flush=True)
            with source_control_transaction(sid) as (session, _):
                binding = load_binding(session, sid) or {}
                applied = (
                    result in ("idle", "applied")
                    and binding.get("desired") == "configured"
                    and binding.get("applied_revision") == binding.get("control_revision")
                )
            if observe(*observed, "applied" if applied else "pending", report=report or None) and applied:
                base = self.journal.directory / "provider" / sha256(sid.encode()).hexdigest()
                for path in base.glob("rev-*"):
                    if path.name != f"rev-{key[2]}" and path.name[4:].isdigit() and int(path.name[4:]) < key[2]:
                        shutil.rmtree(path)
            return True
        except Exception as exc:
            code = str(exc) if isinstance(exc, RuntimeBlocked) and str(exc) in REPORTED_FAULTS else "blocked"
            observe(*observed, code, report=report or {"installation": "blocked"})
            return False

    def _request(self, data, stamp, source, tables):
        access = decrypt_access_blob(source.access_ciphertext)
        return dict(
            instance=self.instance,
            revision=stamp,
            engine=source.engine,
            tables=tables,
            source={
                k: access[k]
                for k in ("host", "port", "database", "schema", "service_name", "owner")
                if k in access
            },
            transport=data["transport"],
            endpoints=data["endpoints"],
            signal_table=data.get("signal_table"),
        )

    def _load(self, source, state, data, site, tables, observed, report, key):
        sid = source.id
        request = self._request(data, key[0], source, tables)
        with ExitStack() as resources:
            directory = resources.enter_context(TemporaryDirectory(dir=self.journal.directory))
            services = probe(source, site, data, request, directory, report)
            base = self.journal.directory / "provider" / sha256(sid.encode()).hexdigest()
            if key[3] and key[3] != request["cluster_id"]:
                raise RuntimeBlocked("configured_scope_mismatch")
            provider = base / ("rev-" + str(key[2]))
            provider.mkdir(mode=0o700, parents=True, exist_ok=True)
            base.chmod(0o700)
            entry = installation(source, state, data, site, request, services, directory, provider)
            clients = []
            try:
                runtime = self.assemble(entry, self.journal, clients)
            finally:
                for client in clients:
                    resources.callback(client.close)
            resources.callback(runtime.delivery.close)
            runtime.setup_stamp = key[0]
            runtime.delivery._load_installation()
            runtime.delivery._validate_manifest(tables)
            runtime.profile.validate_source(source)
            if not observe(*observed, "prepared", report=report, lock=True, cluster_id=request["cluster_id"]):
                raise RuntimeBlocked("published_scope_changed")
            self.remove(sid)
            self.live[sid] = (key, runtime, resources.pop_all())

    def _stop(self, sid, state, site, data, current):
        if current:
            current[1].poll_source(sid, containment_only=True)
            self.remove(sid)
            return
        from backend.metadata.capture.credentials import CredentialFiles
        from backend.metadata.capture.installation import private_service, trust
        from backend.metadata.capture.runtime import CaptureRuntime
        from backend.metadata.capture.runtime_adapters import (
            MANDATORY_READINESS_CHECKS,
            ConnectLifecycle,
            PrivateHTTP,
            ReadinessSignals,
        )

        with ExitStack() as resources:
            directory = resources.enter_context(TemporaryDirectory(dir=self.journal.directory))

            def client(role, origin):
                return resources.enter_context(
                    closing(PrivateHTTP(**private_service(directory, role, origin, data["identities"][role])))
                )

            profile = state["allocation"]["scope"]["profile"]
            with source_control_transaction(sid) as (_, source):
                engine = _REGISTRY[source.engine]
            signals = ReadinessSignals(
                client("gateway", data["endpoints"]["gateway"]),
                engine=engine,
                runtime_instance_id=self.instance,
                required_checks=MANDATORY_READINESS_CHECKS,
                max_age_seconds=30,
                verifier=trust(site["trust"]["gateway"]),
                scope=profile,
            )
            root = self.journal.directory / "provider" / sha256(sid.encode()).hexdigest()
            runtime = CaptureRuntime(
                journal=self.journal,
                signals=signals,
                credentials=CredentialFiles(root, provider_directory=str(root)),
                connect=ConnectLifecycle(
                    client("connect", data["transport"]["connect_origin"]), profile["connector_name"]
                ),
            )
            runtime.poll_source(sid, containment_only=True)


def supervise(config, args, stopping, assemble):
    interval, capacity = config["poll_interval_seconds"], config["capacity"]
    instance, validity = config["runtime_instance_id"], config["heartbeat_valid_seconds"]
    if (
        not re.fullmatch(r"[a-zA-Z0-9_.-]{1,64}", instance)
        or any(type(v) is not int for v in (interval, capacity, validity))
        or not 0 < interval <= 3600
        or not 0 < capacity <= 100
        or not interval < validity <= 86400
    ):
        raise RuntimeBlocked("explicit_poll_bounds_required")
    with (
        closing(CommandJournal(config["state_directory"])) as journal,
        closing(Supervisor(journal, instance, assemble)) as worker,
    ):
        if not journal.directory.is_absolute():
            raise RuntimeBlocked("private_state_directory_required")
        with ExitStack() as stack:
            if "diagnostics" in config:
                store, scope, _ = compose_diagnostics(get_settings(), transaction=session_scope)
                worker.diagnostics = RuntimeDiagnostics(
                    policy=DiagnosticPolicy.model_validate(config["diagnostics"]),
                    wait_seconds=interval,
                    store=store,
                    read_scope=scope,
                )
                stack.callback(worker.diagnostics.close)
                worker.diagnostics.start()
            while not stopping.is_set():
                assigned = reserve(instance, capacity, validity)
                for sid in set(worker.live) - set(assigned):
                    worker.remove(sid)
                if args.dispatch_recovery:
                    with session_scope() as session:
                        operation = session.get(RecoveryRow, args.dispatch_recovery)
                        if not operation or operation.source_id not in assigned:
                            return 2
                        assigned = [operation.source_id]
                if worker.diagnostics:
                    worker.diagnostics.groups = {instance: assigned}
                    worker.diagnostics.begin_round()
                blocked = False
                for sid in assigned:
                    try:
                        if not worker.tick(sid, recovery=args.dispatch_recovery):
                            blocked = True
                    except Exception:
                        print("capture_source_blocked", flush=True)
                        blocked = True
                if worker.diagnostics:
                    worker.diagnostics.end_round()
                if args.once or args.dispatch_recovery:
                    return 2 if blocked else 0
                stopping.wait(interval)
    return 0
