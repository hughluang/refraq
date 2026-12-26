"""Serialized setup edits and capacity reservations. No network calls within a transaction."""

import json
from contextlib import contextmanager
from copy import deepcopy

from backend.admin.audit import persist_audit_event
from backend.core.config import get_settings
from backend.core.db import Base, session_scope
from backend.core.secrets import decrypt_secret, encrypt_secret
from backend.core.time import utc_now
from backend.metadata.capture import ca_library
from backend.metadata.capture.control import (
    source_control_transaction,
)
from backend.metadata.capture.engines import CONNECTOR_VERSION
from backend.metadata.capture.setup_config import merge_setup, project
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
        return dict(revision=row.revision, **project(data),
            access={k:access[k] for k in ("host","port","database","schema","service_name","owner") if k in access},
            capture_credential_updated_at=source.capture_credential_updated_at,
            enabled_count=sum(t["included"] for t in read_published_scope(session, source_id)),
            connector_version=CONNECTOR_VERSION, capture_revision=source.capture_revision,
            engine=source.engine, capture_credential_set=bool(source.capture_credential_ciphertext),
            snapshot_window=source.snapshot_window, name=source.name)


def enabled():
    with transaction() as session:
        return read(session,"site").status.get("enabled",False)


def heartbeat_runtime(*, valid_seconds=45):
    if type(valid_seconds) is not int or not 0 < valid_seconds <= 86400:
        raise ValueError("explicit_heartbeat_bounds_required")
    with transaction() as session:
        row = read(session, "site", lock=True)
        row.status = dict(row.status, runtime_until=utc_now().timestamp() + valid_seconds)
        save(session, row)


def runtime_sources():
    store = get_source_store()
    records, _ = store.list_sources()
    ids = []
    if get_settings().store_backend == "memory":
        from backend.metadata.capture.store import load_binding
        for source in records:
            if load_binding(None, source.id) is not None:
                ids.append(source.id)
        return ids
    from backend.core.db import session_scope
    from backend.metadata.capture.store import load_binding
    with session_scope() as session:
        for source in records:
            if load_binding(session, source.id) is not None:
                ids.append(source.id)
    return ids


def health(row):
    now = utc_now().timestamp()
    status = row.status
    return dict(agent=dict(paired=bool(status.get("device")),online=status.get("agent_until",0)>now),
                runtime_online=status.get("runtime_until",0)>now)


def resolve_site(session, data):
    for spec in data.get("identities",{}).values():
        if spec.get("ca_id"):
            spec["ca"] = decrypt_secret(ca_library.get(session,spec["ca_id"]).ciphertext)
    return data


def site_setup(patch=None, *, actor=None, preview=False, verified_cluster=None):
    with transaction() as session:
        row = read(session, "site", lock=patch is not None)
        data = unseal(row)
        if patch is not None:
            if patch.revision != row.revision:
                reject("MIRROR_CONTROL_CONFLICT")
            data = merge_setup(data,patch)
            for role, spec in data["identities"].items():
                if spec.get("ca"):
                    key, info, _, _ = ca_library._parse(spec["ca"])
                    if not preview:
                        if (session.get(ca_library.Authority,key) if session is not None else
                                get_source_store().mirror_cas.get(key)) is None:
                            ca_library.create(session,ca_library.ImportCa(name=info[0]["subject"][:128] or role,pem=spec["ca"]))
                        spec.pop("ca")
                        spec["ca_id"] = key
                if role in patch.identities and spec.get("ca_id"):
                    ca=ca_library.get(session,spec["ca_id"],lock=True)
                    if not ca.enabled or ca.expires_at<=utc_now():
                        reject("MIRROR_CA_UNAVAILABLE",422)
            if not preview:
                if data.get("enabled"):
                    if not verified_cluster or data.get("cluster_id",verified_cluster)!=verified_cluster:
                        reject("MIRROR_CONTROL_CONFLICT")
                    if not health(row)["agent"]["online"] or not health(row)["runtime_online"]:
                        reject("MIRROR_INSTANCE_REQUIRED",422)
                    data.update(cluster_id=verified_cluster,bound=True)
                elif row.status.get("enabled"):
                    assert_inactive(session)
                row.ciphertext = encrypt_secret(json.dumps(data))
                row.revision += 1
                row.status=dict(row.status,enabled=bool(data.get("enabled")))
                audit(session, actor,"site","save",{"revision":row.revision,"fields":sorted(patch.model_fields_set)})
                save(session,row)
        if preview:
            return row.revision,resolve_site(session,data)
        selected={role:ca_library.describe(ca_library.get(session,spec["ca_id"]))
                  for role,spec in data.get("identities",{}).items() if spec.get("ca_id")}
        return dict(revision=row.revision,enabled=data.get("enabled",False),**health(row),**project(data,selected))


def assert_inactive(session):
    from backend.metadata.mirrors.models import MirrorRow
    from backend.metadata.mirrors.service import storage
    if session is None:
        active=any(m["enabled"] or m["status"]=="disable_pending" for m in storage().mirrors.values())
    else:
        active=session.scalar(select(MirrorRow.id).where(
            MirrorRow.enabled | (MirrorRow.effective_status=="disable_pending")).limit(1))
    if active:
        reject("MIRROR_CONTROL_CONFLICT")


def transport_for(site, source_id):
    from hashlib import sha256
    prefix="refraq_" + sha256(source_id.encode()).hexdigest()[:24]
    return dict(bootstrap_servers=site["bootstrap_servers"],connect_origin=site["connect_origin"],
                connector_name=prefix,topic_prefix=prefix)


def probe_site(patch):
    from contextlib import closing
    from backend.metadata.capture.transport_check import check_transport
    from backend.metadata.capture.transport_config import CaptureTransport
    from backend.metadata.capture.engines import CAPTURE_ENGINE_CODES
    from backend.metadata.mirrors.composition import compose_mirrors
    _, draft=site_setup(patch,preview=True)
    with transaction() as session:
        current=health(read(session,"site"))
    report=dict(agent=current["agent"]["online"],runtime=current["runtime_online"],storage=False,
                kafka=False,connect=False,cluster=False,plugins={engine:False for engine in CAPTURE_ENGINE_CODES})
    try:
        target = compose_mirrors(get_settings())
        if target is None:
            report["storage"] = False
        else:
            with closing(target):
                report["storage"] = True
    except Exception as exc:
        report["storage"]=False
        report["storage_error"]=type(exc).__name__
    ids={}
    if draft.get("bootstrap_servers") and draft.get("connect_origin"):
        result=check_transport("postgresql",CaptureTransport(**transport_for(draft,"probe")),
            identities=draft.get("identities",{}),runtime=True,cluster_ids=ids,plugins=report["plugins"])
        report.update(kafka=result.kafka=="reachable",connect=result.connect=="reachable" and
            bool(draft.get("identities",{}).get("connect",{}).get("cert")),
            cluster=result.cluster=="match" and draft.get("cluster_id",ids.get("kafka"))==ids.get("kafka"))
    report["ready"]=all(report.values()) and any(report["plugins"].values())
    return report, ids.get("kafka")
