"""Serialized setup edits and capacity reservations. No network calls within a transaction."""

import json
from contextlib import contextmanager
from copy import deepcopy

from backend.admin.audit import persist_audit_event
from backend.core.config import get_settings
from backend.core.db import Base, session_scope
from backend.core.secrets import decrypt_secret, encrypt_secret
from backend.core.time import utc_now
from backend.metadata.capture import ca_library, credential_delivery
from backend.metadata.capture.control import (
    source_control_transaction,
)
from backend.metadata.capture.engines import CONNECTOR_VERSION
from backend.metadata.capture.setup_config import merge_setup, project
from backend.metadata.capture.store import load_binding
from backend.metadata.mirrors.errors import reject
from backend.metadata.mirrors.service import read_published_scope
from backend.metadata.sources.access import decrypt_access_blob
from backend.metadata.sources.store import get_source_store
from sqlalchemy import JSON, ForeignKey, Integer, String, Text, select
from sqlalchemy.orm import Mapped, mapped_column


class SetupRow(Base):
    __tablename__ = "mirror_setup"

    scope: Mapped[str] = mapped_column(String(80), primary_key=True)
    source_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("sources.id", ondelete="CASCADE"), unique=True
    )
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    ciphertext: Mapped[str | None] = mapped_column(Text)
    status: Mapped[dict] = mapped_column(JSON, nullable=False)


@contextmanager
def transaction():
    if get_settings().store_backend == "memory":
        with get_source_store().capture_lock:
            yield None
    else:
        with session_scope() as session:
            yield session


def read(session, key, *, lock=False):
    if session is None:
        row = get_source_store().mirror_setup.get(key)
        if row:
            return SetupRow(
                scope=key,
                source_id=row.source_id,
                revision=row.revision,
                ciphertext=row.ciphertext,
                status=deepcopy(row.status),
            )
    else:
        row = session.get(SetupRow, key, with_for_update=lock)
        if row:
            return row
    return SetupRow(scope=key, source_id=None if key == "site" else key, revision=0, status={})


def save(session, row):
    if session is None:
        get_source_store().mirror_setup[row.scope] = row
    else:
        session.add(row)
        session.flush()


def unseal(row):
    if row.ciphertext:
        try:
            return json.loads(decrypt_secret(row.ciphertext))
        except Exception:
            reject("MIRROR_CREDENTIAL_UNAVAILABLE", 503)
    return {}


def audit(session, actor, scope, action, detail):
    persist_audit_event(
        session=session,
        actor_user_id=actor[0],
        actor_token_id=actor[1],
        resource_type="mirror_setup",
        resource_id=scope,
        action="mirror_setup." + action,
        result="success",
        detail=detail,
    )


def snapshot(source_id, *, patch=None, actor=None):
    with source_control_transaction(source_id) as (session, source):
        row = read(session, source_id, lock=True)
        data = unseal(row)
        if patch is not None:
            if patch.revision != row.revision:
                reject("MIRROR_CONTROL_CONFLICT")
            data = merge_setup(data, patch)
            row.ciphertext = encrypt_secret(json.dumps(data))
            row.revision += 1
            save(session, row)
            audit(session, actor, source_id, "save", {"revision":row.revision})
        access = decrypt_access_blob(source.access_ciphertext)
        count = sum(t["included"] for t in read_published_scope(session, source_id))
        site = read(session, "site")
        binding = load_binding(session, source_id)
        delivery = delivery_summary(source, row, site, binding, count)
        fault = capture_fault(source, row, site, binding, count)
        from hashlib import sha256
        connector = "refraq_" + sha256(source_id.encode()).hexdigest()[:24]
        return dict(revision=row.revision, **project(data), credential_delivery=delivery, capture_fault=fault,
            connector_name=connector,
            access={k:access[k] for k in ("host","port","database","schema","service_name","owner") if k in access},
            capture_credential_updated_at=source.capture_credential_updated_at,
            enabled_count=count,
            connector_version=CONNECTOR_VERSION, capture_revision=source.capture_revision,
            engine=source.engine, capture_credential_set=bool(source.capture_credential_ciphertext),
            snapshot_window=source.snapshot_window, name=source.name)


def configured():
    with transaction() as session:
        return bool(read(session, "site").status.get("configured", False))


