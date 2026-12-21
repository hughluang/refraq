"""Immutable site trust bundles. Resolve stored PEM only for service connections."""

import re
from hashlib import sha256
from typing import Annotated

from backend.core.secrets import SecretsDecryptError, decrypt_secret, encrypt_secret
from backend.core.time import format_instant, utc_now
from backend.metadata.capture.setup_config import Pem, Strict
from backend.metadata.mirrors.errors import reject
from backend.metadata.models import MirrorCaBindingRow as Binding
from backend.metadata.models import MirrorCaRow as Authority
from backend.metadata.models import SourceRow
from backend.metadata.sources.store import get_source_store
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from pydantic import Field, StringConstraints
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import undefer

Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
_BLOCK = re.compile(r"-----BEGIN CERTIFICATE-----[a-zA-Z0-9+/=\s]+-----END CERTIFICATE-----")


class ImportCa(Strict):
    name: Label
    pem: Pem


class EditCa(Strict):
    revision: int = Field(ge=1)
    name: Label
    enabled: bool


def describe(row):
    return dict(
        id=row.id,
        name=row.name,
        enabled=row.enabled,
        revision=row.revision,
        expires_at=format_instant(row.expires_at),
        expired=row.expires_at <= utc_now(),
        certificates=row.certificates,
    )


def _parse(pem):
    try:
        if len(pem.encode()) > 65536 or _BLOCK.sub("", pem).strip():
            raise ValueError()
        certs = x509.load_pem_x509_certificates(pem.encode())
        now = utc_now()
        info = []
        for cert in certs:
            if (
                not cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
                or not cert.not_valid_before_utc <= now < cert.not_valid_after_utc
            ):
                raise ValueError()
            if (
                x509.KeyUsage.oid in [ext.oid for ext in cert.extensions]
                and not cert.extensions.get_extension_for_class(x509.KeyUsage).value.key_cert_sign
            ):
                raise ValueError()
            info.append(
                dict(
                    subject=cert.subject.rfc4514_string(),
                    issuer=cert.issuer.rfc4514_string(),
                    fingerprint=cert.fingerprint(hashes.SHA256()).hex(),
                    expires_at=format_instant(cert.not_valid_after_utc),
                )
            )
        fingerprints = sorted({item["fingerprint"] for item in info})
        if not certs or len(fingerprints) != len(certs):
            raise ValueError()
        return (
            sha256("".join(fingerprints).encode()).hexdigest(),
            info,
            min(c.not_valid_after_utc for c in certs),
            "".join(c.public_bytes(serialization.Encoding.PEM).decode() for c in certs),
        )
    except (ValueError, x509.ExtensionNotFound, x509.DuplicateExtension, x509.UnsupportedGeneralNameType):
        reject("MIRROR_CA_INVALID", 422)


def create(session, payload):
    key, info, expiry, pem = _parse(payload.pem.get_secret_value())
    row = Authority(
        id=key,
        name=payload.name,
        enabled=True,
        revision=1,
        certificates=info,
        expires_at=expiry,
        ciphertext=encrypt_secret(pem),
    )
    if session is None:
        rows = get_source_store().mirror_cas
        if key in rows:
            reject("MIRROR_CA_DUPLICATE")
        rows[key] = row
    else:
        session.add(row)
        try:
            session.flush()
        except IntegrityError:
            reject("MIRROR_CA_DUPLICATE")
    return describe(row)


def get(session, key, *, lock=False):
    row = (
        get_source_store().mirror_cas.get(key)
        if session is None
        else session.get(Authority, key, with_for_update=lock, populate_existing=lock)
    )
    if row is None:
        reject("MIRROR_CA_NOT_FOUND", 404)
    return row


def edit(session, key, payload):
    row = get(session, key, lock=True)
    if payload.revision != row.revision:
        reject("MIRROR_CONTROL_CONFLICT")
    if payload.enabled and not row.enabled and row.expires_at <= utc_now():
        reject("MIRROR_CA_UNAVAILABLE", 422)
    row.name, row.enabled = payload.name, payload.enabled
    row.revision += 1
    return describe(row)


