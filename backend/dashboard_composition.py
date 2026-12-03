"""Composition adapters binding cross-package attention signals into Console home."""

from __future__ import annotations

from backend.admin.dashboard import register_dashboard_signal_provider
from backend.channel.dashboard_signals import collect_channel_signals
from backend.entity.serving_health import collect_entity_health_signals
from backend.metadata.collection_health import collect_source_collection_signals
from backend.metadata.mcp_health import collect_metadata_mcp_signals

__all__ = ["bind_dashboard_ports"]


def bind_dashboard_ports() -> None:
    register_dashboard_signal_provider(collect_source_collection_signals)
    register_dashboard_signal_provider(collect_entity_health_signals)
    register_dashboard_signal_provider(collect_metadata_mcp_signals)
    register_dashboard_signal_provider(collect_channel_signals)