def progress(principal):
    from backend.metadata.mirrors.models import MirrorRow
    from backend.metadata.mirrors.service import storage
    from backend.metadata.source_access import source_ids_for
    from backend.metadata.sources.store import ALL_SOURCES

    scope = source_ids_for(principal, "metadata:read")
    visible = None if scope.all_sources else scope.source_ids
    records, _ = get_source_store().list_sources(
        visible_ids=ALL_SOURCES if visible is None else visible
    )
    capture_source_count = sum(1 for row in records if row.capture_credential_ciphertext)
    store = storage()
    sync_table_count = published_count = 0
    with store.transaction() as session:
        if store.database(session) is None:
            rows = (
                mirror for mirror in store.mirrors.values()
                if visible is None or mirror["source_id"] in visible
            )
            for mirror in rows:
                if mirror["enabled"]:
                    sync_table_count += 1
                if mirror.get("published_generation_id"):
                    published_count += 1
        else:
            query = select(MirrorRow.enabled, MirrorRow.state)
            if visible is not None:
                query = query.where(MirrorRow.source_id.in_(visible or {"__none__"}))
            for enabled, state in session.execute(query):
                if enabled:
                    sync_table_count += 1
                if state.get("published_generation_id"):
                    published_count += 1
    with transaction() as session:
        site = read(session, "site")
        active = bool(site.status.get("configured"))
        ready = health(site)["sync_ready"]
    return dict(
        configured=active, sync_ready=ready,
        capture_source_count=capture_source_count,
        sync_table_count=sync_table_count,
        published_count=published_count,
    )


def heartbeat_runtime(*, valid_seconds=45, revision=None, credential_store="unknown",
                      credential_read="unknown", credential_error=None):
    if credential_error not in {None, "credential_store", "credential_receiver_unavailable"}:
        raise ValueError("invalid_credential_error")
    if credential_read not in {"pass", "fail", "unknown"}:
        raise ValueError("invalid_credential_read_status")
    if credential_store not in {"pass", "fail", "unknown"}:
        raise ValueError("invalid_credential_store_status")
    if type(valid_seconds) is not int or not 0 < valid_seconds <= 86400:
        raise ValueError("explicit_heartbeat_bounds_required")
    with transaction() as session:
        row = read(session, "site", lock=True)
        until = utc_now().timestamp() + valid_seconds
        row.status = dict(row.status, runtime_until=until)
        if revision is not None and revision == row.revision:
            row.status.update(credential_error=credential_error, credential_store=credential_store, credential_read=credential_read,
                              credential_until=until, credential_site_revision=revision)
        save(session, row)


def runtime_sources():
    store = get_source_store()
    records, _ = store.list_sources()
    ids = []
    if get_settings().store_backend == "memory":
        for source in records:
            if load_binding(None, source.id) is not None:
                ids.append(source.id)
        return ids
    from backend.core.db import session_scope
    with session_scope() as session:
        for source in records:
            if load_binding(session, source.id) is not None:
                ids.append(source.id)
    return ids


def health(row):
    now = utc_now().timestamp()
    status = row.status
    until = status.get("runtime_until") or 0
    online = until > now
    fresh = online and status.get("credential_until", 0) > now and status.get("credential_site_revision") == row.revision
    writer = status.get("credential_store", "unknown") if fresh else "unknown"
    reader = status.get("credential_read", "unknown") if fresh else "unknown"
    result = dict(runtime_online=online, credential_store=writer, credential_read=reader,
                  sync_ready=bool(status.get("configured")) and writer == reader == "pass")
    if fresh and status.get("credential_error"):
        result["credential_error"] = status["credential_error"]
    if not online:
        result["runtime_reason"] = "never_seen" if until <= 0 else "stale"
    return result


def delivery_summary(source, row, site, binding, count):
    result = dict(state="saved", observed_at=None, error_code=None)
    if not binding:
        return result
    stopping = binding["desired"] == "stopped" and binding.get("owner_epoch") and not binding.get("stop_ack")
    if not stopping and (not source.capture_credential_ciphertext or not count or source.status != "active"):
        return result
    observation = row.status.get("delivery", {})
    stamp = [source.capture_revision, row.revision, site.revision, binding["control_revision"]]
    if not health(site)["runtime_online"]:
        return dict(result, state="unknown", error_code="runtime")
    if observation.get("stamp") != stamp:
        return dict(result, state="pending")
    if observation["until"] <= utc_now().timestamp():
        return dict(result, state="unknown", observed_at=observation["observed_at"])
    return {key: observation.get(key) for key in (
        "state", "observed_at", "error_code", "first_at", "retry_at", "http_status")}


