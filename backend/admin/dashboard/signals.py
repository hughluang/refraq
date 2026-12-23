"""Permission-filtered attention signal aggregation for Console home."""

from __future__ import annotations

import contextvars
import logging
import time
from concurrent.futures import Future, ThreadPoolExecutor, wait
from datetime import timedelta
from typing import Any

from backend.admin.dashboard.ports import get_dashboard_signal_providers
from backend.admin.user_permissions import user_effective_permissions
from backend.admin.federation.pending_store import get_pending_store
from backend.admin.permissions import permissions_include
from backend.admin.role_store import get_role_store
from backend.admin.token_store import get_token_store
from backend.admin.user_store import UserRecord
from backend.core.time import format_instant, utc_now

logger = logging.getLogger(__name__)

_SEVERITY_RANK = {"danger": 0, "warning": 1, "info": 2}
_MAX_SIGNALS = 20
_SIGNAL_DEADLINE_SECONDS = 10.0
_SIGNAL_EXECUTOR = ThreadPoolExecutor(
    max_workers=8,
    thread_name_prefix="dashboard-signal",
)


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
    perms = frozenset(user_effective_permissions(user, get_role_store()))
    collected = _collect_admin_signals(user, perms)
    providers = get_dashboard_signal_providers()
    if providers:
        started = time.monotonic()
        futures: dict[Future[list[dict[str, Any]]], str] = {}
        for provider in providers:
            name = getattr(provider, "__name__", "provider")
            ctx = contextvars.copy_context()
            futures[_SIGNAL_EXECUTOR.submit(ctx.run, provider, user, perms)] = name
        done, not_done = wait(futures.keys(), timeout=_SIGNAL_DEADLINE_SECONDS)
        elapsed_ms = (time.monotonic() - started) * 1000.0
        for fut in done:
            name = futures[fut]
            try:
                collected.extend(fut.result())
            except Exception:  # noqa: BLE001 — one domain fault must not break home signals
                logger.warning(
                    "dashboard signal provider failed provider=%s elapsed_ms=%.1f",
                    name,
                    elapsed_ms,
                    exc_info=True,
                )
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
        for fut in not_done:
            name = futures[fut]
            logger.warning(
                "dashboard signal provider timed out provider=%s deadline_s=%.1f",
                name,
                _SIGNAL_DEADLINE_SECONDS,
            )
            collected.append(
                {
                    "id": f"signal_provider_timeout:{name}",
                    "domain": "admin",
                    "severity": "warning",
                    "code": "SIGNAL_PROVIDER_TIMEOUT",
                    "title": "Attention source timed out",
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
