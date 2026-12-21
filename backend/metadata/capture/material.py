"""Install only the material the selected driver requires, under a private root."""

import os
import ssl
import tempfile
from pathlib import Path

from backend.core.config import MirrorTargetSettings
from backend.metadata.capture.runtime_store import RuntimeBlocked, protected_read
from cryptography.hazmat.primitives import serialization
from sqlalchemy import URL


def install(directory, name, content):
    path = Path(directory) / name
    data = content.encode() if isinstance(content, str) else content
    if path.exists():
        if protected_read(path) != data:
            raise RuntimeBlocked("credential_revision_conflict")
    else:
        fd, pending = tempfile.mkstemp(dir=directory)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(pending, path)
        finally:
            if os.path.exists(pending):
                os.unlink(pending)
    return str(path)


def client_files(directory, role, identity):
    files = {}
    for field in ("ca", "cert", "key"):
        if not identity.get(field):
            continue
        value = identity[field]
        if field == "key" and identity.get("key_password"):
            private = serialization.load_pem_private_key(value.encode(), identity["key_password"].encode())
            value = private.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
            )
        files[field + "_file"] = install(directory, role + "." + field, value)
    return files


def tls_context(identity):
    ctx = ssl.create_default_context(cadata=identity.get("ca"))
    if identity.get("cert"):
        with tempfile.TemporaryDirectory() as directory:
            files = client_files(directory, "client", identity)
            ctx.load_cert_chain(files["cert_file"], files["key_file"])
    return ctx


def kafka_settings(directory, servers, identity):
    config = {"bootstrap.servers": servers, "security.protocol": "SSL"}
    files = client_files(directory, "broker", identity)
    for key, target in (("ca_file", "ca"), ("cert_file", "certificate"), ("key_file", "key")):
        if key in files:
            config[f"ssl.{target}.location"] = files[key]
    if identity.get("mechanism"):
        config.update(
            {
                "security.protocol": "SASL_SSL",
                "sasl.mechanism": identity["mechanism"],
                "sasl.username": identity["username"],
                "sasl.password": identity["password"],
            }
        )
    return config


def target_policy(directory, target):
    ca = install(directory, "target.ca", target["ca"])

    def url(role):
        return URL.create(
            "postgresql+psycopg",
            username="refraq_mirror_" + role,
            password=target[role + "_password"],
            host=target["host"],
            port=target["port"],
            database=target["database"],
            query={"sslmode": "verify-full", "sslrootcert": ca},
        ).render_as_string(hide_password=False)

    return MirrorTargetSettings(
        gateway_url=url("gateway"),
        applier_url=url("applier"),
        timeout_ms=target["timeout_ms"],
        connect_timeout_seconds=target["connect_timeout_seconds"],
    )