def _current_observation(source, row, site, binding, count, field):
    if not binding:
        return None
    stopping = binding["desired"] == "stopped" and binding.get("owner_epoch") and not binding.get("stop_ack")
    if not stopping and (not source.capture_credential_ciphertext or not count or source.status != "active"):
        return None
    observation = row.status.get(field, {})
    stamp = [source.capture_revision, row.revision, site.revision, binding["control_revision"]]
    if (not health(site)["runtime_online"] or observation.get("stamp") != stamp
            or observation.get("until", 0) <= utc_now().timestamp()):
        return None
    return observation


def capture_fault(source, row, site, binding, count):
    """Return the current apply-stage fault, or a classified delivery fault."""
    apply = _current_observation(source, row, site, binding, count, "apply")
    if apply and apply.get("state") == "failed":
        return {key: apply.get(key) for key in (
            "state", "observed_at", "error_code", "first_at", "retry_at", "http_status")}
    delivery = delivery_summary(source, row, site, binding, count)
    if delivery.get("state") == "failed" or (
            delivery.get("state") == "unknown" and delivery.get("error_code") not in {None, "runtime"}):
        return delivery
    return None


def resolve_site(session, data):
    for spec in data.get("identities",{}).values():
        if spec.get("ca_id"):
            spec["ca"] = decrypt_secret(ca_library.get(session,spec["ca_id"]).ciphertext)
    return data


def site_setup(patch=None, *, actor=None, preview=False, verified_cluster=None):
    with transaction() as session:
        row = read(session, "site", lock=patch is not None)
        data = unseal(row)
        if data.get("configured") and not row.status.get("configured"):
            data["configured"] = False
        if patch is not None:
            if patch.revision != row.revision:
                reject("MIRROR_CONTROL_CONFLICT")
            data = merge_setup(data,patch)
            changed = patch.identities.keys() | patch.rotate_ca.keys()
            if "history" in changed or ("kafka" in changed and "history" not in data["identities"]):
                data["history_revision"] = row.revision + 1
            for role, spec in data["identities"].items():
                if spec.get("ca"):
                    key, info, _, _ = ca_library._parse(spec["ca"])
                    if not preview:
                        if (session.get(ca_library.Authority,key) if session is not None else
                                get_source_store().mirror_cas.get(key)) is None:
                            ca_library.create(session,ca_library.ImportCa(name=info[0]["subject"][:128] or role,pem=spec["ca"]))
                        spec.pop("ca")
                        spec["ca_id"] = key
                if role in changed and spec.get("ca_id"):
                    ca=ca_library.get(session,spec["ca_id"],lock=True)
                    if not ca.enabled or ca.expires_at<=utc_now():
                        reject("MIRROR_CA_UNAVAILABLE",422)
            if not preview:
                if data.get("configured"):
                    if not verified_cluster or data.get("cluster_id",verified_cluster)!=verified_cluster:
                        reject("MIRROR_CONTROL_CONFLICT")
                    if not health(row)["runtime_online"]:
                        reject("MIRROR_INSTANCE_REQUIRED",422)
                    data.update(cluster_id=verified_cluster,bound=True)
                row.ciphertext = encrypt_secret(json.dumps(data))
                row.revision += 1
                row.status=dict(row.status,configured=bool(data.get("configured")))
                audit(session, actor,"site","save",{"revision":row.revision,"fields":sorted(patch.model_fields_set)})
                save(session,row)
        if preview:
            return row.revision,resolve_site(session,data)
        selected={role:ca_library.describe(ca_library.get(session,spec["ca_id"]))
                  for role,spec in data.get("identities",{}).items() if spec.get("ca_id")}
        return dict(revision=row.revision, connector_version=CONNECTOR_VERSION, configured=bool(data.get("configured")),
                    bound=bool(data.get("bound")), **health(row), **project(data, selected))


