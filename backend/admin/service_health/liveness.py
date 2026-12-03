"""Production adapter for Entity MCP process liveness (readyz probe + Prometheus up)."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Literal

import httpx

from backend.admin.host.prometheus import HostSeriesUnavailable, PrometheusRead
from backend.core.config import get_settings
from backend.core.time import utc_now


@dataclass(frozen=True, slots=True)
class ProcessLivenessSnapshot:
    probe_status: Literal["ready", "unreachable", "in_process"]
    probe_target: str | None = None
    prom_up: bool | None = None
    loop_lag_seconds: float | None = None

    @property
    def inconsistent(self) -> bool:
        if self.probe_status == "unreachable" and self.prom_up is True:
            return True
        if self.probe_status == "ready" and self.prom_up is False:
            return True
        return False


def _probe_readyz(host: str, port: int) -> Literal["ready", "unreachable"]:
    url = f"http://{host}:{port}/readyz"
    try:
        with urllib.request.urlopen(url, timeout=0.5) as resp:
            if resp.status == 200:
                payload = json.loads(resp.read().decode("utf-8"))
                if payload.get("status") == "ready":
                    return "ready"
    except (OSError, ValueError, urllib.error.URLError):
        return "unreachable"
    return "unreachable"


def _read_prom_process(process: Literal["mcp", "entity_mcp"]) -> tuple[bool | None, float | None]:
    base_url = get_settings().refraq_prometheus_url
    if not base_url:
        return None, None
    end_unix = int(utc_now().replace(microsecond=0).timestamp())
    try:
        with httpx.Client(
            timeout=1.5,
            limits=httpx.Limits(max_connections=1, max_keepalive_connections=1),
        ) as client:
            prom = PrometheusRead(client, base_url)
            up_res = prom.query_instant(
                f'up{{job="refraq_app",process="{process}"}}', time=end_unix
            )
            lag_res = prom.query_instant(
                f'refraq_event_loop_lag_seconds{{job="refraq_app",process="{process}"}}',
                time=end_unix,
            )
    except (HostSeriesUnavailable, httpx.HTTPError):
        return None, None

    prom_up: bool | None = None
    for sample in up_res.get("result") or []:
        val = sample.get("value")
        if isinstance(val, list) and len(val) == 2:
            try:
                prom_up = float(val[1]) >= 1.0
                break
            except (TypeError, ValueError):
                pass

    loop_lag: float | None = None
    for sample in lag_res.get("result") or []:
        val = sample.get("value")
        if isinstance(val, list) and len(val) == 2:
            try:
                loop_lag = float(val[1])
                break
            except (TypeError, ValueError):
                pass

    return prom_up, loop_lag


class AdminProcessLiveness:
    """Checks MCP /readyz and Prometheus up{process=...}."""

    def probe(self, process: Literal["mcp", "entity_mcp"]) -> ProcessLivenessSnapshot:
        settings = get_settings()
        if settings.store_backend == "memory":
            return ProcessLivenessSnapshot(probe_status="in_process")
        if process == "mcp":
            host = settings.refraq_mcp_host
            port = settings.refraq_mcp_port
        else:
            host = settings.refraq_entity_mcp_host
            port = settings.refraq_entity_mcp_port
        probe_status = _probe_readyz(host, port)
        prom_up, loop_lag = _read_prom_process(process)
        return ProcessLivenessSnapshot(
            probe_status=probe_status,
            probe_target=f"{host}:{port}",
            prom_up=prom_up,
            loop_lag_seconds=loop_lag,
        )
