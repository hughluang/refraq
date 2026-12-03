"""Published port for Entity MCP process liveness (readyz probe + Prometheus up).

Entity never imports Prometheus HTTP clients directly. Composition binds the adapter.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

__all__ = [
    "EntityMcpLiveness",
    "FakeProcessLiveness",
    "ProcessLivenessPort",
    "bind_process_liveness_port",
    "read_entity_mcp_liveness",
]


@dataclass(frozen=True, slots=True)
class EntityMcpLiveness:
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


class ProcessLivenessPort(Protocol):
    def entity_mcp(self) -> EntityMcpLiveness: ...


class FakeProcessLiveness:
    """In-memory / test adapter for ProcessLivenessPort."""

    def __init__(self, status: EntityMcpLiveness | None = None) -> None:
        self._status = status or EntityMcpLiveness(probe_status="in_process")

    def entity_mcp(self) -> EntityMcpLiveness:
        return self._status


_port: ProcessLivenessPort | None = None


def bind_process_liveness_port(port: ProcessLivenessPort | None) -> None:
    global _port
    _port = port


def read_entity_mcp_liveness() -> EntityMcpLiveness:
    if _port is not None:
        return _port.entity_mcp()
    return EntityMcpLiveness(probe_status="in_process")
