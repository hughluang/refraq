"""Composition adapters binding cross-package attention signals into Console home."""

from __future__ import annotations

from typing import Any

import httpx

from backend.admin.dashboard import register_dashboard_signal_provider
from backend.admin.host.prometheus import PrometheusRead
from backend.admin.service_health import (
    bind_access_log_reader,
    collect_service_health_signals,
)
from backend.admin.user_store import UserRecord
from backend.channel.dashboard_signals import collect_channel_signals
from backend.core.config import get_settings
from backend.entity.serving_health import (
    collect_entity_health_signals,
    entity_access_logs_for_request,
)
from backend.metadata.collection_health import collect_source_collection_signals
from backend.metadata.mcp_health import collect_metadata_mcp_signals

__all__ = ["bind_dashboard_ports"]


def _service_health_signals(user: UserRecord, perms: frozenset[str]) -> list[dict[str, Any]]:
    base_url = get_settings().refraq_prometheus_url
    with httpx.Client(
        timeout=1.5,
        limits=httpx.Limits(max_connections=1, max_keepalive_connections=1),
    ) as client:
        return collect_service_health_signals(
            user, perms, prom=PrometheusRead(client, base_url)
        )


def bind_dashboard_ports() -> None:
    register_dashboard_signal_provider(collect_source_collection_signals)
    register_dashboard_signal_provider(collect_entity_health_signals)
    register_dashboard_signal_provider(collect_metadata_mcp_signals)
    register_dashboard_signal_provider(collect_channel_signals)
    register_dashboard_signal_provider(_service_health_signals)
    bind_access_log_reader(entity_access_logs_for_request)
