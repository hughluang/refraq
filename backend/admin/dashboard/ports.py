"""Composition ports for cross-package dashboard attention signals."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from backend.admin.user_store import UserRecord

DashboardSignalProvider = Callable[[UserRecord, frozenset[str]], list[dict[str, Any]]]

_PROVIDERS: list[DashboardSignalProvider] = []


def register_dashboard_signal_provider(provider: DashboardSignalProvider) -> None:
    if provider not in _PROVIDERS:
        _PROVIDERS.append(provider)


def get_dashboard_signal_providers() -> tuple[DashboardSignalProvider, ...]:
    return tuple(_PROVIDERS)
