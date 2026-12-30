"""Classify capture faults into operator-safe codes. Raw replies stay private."""

import json
import re

from backend.metadata.capture.runtime_store import RuntimeBlocked, TablePrerequisiteFailed
from backend.metadata.mirrors.errors import MirrorError

RETRY_SECONDS = 60

EXISTING = frozenset({
    "credential_store",
    "connector_failed",
    "capture_profile_unavailable",
    "history_tls_identity_required",
    "credential_revision_conflict",
})

CLASSIFIED = frozenset({
    "source_tls_hostname",
    "source_tls_untrusted",
    "source_login_rejected",
    "source_unreachable",
    "credential_receiver_unavailable",
    "connect_credential_unreadable",
    "connect_paths_denied",
    "connect_unreachable",
    "connector_rejected",
    "capture_signal_missing",
    "table_prerequisite",
    "delivery_blocked",
    "mirror_storage_unavailable",
})

OBSERVED = EXISTING | CLASSIFIED

_HOSTNAME = re.compile(
    r"failed to validate the server name|does not match.*certificate|"
    r"hostname mismatch|certificate.*doesn't match|no subject alternative|"
    r"name in certificate",
    re.I,
)
_UNTRUSTED = re.compile(
    r"pkix path building failed|unable to find valid certification path|"
    r"certificate verify failed|certificate_unknown|self[- ]signed|"
    r"unable to get local issuer|certificate_verify_failed",
    re.I,
)
_LOGIN = re.compile(
    r"login failed|password authentication failed|access denied for user|"
    r"ora-01017|authentication failed|invalid username/password",
    re.I,
)
_UNREACHABLE = re.compile(
    r"connection refused|connect timed out|connection timed out|unknown host|"
    r"network is unreachable|no route to host|could not translate host|"
    r"temporary failure in name resolution|adaptive server connection failed",
    re.I,
)
_CREDENTIAL = re.compile(
    r"could not read properties from file|nosuchfileexception|"
    r"fileconfigprovider|/etc/connect/secrets/",
    re.I,
)


class ConnectFault(RuntimeBlocked):
    """A classified Connect reply. The HTTP status may be shown; the body may not."""

    def __init__(self, code, status=None):
        super().__init__(code)
        self.status = status


def _chain(exc):
    seen = set()
    current = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        yield current
        current = current.__cause__ or current.__context__


def _text(value):
    if value is None:
        return ""
    if isinstance(value, (bytes, bytearray)):
        raw = value.decode("utf-8", "replace")
    else:
        raw = str(value)
    try:
        parsed = json.loads(raw)
    except ValueError:
        return raw
    if not isinstance(parsed, dict):
        return raw
    parts = [str(parsed.get("message") or "")]
    for item in parsed.get("configs") or []:
        value = item.get("value") if isinstance(item, dict) else None
        if isinstance(value, dict):
            parts.extend(str(err) for err in value.get("errors") or [])
    return "\n".join(part for part in parts if part) or raw


def _match(text):
    if _CREDENTIAL.search(text):
        return "connect_credential_unreadable"
    if _HOSTNAME.search(text):
        return "source_tls_hostname"
    if _UNTRUSTED.search(text):
        return "source_tls_untrusted"
    if _LOGIN.search(text):
        return "source_login_rejected"
    if _UNREACHABLE.search(text):
        return "source_unreachable"
    return None


def classify_connect_reply(status, body):
    """Return a ConnectFault for a non-success Connect reply. Never include the body."""
    if status in {401, 403}:
        return ConnectFault("connect_paths_denied", status)
    code = _match(_text(body))
    return ConnectFault(code or "connector_rejected", status)


def classify_driver(exc):
    """Map a source-driver exception to a classified code, else profile unavailable."""
    text = " ".join(_text(part) for item in _chain(exc) for part in getattr(item, "args", ()) or (item,))
    return _match(text) or "capture_profile_unavailable"


def observe_fault(exc):
    """Return (code, http_status) for a runtime exception, or (None, None) to skip."""
    if isinstance(exc, TablePrerequisiteFailed):
        return "table_prerequisite", None
    if isinstance(exc, MirrorError):
        return "delivery_blocked", None
    if isinstance(exc, ConnectFault):
        return exc.args[0], exc.status
    if isinstance(exc, RuntimeBlocked) and exc.args:
        code = exc.args[0]
        if code == "stale_authority":
            return None, None
        if code in OBSERVED:
            return code, getattr(exc, "status", None)
        if code == "capture_delivery_blocked":
            return "delivery_blocked", None
        if code == "recovery_target_unavailable":
            return "mirror_storage_unavailable", None
        return "unconfirmed", None
    return "unconfirmed", None


def current_capture_fault(source, row, site, binding, now):
    """True when a current classified capture fault should put Mirrors in attention."""
    if not binding or source is None or row is None or site is None:
        return False
    stamp = [getattr(source, "capture_revision", 0), row.revision, site.revision, binding.get("control_revision")]
    if (site.status.get("runtime_until") or 0) <= now.timestamp():
        return False
    for field in ("apply", "delivery"):
        observation = (row.status or {}).get(field) or {}
        if (observation.get("stamp") == stamp and observation.get("until", 0) > now.timestamp()
                and observation.get("state") == "failed"):
            return True
    return False
