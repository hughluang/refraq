"""Serialized setup edits and capacity reservations. No network calls within a transaction."""

import json
from collections import Counter
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from typing import Literal
from uuid import uuid4

from backend.admin.audit import persist_audit_event
from backend.core.config import get_settings
from backend.core.db import Base, session_scope
from backend.core.secrets import decrypt_secret, encrypt_secret
from backend.core.time import format_instant, utc_now
from backend.metadata.capture import ca_library
from backend.metadata.capture.control import (
    _advance_intent,
    replacement_blocks_lifecycle,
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


def unseal(row, source=None):
    if row.ciphertext:
        try:
            return json.loads(decrypt_secret(row.ciphertext))
        except Exception:
            reject("MIRROR_CREDENTIAL_UNAVAILABLE", 503)
    return {"transport": source.capture_transport} if source and source.capture_transport else {}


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


def snapshot(
    source_id, *, patch=None, actor=None, check=False, preview: Literal["api", "runtime"] | None = None, status_only=False
):
    with source_control_transaction(source_id) as (session, source):
        row = read(session, source_id, lock=True)
        site = read(session, "site")
        binding = load_binding(session, source_id) or {}
        status = dict(row.status)
        owner = binding.get("runtime_instance_id")
        locked = bool(status.get("locked") or owner or binding.get("pending_allocation"))
        data = {} if status_only else unseal(row, source)
        selected = {} if status_only else ca_library.selections(session, source_id)
        for role, ca in selected.items():
            data["identities"][role]["ca_id"] = ca.id
        if patch is not None:
            if patch.revision != row.revision:
                reject("MIRROR_CONTROL_CONFLICT")
            if source.engine == "postgresql" and (patch.identities.get("history") or "history" in patch.ca_updates):
                reject("MIRROR_HISTORY_UNSUPPORTED", 422)
            ca_library.validate(session, patch)
            previous = data
            # A runtime identity preview must enforce the same endpoint bindings as a save.
            data = merge_setup(data, patch, locked=locked, preview=preview == "api")
            profile = binding.get("allocation", {}).get("scope", {}).get("profile", {})
            if profile and any(
                profile.get(k) != data.get("transport", {}).get(k) for k in ("connector_name", "topic_prefix")
            ):
                reject("SOURCE_CAPTURE_SCOPE_LOCKED")
            if preview == "runtime":
                ca_library.resolve_draft(session, data["identities"])
            if preview:
                return data
            instance = owner or status.get("instance")
            if locked and instance and instance not in (data.get("instances") or []):
                reject("SOURCE_CAPTURE_SCOPE_LOCKED")
            if not locked and instance not in (data.get("instances") or []):
                status.pop("instance", None)
            changed = any(
                previous.get("identities", {}).get(role) != data["identities"].get(role)
                for role in ("history", "source")
            )
            if changed or "provider_revision" not in status:
                status["provider_revision"] = row.revision + 1
            if owner and binding.get("desired") == "configured" and changed:
                if binding.get("pending_allocation") or replacement_blocks_lifecycle(session, binding):
                    reject("MIRROR_CONTROL_CONFLICT")
                _advance_intent(session, binding, source, binding["published_scope"])
            status["allowed"] = data.get("instances") or []
            pins = {role: spec.pop("ca_id") for role, spec in data["identities"].items() if "ca_id" in spec}
            row.ciphertext = encrypt_secret(json.dumps(data))
            if pins != {role: ca.id for role, ca in selected.items()}:
                ca_library.bind(session, source_id, pins)
                selected = ca_library.selections(session, source_id)
            row.revision += 1
            updated = replace(source, capture_transport=data.get("transport") or None, updated_at=utc_now())
            store = get_source_store()
            if session is None:
                store.save_source(updated)
            else:
                store.save_source_on(session, updated)
            audit(
                session,
                actor,
                source_id,
                "save",
                {"revision": row.revision, "fields": sorted(patch.model_fields_set)},
            )
        stamp = [row.revision, site.revision, source.capture_revision]
        if stamp != status.get("stamp"):
            status.pop("request", None)
            status.pop("observed_at", None)
        if stamp != status.get("stamp") or check:
            status.update(stamp=stamp, state="pending" if row.revision else "unconfigured", report=None)
        if check:
            if not row.revision or not data.get("instances"):
                reject("MIRROR_INSTANCE_REQUIRED", 422)
            status["request"] = uuid4().hex
            audit(session, actor, source_id, "runtime_check", {"revision": row.revision})
        if owner:
            status.update(instance=owner, locked=True)
        if check or patch is not None:
            row.status = dict(status)
            save(session, row)
        if status.get("instance") and status["instance"] not in online(site):
            status["state"] = "offline"
        status = {
            key: status[key]
            for key in ("state", "instance", "stamp", "observed_at", "report", "applied", "locked")
            if key in status
        }
        status["online_instances"] = sorted(online(site))
        if status_only:
            return status
        access = decrypt_access_blob(source.access_ciphertext)
        count = sum(1 for table in read_published_scope(session, source_id) if table["included"])
        return dict(
            revision=row.revision,
            **project(data, {role: ca_library.describe(ca) for role, ca in selected.items()}),
            locked=locked,
            status=status,
            access={
                k: access[k]
                for k in ("host", "port", "database", "schema", "service_name", "owner")
                if k in access
            },
            capture_credential_updated_at=source.capture_credential_updated_at,
            enabled_count=count,
            connector_version=CONNECTOR_VERSION,
            online_instances=status["online_instances"],
            capture_revision=source.capture_revision,
            engine=source.engine,
            capture_credential_set=bool(source.capture_credential_ciphertext),
            snapshot_window=source.snapshot_window,
            name=source.name,
        )


def site_setup(patch=None, *, actor=None, preview=False):
    with transaction() as session:
        row = read(session, "site", lock=patch is not None)
        data = unseal(row)
        if patch is not None:
            if patch.revision != row.revision:
                reject("MIRROR_CONTROL_CONFLICT")
            data = merge_setup(data, patch)
            if not preview:
                row.ciphertext = encrypt_secret(json.dumps(data))
                row.revision += 1
                audit(
                    session,
                    actor,
                    "site",
                    "save",
                    {"revision": row.revision, "fields": sorted(patch.model_fields_set)},
                )
                save(session, row)
        return (row.revision, data) if preview else dict(revision=row.revision, **project(data))


def online(site):
    now = utc_now().timestamp()
    return {key: value for key, value in site.status.get("nodes", {}).items() if value["until"] > now}


def reserve(instance, capacity, validity):
    """Elect once under the site lock. Heartbeat expiry never proves producer exclusion."""
    with transaction() as session:
        site = read(session, "site", lock=True)
        nodes = online(site)
        nodes[instance] = {"until": utc_now().timestamp() + validity, "capacity": capacity}
        site.status = {"nodes": nodes}
        save(session, site)
        if session is None:
            rows = [read(None, k) for k in get_source_store().mirror_setup if k != "site"]
        else:
            rows = list(
                session.scalars(
                    select(SetupRow)
                    .where(SetupRow.source_id.is_not(None))
                    .order_by(SetupRow.scope)
                    .with_for_update()
                )
            )
        for row in rows:
            if row.status.get("instance") not in nodes and not row.status.get("locked"):
                row.status = {k: v for k, v in row.status.items() if k != "instance"}
        load = Counter(row.status.get("instance") for row in rows)
        assigned = []
        for row in rows:
            if not row.status.get("instance"):
                allowed = row.status.get("allowed", [])
                choices = [
                    (load[k] - nodes[k]["capacity"], k)
                    for k in set(allowed) & nodes.keys()
                    if load[k] < nodes[k]["capacity"]
                ]
                if choices:
                    selected = min(choices)[1]
                    load[selected] += 1
                    row.status = dict(row.status, instance=selected, state="pending")
                else:
                    row.status = dict(row.status, state="waiting_capacity")
                save(session, row)
            if row.status.get("instance") == instance:
                assigned.append(row.scope)
        return assigned


def observe(sid, instance, stamp, request, state, *, report=None, lock=False, cluster_id=None):
    with source_control_transaction(sid) as (session, source):
        row = read(session, sid, lock=True)
        if (
            row.status.get("instance") != instance
            or row.status.get("request") != request
            or stamp != [row.revision, read(session, "site").revision, source.capture_revision]
        ):
            return False
        if state is None:
            return True
        if lock and (not cluster_id or row.status.get("cluster_id", cluster_id) != cluster_id):
            return False
        if (
            state == "idle"
            and row.status.get("stamp") == stamp
            and row.status.get("state") in ("verified", "stopped", "idle", "blocked")
        ):
            return True
        if stamp != row.status.get("stamp"):
            row.status = dict(row.status, report=None, observed_at=None)
        row.status = dict(row.status, stamp=stamp, state=state, locked=lock or row.status.get("locked", False))
        if lock:
            row.status["cluster_id"] = cluster_id
        if report is not None or not row.status.get("observed_at"):
            row.status["observed_at"] = format_instant(utc_now())
        if report is not None:
            row.status["report"] = report
        if state == "applied":
            row.status["applied"] = stamp
        save(session, row)
        return True
