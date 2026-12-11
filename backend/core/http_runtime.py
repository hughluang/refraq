"""Apply process-local HTTP runtime capacity (limiter, admission, metrics, loop heartbeat)."""

from __future__ import annotations

import asyncio
import os
import time
from contextlib import asynccontextmanager
from typing import AsyncIterator

import anyio

from backend.core.bulkhead import get_peek_bulkhead
from backend.core.metrics import EVENT_LOOP_LAG, bind_capacity_gauges
from backend.core.runtime import (
    get_runtime_capacity,
    log_capacity_warnings,
    validate_runtime_capacity,
)

_HEARTBEAT_INTERVAL_SEC = 1.0


def apply_http_runtime() -> None:
    cap = get_runtime_capacity()
    if os.environ.get("REFRAQ_CAPACITY_STRICT", "").strip() == "1":
        validate_runtime_capacity(cap)
    limiter = anyio.to_thread.current_default_thread_limiter()
    limiter.total_tokens = cap.thread_tokens
    log_capacity_warnings(cap)
    bind_capacity_gauges()
    get_peek_bulkhead()


async def _loop_heartbeat(stop: asyncio.Event) -> None:
    EVENT_LOOP_LAG.set(0.0)
    expected = time.perf_counter() + _HEARTBEAT_INTERVAL_SEC
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=_HEARTBEAT_INTERVAL_SEC)
            break
        except TimeoutError:
            pass
        now = time.perf_counter()
        lag = max(0.0, now - expected)
        EVENT_LOOP_LAG.set(lag)
        expected = now + _HEARTBEAT_INTERVAL_SEC


@asynccontextmanager
async def loop_heartbeat() -> AsyncIterator[None]:
    """Measure event-loop scheduling lag every second while the HTTP process serves."""
    stop = asyncio.Event()
    task = asyncio.create_task(_loop_heartbeat(stop))
    try:
        yield
    finally:
        stop.set()
        await task
