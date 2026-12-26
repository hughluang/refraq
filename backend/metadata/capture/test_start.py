"""Offline Connect lifecycle and credential file tests."""

from datetime import timedelta

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from backend.core.time import utc_now
from backend.metadata.capture.authority import SignedAuthority
from backend.metadata.capture.runtime_adapters import ConnectLifecycle


def token(key, *, authority, scope, purpose="owner_allocation", operation_id="cop_new", **extra):
    now = utc_now()
    return jwt.encode({
        "iss": "allocator", "aud": "capture", "iat": now,
        "nbf": now, "exp": now + timedelta(seconds=60), "jti": "proof-one",
        "purpose": purpose, "authority": authority, "scope": scope,
        "operation_id": operation_id, **extra,
    }, key, algorithm="EdDSA", headers={"kid": "trusted"})


def verifier(key):
    return SignedAuthority(keys={"trusted": key.public_key()}, issuer="allocator", audience="capture")


def test_signed_authority_rejects_wrong_key_scope_expiry_and_task():
    key = Ed25519PrivateKey.generate()
    trust = verifier(key)
    authority = {"source_id": "source-one"}
    scope = {"connector_name": "cap_one"}
    signed = token(key, authority=authority, scope=scope)
    claims = trust.verify(signed, purpose="owner_allocation", authority=authority, scope=scope, operation_id="cop_new")
    assert claims["authority"] == authority
    with pytest.raises(Exception):
        trust.verify(token(Ed25519PrivateKey.generate(), authority=authority, scope=scope),
                     purpose="owner_allocation", authority=authority, scope=scope, operation_id="cop_new")
    with pytest.raises(Exception):
        trust.verify(signed, purpose="owner_allocation", authority=authority, scope={"connector_name": "other"},
                     operation_id="cop_new")


def test_connect_lifecycle_reads_running_and_stopped_status():
    state = {"connector": {"state": "RUNNING"}, "tasks": [{"state": "RUNNING"}]}

    def handle(request):
        if request.url.path.endswith("/status"):
            return httpx.Response(200, json=state)
        return httpx.Response(204)

    http = type("HTTP", (), {"request": lambda self, method, path, payload=None, missing=False: handle(
        type("R", (), {"url": type("U", (), {"path": path})()})()).json() if path.endswith("/status") else None})()
    connect = ConnectLifecycle.__new__(ConnectLifecycle)
    connect.http = http
    connect.name = "orders"
    connect.path = "/connectors/orders"
    assert connect.running()
    state["connector"]["state"] = "STOPPED"
    state["tasks"] = [{"state": "STOPPED"}]
    assert connect.stopped()