def transport_for(site, source_id):
    from hashlib import sha256
    prefix="refraq_" + sha256(source_id.encode()).hexdigest()[:24]
    return dict(bootstrap_servers=site["bootstrap_servers"],connect_origin=site["connect_origin"],
                connector_name=prefix,topic_prefix=prefix)


def _client_principal(draft, role):
    from cryptography import x509

    cert = draft.get("identities", {}).get(role, {}).get("cert")
    if not cert:
        return None
    try:
        names = x509.load_pem_x509_certificate(cert.encode()).subject.get_attributes_for_oid(
            x509.NameOID.COMMON_NAME)
    except Exception:
        return False
    value = names[0].value if names else None
    return "CN=" + value if isinstance(value, str) and value else None


def _kafka_cause(transport, draft):
    evidence = getattr(transport, "evidence", None)
    kafka = getattr(evidence, "kafka", None) if evidence is not None else None
    issue = getattr(kafka, "issue", None)
    if transport.kafka == "timeout" or issue == "timeout":
        return {"code": "timeout"}
    if issue == "tls":
        return {"code": "tls"}
    if issue == "authentication":
        return {"code": "authentication"}
    if (transport.kafka == "denied" or issue == "authorization"
            or getattr(kafka, "topic_access", None) == "denied"
            or getattr(kafka, "group_access", None) == "denied"):
        missing = [name for name, access in (("topic", getattr(kafka, "topic_access", None)),
                                             ("group", getattr(kafka, "group_access", None)))
                   if access == "denied"]
        cause = {"code": "permission_denied", "missing": missing or ["topic", "group"],
                 "topic_prefix": "refraq_", "group_prefix": "refraq-"}
        principal = _client_principal(draft, "kafka")
        if principal is False:
            cause["principal_unreadable"] = True
        elif principal:
            cause["principal"] = principal
        return cause
    return {"code": "unreachable"}


def _connect_cause(transport):
    evidence = getattr(transport, "evidence", None)
    connect = getattr(evidence, "connect", None) if evidence is not None else None
    root = getattr(connect, "root", None)
    issue = getattr(root, "issue", None)
    if issue == "tls":
        return {"code": "tls"}
    if transport.connect == "timeout" or issue in ("timeout", "deadline"):
        return {"code": "timeout"}
    if getattr(root, "status", None) in (401, 403):
        return {"code": "client_rejected", "status": root.status}
    denied, statuses = [], set()
    for name in ("status", "config", "offsets"):
        status = getattr(getattr(connect, name, None), "status", None)
        if status in (401, 403):
            denied.append(name)
            statuses.add(status)
    if denied:
        return {"code": "connector_paths_denied", "paths": denied,
                "status": 403 if 403 in statuses else 401}
    if transport.connect == "invalid" or issue in ("invalid", "invalidJson", "encoding", "tooLarge", "profileError"):
        return {"code": "invalid_response"}
    return {"code": "unreachable"}


def probe_site(patch):
    _, draft = site_setup(patch, preview=True)
    report, cluster, transport = _probe_services(draft, "postgresql", "probe")

    identities = draft.get("identities", {})
    connect = identities.get("connect", {})
    history = identities.get("history", identities.get("kafka", {}))
    if connect.get("cert") and history.get("cert"):
        from cryptography import x509
        def key(identity):
            return x509.load_pem_x509_certificate(identity["cert"].encode()).public_key()
        report["shared_history_identity"] = key(connect) == key(history)
    if transport is not None:
        report["unverified"] = [key for key in ("kafka", "connect", "cluster")
                                if getattr(transport, key) in ("timeout", "unknown")]
        if transport.plugin == "unknown" and not any(report["plugins"].values()):
            report["unverified"].append("plugins")
        causes = {}
        if not report["kafka"]:
            causes["kafka"] = _kafka_cause(transport, draft)
        if transport.connect != "reachable":
            causes["connect"] = _connect_cause(transport)
        if causes:
            report["causes"] = causes
    return report, cluster


