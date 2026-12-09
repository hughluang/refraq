"""Composition adapters binding cross-package attention signals into Console home."""

from __future__ import annotations

from typing import Any

import httpx

from backend.admin.dashboard import register_dashboard_signal_provider
from backend.admin.host.prometheus import PrometheusRead
from backend.admin.service_health import (
    AdminProcessLiveness,
    bind_access_log_reader,
    collect_service_health_signals,
)
from backend.entity.liveness import EntityMcpLiveness, bind_process_liveness_port
from backend.admin.user_store import UserRecord
from backend.channel.monitoring import collect_channel_monitoring_signals
from backend.core.config import get_settings
from backend.entity.monitoring import (
    collect_entity_health_signals,
    entity_access_logs_for_request,
)
from backend.metadata.collection_health import collect_source_collection_signals
from backend.metadata.service_health import collect_metadata_service_signals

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


def _metadata_service_signals(user: UserRecord, perms: frozenset[str]) -> list[dict[str, Any]]:
    base_url = get_settings().refraq_prometheus_url
    if not base_url:
        return collect_metadata_service_signals(user, perms, prom=None)
    with httpx.Client(
        timeout=1.5,
        limits=httpx.Limits(max_connections=1, max_keepalive_connections=1),
    ) as client:
        return collect_metadata_service_signals(
            user, perms, prom=PrometheusRead(client, base_url)
        )


class _ProcessLivenessAdapter:
    def __init__(self) -> None:
        self._inner = AdminProcessLiveness()

    def entity_mcp(self) -> EntityMcpLiveness:
        snap = self._inner.probe("entity_mcp")
        return EntityMcpLiveness(
            probe_status=snap.probe_status,
            probe_target=snap.probe_target,
            prom_up=snap.prom_up,
            loop_lag_seconds=snap.loop_lag_seconds,
        )


def bind_dashboard_ports() -> None:
    register_dashboard_signal_provider(collect_source_collection_signals)
    register_dashboard_signal_provider(collect_entity_health_signals)
    register_dashboard_signal_provider(_metadata_service_signals)
    register_dashboard_signal_provider(collect_channel_monitoring_signals)
    register_dashboard_signal_provider(_service_health_signals)
    bind_access_log_reader(entity_access_logs_for_request)
    bind_process_liveness_port(_ProcessLivenessAdapter())
