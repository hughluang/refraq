"""Permission-filtered attention signal aggregation for Console home."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from backend.admin.dashboard.ports import get_dashboard_signal_providers
from backend.admin.deps import resolve_user_permissions
from backend.admin.federation.pending_store import get_pending_store
from backend.admin.permissions import permissions_include
from backend.admin.role_store import get_role_store
from backend.admin.token_store import get_token_store
from backend.admin.user_store import UserRecord
from backend.core.time import format_instant, utc_now

_SEVERITY_RANK = {"danger": 0, "warning": 1, "info": 2}
_MAX_SIGNALS = 20


def _collect_admin_signals(
    user: UserRecord, perms: frozenset[str]
) -> list[dict[str, Any]]:
    signals: list[dict[str, Any]] = []
    now = utc_now()

    if permissions_include(perms, "users:write"):
        _, pending_total = get_pending_store().list_pending(limit=1, offset=0)
        if pending_total > 0:
            signals.append(
                {
                    "id": "admin_pending_identities",
                    "domain": "admin",
                    "severity": "warning",
                    "code": "PENDING_FEDERATED_IDENTITIES",
                    "title": f"{pending_total} federated login(s) awaiting claim",
                    "meta": "users:write",
                    "href": "/console/users",
                    "occurred_at": None,
                }
            )

    if permissions_include(perms, "tokens:read"):
        soon = now + timedelta(days=7)
        pats, _ = get_token_store().list_for_user(user.id)
        for pat in pats:
            if (
                pat.deleted_at is None
                and pat.revoked_at is None
                and pat.expires_at is not None
                and now < pat.expires_at <= soon
            ):
                signals.append(
                    {
                        "id": f"pat_expiring:{pat.id}",
                        "domain": "account",
                        "severity": "warning",
                        "code": "PAT_EXPIRING_SOON",
                        "title": f"Personal access token '{pat.name}' expiring soon",
                        "meta": format_instant(pat.expires_at),
                        "href": "/console/account",
                        "occurred_at": format_instant(pat.expires_at),
                    }
                )

    return signals


def collect_attention_signals(user: UserRecord) -> tuple[list[dict[str, Any]], int]:
    perms = frozenset(resolve_user_permissions(user, get_role_store()))
    collected = _collect_admin_signals(user, perms)
    for provider in get_dashboard_signal_providers():
        try:
            collected.extend(provider(user, perms))
        except Exception:  # noqa: BLE001 — one domain fault must not break home signals
            name = getattr(provider, "__name__", "provider")
            collected.append(
                {
                    "id": f"signal_provider_failed:{name}",
                    "domain": "admin",
                    "severity": "warning",
                    "code": "SIGNAL_PROVIDER_FAILED",
                    "title": "Attention source failed",
                    "meta": name,
                    "href": "/console",
                    "occurred_at": None,
                }
            )

    collected.sort(
        key=lambda item: (
            _SEVERITY_RANK.get(str(item.get("severity")), 9),
            str(item.get("occurred_at") or ""),
            str(item.get("id") or ""),
        )
    )
    total = len(collected)
    return collected[:_MAX_SIGNALS], total