def _probe_services(draft, engine, source_id):
    from contextlib import closing
    from backend.metadata.capture.transport_check import check_transport
    from backend.metadata.capture.transport_config import CaptureTransport
    from backend.metadata.capture.engines import CAPTURE_ENGINE_CODES
    from backend.metadata.mirrors.composition import compose_mirrors
    result = None
    with transaction() as session:
        current=health(read(session,"site"))
    report=dict(credential_store="unknown", credential_read="unknown", runtime=current["runtime_online"],storage=False,
                kafka=False,connect=False,cluster=False,plugins={engine:False for engine in CAPTURE_ENGINE_CODES})
    if not current["runtime_online"]:
        report["runtime_reason"] = current["runtime_reason"]
    try:
        target = compose_mirrors(get_settings())
        if target is None:
            report["storage"] = False
            report["storage_reason"] = "not_provisioned"
        else:
            with closing(target):
                report["storage"] = True
    except Exception:
        report["storage"]=False
        report["storage_reason"]="unreachable"
    ids={}
    if draft.get("bootstrap_servers") and draft.get("connect_origin"):
        result=check_transport(engine,CaptureTransport(**transport_for(draft,source_id)),
            identities=draft.get("identities",{}),runtime=True,cluster_ids=ids,plugins=report["plugins"],
            group="refraq-" + source_id)
        report.update(kafka=result.kafka=="reachable",connect=result.connect=="reachable" and
            bool(draft.get("identities",{}).get("connect",{}).get("cert")),
            cluster=result.cluster=="match" and draft.get("cluster_id",ids.get("kafka"))==ids.get("kafka"))
    if report["connect"] and report["cluster"]:
        report.update(credential_delivery.probe(draft, ids["kafka"], credential_delivery.gateway))
    report["ready"] = (all(report[k] for k in ("runtime", "storage", "kafka", "connect", "cluster"))
                       and report["credential_store"] == "pass" and any(report["plugins"].values()))
    report["sync_ready"] = report["ready"] and report["credential_read"] == "pass"
    return report, ids.get("kafka"), result


def check_source_services(source):
    """Project only actionable checks for a maintainer, never site connection details."""
    from backend.metadata.capture.engines import CAPTURE_ENGINE_CODES
    from backend.metadata.capture.transport_check import check_history_brokers
    from backend.metadata.capture.transport_config import CaptureTransport

    items = []

    def check(key, status, reason, action="site"):
        passed = status == "pass"
        items.append(dict(key=key, status=status, reason=None if passed else reason,
                          action=None if passed else action))

    def finish():
        return dict(checked_at=utc_now(), connector_version=CONNECTOR_VERSION, items=items,
                    ready=all(item["status"] == "pass" for item in items))

    if source.engine not in CAPTURE_ENGINE_CODES or source.status != "active":
        check("source", "fail", "inactive" if source.status != "active" else "unsupported", "source")
        return finish()
    with transaction() as session:
        site = read(session, "site")
        revision = site.revision
        if not site.status.get("configured"):
            check("site", "fail", "unconfigured")
            return finish()
        draft = resolve_site(session, unseal(site))
    report, cluster, transport = _probe_services(draft, source.engine, source.id)
    if transport is None:
        check("site", "unknown", "unavailable", "retry")
        return finish()
    for key in ("kafka", "connect", "cluster", "runtime", "storage"):
        observed = getattr(transport, key, None)
        status = "pass" if report[key] else "unknown" if observed in ("timeout", "unknown") else "fail"
        check(key, status, "unavailable" if status == "unknown" else key, "retry" if status == "unknown" else "site")
    check("credential_store", report["credential_store"], report.get("credential_error", "credential_store"))
    check("credential_read", report["credential_read"], "credential_read")
    plugin = transport.plugin
    check("plugin", "pass" if plugin == "installed" else "unknown" if plugin == "unknown" else "fail",
          plugin, "retry" if plugin == "unknown" else "site")
    if source.engine != "postgresql":
        identities = draft["identities"]
        history = identities.get("history", identities.get("kafka", {}))
        if history.get("mechanism"):
            check("history", "fail", "history_tls_identity_required")
        elif not report["cluster"]:
            check("history", "unknown", "dependencies", "retry")
        elif "history" in identities:
            settings = CaptureTransport(**transport_for(draft, source.id))
            status = check_history_brokers(settings, history, cluster)
            check("history", status, "history_ssl", "retry" if status == "unknown" else "site")
        else:
            check("history", "pass", None)
    with transaction() as session:
        if read(session, "site").revision != revision:
            items.clear()
            check("site", "unknown", "changed", "retry")
    return finish()
