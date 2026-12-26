"""Entity MCP HTTP process: Streamable HTTP, Bearer PAT or Delegated OAuth, reader pool only."""

from __future__ import annotations

import sys
from contextlib import asynccontextmanager

import uvicorn
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route

from backend.admin.mcp_gate import McpResourceGate
from backend.admin.principal import ResourceSurface
from backend.admin.service_health import observe_call_usage, observe_service_event
from backend.core.bulkhead import reset_peek_bulkhead
from backend.core.celery_broker import bind_job_producer
from backend.core.config import get_settings
from backend.core.health import readyz_bounded
from backend.core.http_runtime import apply_http_runtime, loop_heartbeat
from backend.core.load_shed import LoadSheddingMiddleware
from backend.core.metrics import metrics_response
from backend.core.request_id import RequestIdMiddleware
from backend.core.runtime import get_runtime_capacity, set_process_role
from backend.core.telemetry import ServiceTelemetryMiddleware, bind_call_observers
from backend.entity.entity_db import open_entity_reader_pool_when_persistent
from backend.entity.large_queries.download import DOWNLOAD_PATH, download
from backend.entity.mcp.catalog import MCP_PUBLIC_PATH
from backend.entity.mcp.server import mcp
from backend.worker.parameters import assemble_system_parameters


async def readyz(_request: Request) -> JSONResponse:
    return await readyz_bounded()


async def metrics(_request: Request) -> Response:
    return metrics_response()


def _transport_security() -> TransportSecuritySettings | None:
    settings = get_settings()
    if (
        settings.store_backend != "memory"
        and settings.refraq_entity_mcp_host in ("127.0.0.1", "localhost", "::1")
    ):
        return None
    return TransportSecuritySettings(enable_dns_rebinding_protection=False)


def ensure_entity_reader_pool_or_abort() -> None:
    """Start gate: probe the reader and signer pools, or abort before serving."""
    try:
        open_entity_reader_pool_when_persistent()
    except Exception as exc:  # noqa: BLE001 — process close path must exit
        print(f"Entity MCP pool open failed: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc


def create_mcp_http_app() -> Starlette:
    assemble_system_parameters()
    settings = get_settings()
    bind_job_producer(settings)
    inner = mcp.streamable_http_app(
        streamable_http_path=MCP_PUBLIC_PATH,
        stateless_http=True,
        transport_security=_transport_security(),
        host=settings.refraq_entity_mcp_host,
    )
    inner_lifespan = inner.router.lifespan_context

    @asynccontextmanager
    async def lifespan(_app: Starlette):
        apply_http_runtime()
        from backend.entity.channel_links import (
            NullEntityChannelLinks,
            bind_channel_link_port,
        )

        bind_channel_link_port(NullEntityChannelLinks())
        bind_call_observers([observe_service_event, observe_call_usage])
        open_entity_reader_pool_when_persistent()
        async with loop_heartbeat():
            async with inner_lifespan(inner):
                try:
                    yield
                finally:
                    reset_peek_bulkhead()

    return Starlette(
        routes=[
            Route("/readyz", endpoint=readyz, methods=["GET"]),
            Route("/metrics", endpoint=metrics, methods=["GET"]),
            Route(DOWNLOAD_PATH, endpoint=download, methods=["GET", "HEAD"]),
            Mount("/", app=McpResourceGate(inner, surface=ResourceSurface.ENTITY_MCP)),
        ],
        lifespan=lifespan,
        middleware=[
            Middleware(RequestIdMiddleware),
            Middleware(ServiceTelemetryMiddleware, surface="entity_mcp"),
            Middleware(LoadSheddingMiddleware),
        ],
    )


def main() -> None:
    assemble_system_parameters()
    set_process_role("entity_mcp")
    ensure_entity_reader_pool_or_abort()
    settings = get_settings()
    cap = get_runtime_capacity()
    uvicorn.run(
        create_mcp_http_app(),
        host=settings.refraq_entity_mcp_host,
        port=settings.refraq_entity_mcp_port,
        factory=False,
        access_log=False,  # Structured telemetry logs route templates only.
        timeout_keep_alive=cap.timeout_keep_alive,
    )


if __name__ == "__main__":
    main()
