"""Liveness and readiness probes."""

from __future__ import annotations

import asyncio

import anyio
from anyio import CapacityLimiter
from fastapi import APIRouter
from fastapi.responses import JSONResponse
from starlette.responses import Response

from backend.core.config import get_settings
from backend.core.db import ping_database
from backend.core.metrics import metrics_response
from backend.core.redis_client import ping_redis

READYZ_DEADLINE_SEC = 3.0

router = APIRouter(tags=["health"])
_PROBE_LIMITER = "_refraq_readyz_limiter"


def _probe_limiter() -> CapacityLimiter:
    """One readiness probe at a time, independent of tool and auth threads."""
    loop = asyncio.get_running_loop()
    limiter = getattr(loop, _PROBE_LIMITER, None)
    if not isinstance(limiter, CapacityLimiter):
        limiter = CapacityLimiter(1)
        setattr(loop, _PROBE_LIMITER, limiter)
    return limiter


def probe_ready() -> JSONResponse:
    settings = get_settings()
    if settings.store_backend == "memory":
        return JSONResponse(status_code=200, content={"status": "ready", "backend": "memory"})
    try:
        ping_database()
        ping_redis()
    except Exception as exc:  # noqa: BLE001 — readiness must surface dependency errors
        return JSONResponse(
            status_code=503,
            content={"status": "not_ready", "detail": str(exc)},
        )
    return JSONResponse(
        status_code=200,
        content={"status": "ready", "backend": "persistent"},
    )


async def readyz_bounded() -> JSONResponse:
    """Run the probe off the event loop and answer 503 when it exceeds the deadline."""
    try:
        return await asyncio.wait_for(
            anyio.to_thread.run_sync(
                probe_ready,
                abandon_on_cancel=True,
                limiter=_probe_limiter(),
            ),
            timeout=READYZ_DEADLINE_SEC,
        )
    except TimeoutError:
        return JSONResponse(
            status_code=503,
            content={"status": "not_ready", "detail": "readiness probe timed out"},
        )


@router.get("/healthz")
def healthz() -> dict[str, str]:
    settings = get_settings()
    return {"status": "ok", "env": settings.refraq_env}


@router.get("/readyz")
async def readyz() -> JSONResponse:
    return await readyz_bounded()


@router.get("/metrics")
async def metrics() -> Response:
    return metrics_response()