def _page(session, query, limit, offset, render):
    if session is None:
        total = len(query)
        items = query[offset : offset + limit]
    else:
        total = session.scalar(select(func.count()).select_from(query.order_by(None).subquery()))
        items = session.execute(query.limit(limit).offset(offset))
    return dict(items=[render(*item) for item in items], total=total, limit=limit, offset=offset)


def catalog(session, q, limit, offset, *, selectable=False):
    now = utc_now()
    if session is None:
        rows = sorted(get_source_store().mirror_cas.values(), key=lambda r: (r.name, r.id))
        query = [
            (r,)
            for r in rows
            if q.lower() in r.name.lower() and (not selectable or (r.enabled and r.expires_at > now))
        ]
    else:
        query = select(Authority).order_by(Authority.name, Authority.id)
        if q:
            query = query.where(Authority.name.icontains(q, autoescape=True))
        if selectable:
            query = query.where(Authority.enabled, Authority.expires_at > now)
    return _page(session, query, limit, offset, describe)


def usage(session, key, scope, limit, offset):
    get(session, key)
    if session is None:
        store = get_source_store()
        query = sorted(
            (sid, store.get_source(sid).name, role)
            for sid, roles in store.mirror_ca_bindings.items()
            if scope.all_sources or sid in scope.source_ids
            for role, ref in roles.items()
            if ref == key
        )
    else:
        query = (
            select(Binding.source_id, SourceRow.name, Binding.role)
            .join(SourceRow, SourceRow.id == Binding.source_id)
            .where(Binding.ca_id == key)
            .order_by(Binding.source_id, Binding.role)
        )
        if not scope.all_sources:
            query = query.where(Binding.source_id.in_(scope.source_ids))
    return _page(
        session, query, limit, offset, lambda sid, name, role: dict(source_id=sid, name=name, role=role)
    )


def selections(session, sid, *, material=False):
    if session is None:
        store = get_source_store()
        rows = [(role, store.mirror_cas[key]) for role, key in store.mirror_ca_bindings.get(sid, {}).items()]
    else:
        stmt = select(Binding.role, Authority).join(Authority).where(Binding.source_id == sid)
        if material:
            stmt = stmt.options(undefer(Authority.ciphertext))
        rows = session.execute(stmt)
    return {role: ca for role, ca in rows}


def resolve(session, sid, data):
    """Existing pins remain effective when an anchor is retired from selection."""
    for role, ca in selections(session, sid, material=True).items():
        try:
            data["identities"][role]["ca"] = decrypt_secret(ca.ciphertext)
        except (KeyError, SecretsDecryptError):
            reject("MIRROR_CREDENTIAL_UNAVAILABLE", 503)
    return data


def resolve_draft(session, identities):
    """Use the merged CA selection without changing saved bindings."""
    for role in ("kafka", "connect"):
        identity = identities.get(role)
        if identity and identity.get("ca_id"):
            try:
                identity["ca"] = decrypt_secret(get(session, identity["ca_id"]).ciphertext)
            except SecretsDecryptError:
                reject("MIRROR_CREDENTIAL_UNAVAILABLE", 503)


def validate(session, patch):
    ids = set(patch.ca_updates.values()) | {v.ca_id for v in patch.identities.values() if v and v.ca_id}
    for key in sorted(ids):
        row = get(session, key, lock=True)
        if not row.enabled or row.expires_at <= utc_now():
            reject("MIRROR_CA_UNAVAILABLE", 422)


def bind(session, sid, pins):
    if session is None:
        get_source_store().mirror_ca_bindings[sid] = pins
    else:
        session.execute(delete(Binding).where(Binding.source_id == sid))
        session.add_all([Binding(source_id=sid, role=role, ca_id=key) for role, key in pins.items()])
        session.flush()
