"""Tests for AdminProcessLiveness target resolution and Prometheus parsing."""

from __future__ import annotations

from typing import Any

from backend.admin.service_health.liveness import (
    AdminProcessLiveness,
    PrometheusRead,
    _read_prom_process,
)
from backend.core.config import Settings


def _make_settings(**overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "REFRAQ_STORE_BACKEND": "persistent",
        "REFRAQ_MCP_HOST": "127.0.0.1",
        "REFRAQ_MCP_PORT": 8001,
        "REFRAQ_MCP_UPSTREAM": None,
        "REFRAQ_ENTITY_MCP_HOST": "127.0.0.1",
        "REFRAQ_ENTITY_MCP_PORT": 8002,
        "REFRAQ_ENTITY_MCP_UPSTREAM": None,
        "REFRAQ_PROMETHEUS_URL": "",
    }
    defaults.update(overrides)
    return Settings(**defaults)


def test_probe_uses_configured_upstreams() -> None:
    seen_urls: list[str] = []

    def fake_probe(url: str) -> str:
        seen_urls.append(url)
        return "ready"

    settings = _make_settings(
        REFRAQ_MCP_UPSTREAM="http://mcp:8001/",
        REFRAQ_ENTITY_MCP_UPSTREAM="http://entity-mcp:8002",
    )
    liveness = AdminProcessLiveness(
        settings=settings,
        readyz_probe=fake_probe,  # type: ignore[arg-type]
        prom_reader=lambda _proc: (True, 0.005),
    )

    mcp_snap = liveness.probe("mcp")
    entity_snap = liveness.probe("entity_mcp")

    assert seen_urls == ["http://mcp:8001/readyz", "http://entity-mcp:8002/readyz"]
    assert mcp_snap.probe_status == "ready"
    assert mcp_snap.probe_target == "mcp:8001"
    assert mcp_snap.prom_up is True
    assert mcp_snap.loop_lag_seconds == 0.005
    assert mcp_snap.inconsistent is False

    assert entity_snap.probe_status == "ready"
    assert entity_snap.probe_target == "entity-mcp:8002"
    assert entity_snap.inconsistent is False


def test_probe_falls_back_to_host_port_and_maps_wildcard_to_loopback() -> None:
    seen_urls: list[str] = []

    def fake_probe(url: str) -> str:
        seen_urls.append(url)
        return "unreachable"

    settings = _make_settings(
        REFRAQ_MCP_HOST="0.0.0.0",
        REFRAQ_MCP_PORT=8001,
        REFRAQ_ENTITY_MCP_HOST="127.0.0.1",
        REFRAQ_ENTITY_MCP_PORT=8002,
    )
    liveness = AdminProcessLiveness(
        settings=settings,
        readyz_probe=fake_probe,  # type: ignore[arg-type]
        prom_reader=lambda _proc: (True, 0.01),
    )

    mcp_snap = liveness.probe("mcp")
    entity_snap = liveness.probe("entity_mcp")

    assert seen_urls == [
        "http://127.0.0.1:8001/readyz",
        "http://127.0.0.1:8002/readyz",
    ]
    assert mcp_snap.probe_target == "127.0.0.1:8001"
    assert mcp_snap.inconsistent is True
    assert entity_snap.probe_target == "127.0.0.1:8002"
    assert entity_snap.inconsistent is True


def test_read_prom_process_parses_data_result(monkeypatch: Any) -> None:
    def fake_query_instant(_self: PrometheusRead, expr: str, *, time: int | None = None) -> dict[str, Any]:
        del time
        if expr.startswith("up{"):
            return {
                "status": "success",
                "data": {
                    "resultType": "vector",
                    "result": [{"metric": {"process": "mcp"}, "value": [1700000000, "1"]}],
                },
            }
        return {
            "status": "success",
            "data": {
                "resultType": "vector",
                "result": [{"metric": {"process": "mcp"}, "value": [1700000000, "0.0125"]}],
            },
        }

    monkeypatch.setattr(PrometheusRead, "query_instant", fake_query_instant)

    prom_up, loop_lag = _read_prom_process("mcp", base_url="http://prom:9090")

    assert prom_up is True
    assert loop_lag == 0.0125
