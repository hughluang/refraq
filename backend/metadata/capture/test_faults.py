"""Classification fixtures from live Connect replies. Bodies stay in the test only."""

import json

import httpx
import pytest

from backend.metadata.capture.faults import (
    classify_connect_reply, classify_driver, observe_fault,
)
from backend.metadata.capture.runtime_adapters import PrivateHTTP
from backend.metadata.capture.runtime_store import RuntimeBlocked, TablePrerequisiteFailed
from backend.metadata.mirrors.errors import MirrorError

# Live Connect 500 bodies were 188 bytes. Paths stay in the fixture, never in the code.
CONNECT_500_HISTORY = (
    b'{"error_code":500,"message":"Could not read properties from file '
    b'/etc/connect/secrets/refraq/published/refraq_6c7fe3291a862db83779ef05_'
    b'ceea7f6af5ec89191999fbafd38089fc/history.properties"}'
)
CONNECT_400_HOSTNAME = json.dumps({
    "error_code": 400,
    "message": (
        "Connector configuration is invalid and contains the following 1 error(s):\n"
        '"encrypt" property is set to "true" and "trustServerCertificate" property is set to '
        '"false" but the driver could not establish a secure connection to SQL Server by using '
        "Secure Sockets Layer (SSL) encryption: Error: (certificate_unknown) Failed to validate "
        'the server name "192.168.110.168"in a certificate during Secure Sockets Layer (SSL) '
        'initialization. Name in certificate "".'
    ),
}, separators=(",", ":")).encode()
CONNECT_400_UNTRUSTED = json.dumps({
    "error_code": 400,
    "message": (
        "Connector configuration is invalid and contains the following 1 error(s):\n"
        '"encrypt" property is set to "true" and "trustServerCertificate" property is set to '
        '"false" but the driver could not establish a secure connection to SQL Server by using '
        "Secure Sockets Layer (SSL) encryption: Error: (certificate_unknown) PKIX path building "
        "failed: sun.security.provider.certpath.SunCertPathBuilderException: unable to find valid "
        "certification path to requested target."
    ),
}, separators=(",", ":")).encode()


def _http(handler):
    http = PrivateHTTP.__new__(PrivateHTTP)
    http.limit = 4096
    http.client = httpx.Client(base_url="https://connect.invalid", transport=httpx.MockTransport(handler))
    return http


def test_live_connect_replies_classify_without_leaking_the_body():
    assert len(CONNECT_500_HISTORY) == 188
    cases = [
        (500, CONNECT_500_HISTORY, "connect_credential_unreadable"),
        (400, CONNECT_400_HOSTNAME, "source_tls_hostname"),
        (400, CONNECT_400_UNTRUSTED, "source_tls_untrusted"),
        (403, b'{"error_code":403,"message":"denied"}', "connect_paths_denied"),
        (400, b'{"error_code":400,"message":"Login failed for user \'capture\'."}', "source_login_rejected"),
        (400, b'{"error_code":400,"message":"Connection refused"}', "source_unreachable"),
        (409, b'{"error_code":409,"message":"rebalance in progress"}', "connector_rejected"),
    ]
    for status, body, code in cases:
        fault = classify_connect_reply(status, body)
        assert fault.args == (code,)
        assert fault.status == status
        leaked = str(fault) + repr(fault)
        assert "history.properties" not in leaked
        assert "192.168.110.168" not in leaked
        assert "capture" not in leaked
        assert "/etc/connect/secrets" not in leaked


def test_private_http_raises_classified_faults_and_keeps_timeouts_unconfirmed():
    replies = {
        "/config": httpx.Response(400, content=CONNECT_400_HOSTNAME),
        "/missing-file": httpx.Response(500, content=CONNECT_500_HISTORY),
        "/denied": httpx.Response(403, content=b'{"error_code":403}'),
        "/other": httpx.Response(409, content=b'{"error_code":409,"message":"busy"}'),
    }

    def handler(request):
        if request.url.path == "/timeout":
            raise httpx.ReadTimeout("slow")
        if request.url.path == "/down":
            raise httpx.ConnectError("refused")
        return replies[request.url.path]

    http = _http(handler)
    try:
        with pytest.raises(RuntimeBlocked, match="source_tls_hostname") as hostname:
            http.request("PUT", "/config", {"name": "x"})
        assert hostname.value.status == 400
        with pytest.raises(RuntimeBlocked, match="connect_credential_unreadable"):
            http.request("PUT", "/missing-file", {})
        with pytest.raises(RuntimeBlocked, match="connect_paths_denied"):
            http.request("GET", "/denied")
        with pytest.raises(RuntimeBlocked, match="connector_rejected") as rejected:
            http.request("PUT", "/other", {})
        assert rejected.value.status == 409
        with pytest.raises(RuntimeBlocked, match="private_http_uncertain"):
            http.request("GET", "/timeout")
        with pytest.raises(RuntimeBlocked, match="connect_unreachable"):
            http.request("GET", "/down")
    finally:
        http.close()


def test_driver_errors_classify_certificate_login_and_reachability():
    assert classify_driver(Exception(
        'Failed to validate the server name "db.example" in a certificate'
    )) == "source_tls_hostname"
    assert classify_driver(Exception("certificate verify failed")) == "source_tls_untrusted"
    assert classify_driver(Exception("password authentication failed for user")) == "source_login_rejected"
    assert classify_driver(Exception("connection refused")) == "source_unreachable"
    assert classify_driver(Exception("unexpected catalog failure")) == "capture_profile_unavailable"


def test_observe_fault_maps_delivery_and_keeps_unknown_without_a_reply():
    assert observe_fault(TablePrerequisiteFailed("dbo.t", "schema", "mssql_readiness_unconfirmed")) == (
        "table_prerequisite", None)
    assert observe_fault(RuntimeBlocked("capture_delivery_blocked")) == ("delivery_blocked", None)
    assert observe_fault(RuntimeBlocked("recovery_target_unavailable")) == ("mirror_storage_unavailable", None)
    assert observe_fault(RuntimeBlocked("capture_signal_missing")) == ("capture_signal_missing", None)
    assert observe_fault(RuntimeBlocked("private_http_uncertain")) == ("unconfirmed", None)
    assert observe_fault(RuntimeBlocked("stale_authority")) == (None, None)
    assert observe_fault(RuntimeError("boom")) == ("unconfirmed", None)
    assert observe_fault(MirrorError("MIRROR_CONTROL_CONFLICT", 409)) == ("delivery_blocked", None)
