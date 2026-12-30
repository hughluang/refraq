"""Publish immutable bundles to the gateway at the bound Connect origin."""

import base64
from contextlib import contextmanager
import json
import os
import re
import shutil
from time import monotonic
from uuid import uuid4

import httpx

from backend.metadata.capture.credential_protocol import (
    Authority,
    BUNDLE,
    HEALTH,
    Installation,
    PREFIX,
    bundle_files,
    check_name,
    digest,
)
from backend.metadata.capture.material import tls_context
from backend.metadata.capture.runtime_store import RuntimeBlocked


def gateway(site):
    identity = site["identities"]["connect"]
    if not identity.get("cert") or not site["connect_origin"].startswith("https://"):
        raise RuntimeBlocked("credential_store")
    return httpx.Client(
        base_url=site["connect_origin"],
        verify=tls_context(identity),
        timeout=5,
        follow_redirects=False,
        trust_env=False,
    )


@contextmanager
def channel(site, factory):
    try:
        with factory(site) as client:
            yield client
    except RuntimeBlocked:
        raise
    except httpx.TimeoutException:
        raise RuntimeBlocked("private_http_uncertain") from None
    except httpx.HTTPError:
        raise RuntimeBlocked("credential_receiver_unavailable") from None
    except (ValueError, KeyError, TypeError, OSError):
        raise RuntimeBlocked("credential_store") from None


def request(client, method, path, payload=None):
    with client.stream(method, PREFIX + path, json=payload) as reply:
        if reply.status_code == 409:
            raise RuntimeBlocked("credential_revision_conflict")
        if reply.status_code in {401, 403, 404, 502, 504}:
            raise RuntimeBlocked("credential_receiver_unavailable")
        if reply.status_code != 200:
            raise RuntimeBlocked("credential_store")
        data = bytearray()
        for chunk in reply.iter_bytes():
            data.extend(chunk)
            if len(data) > 1048576:
                raise RuntimeBlocked("credential_store")
        result = json.loads(data)
        if not isinstance(result, dict):
            raise RuntimeBlocked("private_http_uncertain")
        return result


def check_health(client, cluster):
    result = request(client, "GET", "/health")
    if (
        not cluster
        or result.get("cluster_id") != cluster
        or any(
            result.get(k) not in HEALTH for k in ("credential_store", "credential_read")
        )
    ):
        raise RuntimeBlocked("credential_store")
    return {k: result[k] for k in ("credential_store", "credential_read")}


def probe(site, cluster, factory):
    try:
        with channel(site, factory) as client:
            return check_health(client, cluster)
    except RuntimeBlocked as exc:
        code = exc.args[0]
        if code == "private_http_uncertain":
            return dict(credential_store="unknown", credential_read="unknown")
        return dict(
            credential_store="fail",
            credential_read="unknown",
            credential_error="credential_receiver_unavailable"
            if code == "credential_receiver_unavailable"
            else "credential_store",
        )


def receipt(result, authority, state, **fields):
    token = result.get("receipt")
    if (
        result.get("authority") != authority
        or result.get("state") != state
        or any(k not in result or result[k] != v for k, v in fields.items())
        or not isinstance(token, str)
        or not re.fullmatch("[a-f0-9]{32}", token)
    ):
        raise RuntimeBlocked("private_http_uncertain")
    return token


class CredentialDelivery:
    def __init__(self, factory=gateway):
        self.factory = factory
        self.checked = {}

    def can_continue(self, command, revision, site_revision, error):
        if error.args[0] not in {
            "credential_store",
            "private_http_uncertain",
            "credential_receiver_unavailable",
        }:
            return False
        auth = Authority.from_command(command)
        previous = self.checked.get(auth.connector)
        return (
            previous is not None
            and previous[0] == (auth.operation_id, revision, site_revision)
            and monotonic() - previous[1] < 45
        )

    def publish(self, site, command, bundle, engine, site_revision, *, applied):
        auth = Authority.from_command(command)
        check_name(auth.connector, bundle.name)
        key = (auth.operation_id, bundle.name, site_revision)
        prior = self.checked.get(auth.connector)
        if applied and prior and prior[0] == key and monotonic() - prior[1] < 30:
            return prior[2]
        path = "/" + auth.connector + "/" + bundle.name
        with channel(site, self.factory) as client:
            health = check_health(client, site["cluster_id"])
            if health["credential_store"] != "pass":
                raise RuntimeBlocked("credential_store")
            if health["credential_read"] != "pass" and not applied:
                raise RuntimeBlocked("connect_credential_unreadable")
            result = request(client, "GET", path)
            if result.get("state") not in ("installed", "absent"):
                raise RuntimeBlocked("credential_store")
            if (
                result.get("state") == "absent"
                or result.get("authority") != auth.model_dump()
            ):
                files = {
                    k: base64.b64encode(v).decode()
                    for k, v in bundle_files(bundle).items()
                }
                payload = Installation(
                    cluster_id=site["cluster_id"],
                    authority=auth,
                    engine=engine,
                    files=files,
                )
                payload.decode()
                result = request(client, "PUT", path, payload.model_dump())
            token = receipt(
                result, auth.model_dump(), "installed", revision=bundle.name
            )
            if health["credential_read"] != "pass":
                raise RuntimeBlocked("connect_credential_unreadable")
            self.checked[auth.connector] = (key, monotonic(), token)
            return token

    def retire(self, site, command, work, *, keep=None):
        auth = Authority.from_command(command)
        path = "/" + auth.connector
        with channel(site, self.factory) as client:
            inventory = request(client, "GET", path)
            if inventory.get("cluster_id") != site["cluster_id"]:
                raise RuntimeBlocked("credential_store")
            revisions = inventory["revisions"]
            if not isinstance(revisions, list):
                raise RuntimeBlocked("credential_store")
            for version in revisions:
                check_name(auth.connector, version)
            result = request(
                client,
                "POST",
                path + "/retire",
                dict(
                    cluster_id=site["cluster_id"],
                    authority=auth.model_dump(),
                    keep=keep,
                    revisions=[v for v in revisions if v != keep],
                ),
            )
            token = receipt(result, auth.model_dump(), "retired", keep=keep)
        for path in work.iterdir():
            if (
                BUNDLE.fullmatch(path.name)
                and path.name.startswith(auth.connector + "_")
                and path.name != keep
            ):
                shutil.rmtree(path)
        fd = os.open(work, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        if keep is None:
            self.checked.pop(auth.connector, None)
        return token


@contextmanager
def material_bundle(journal, work, connector, logical):
    """Persist a distinct identity for randomized PKCS12 bytes, including after local loss."""
    row = journal.db.execute(
        "SELECT name, digest FROM materials WHERE logical=?", (logical,)
    ).fetchone()
    if row:
        name, expected = row
        check_name(connector, name)
        path = work / name
        if (
            path.is_dir()
            and not path.is_symlink()
            and digest(bundle_files(path)) == expected
        ):
            yield path
            return
    path = work / (connector + "_" + uuid4().hex)
    path.mkdir(mode=0o700)
    try:
        yield path
        signature = digest(bundle_files(path))
        for directory in (path, work):
            fd = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        with journal.db:
            journal.db.execute(
                "INSERT OR REPLACE INTO materials VALUES (?, ?, ?)",
                (logical, path.name, signature),
            )
    except Exception:
        shutil.rmtree(path)
        raise
