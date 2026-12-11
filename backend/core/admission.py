"""Admit work that waits on an external system (ADR 0045)."""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Callable
from concurrent.futures import Future
from typing import TypeVar

import anyio

from backend.core.bulkhead import (
    ActorShareExceeded,
    CapacityExceeded,
    get_peek_bulkhead,
)
from backend.core.errors import AdmissionActorLimitExceeded, AdmissionCapacityExceeded
from backend.core.metrics import record_reject
from backend.core.request_id import get_request_id

__all__ = [
    "GUEST_ACTOR",
    "admission_cancel_fired",
    "await_admitted",
    "await_cancellable",
    "bind_admission_cancel",
    "clear_admission_cancel",
]

logger = logging.getLogger(__name__)

GUEST_ACTOR = "guest"

T = TypeVar("T")

_bridge_local = threading.local()


class _QueryCancelBridge:
    """One admitted call. The event loop fires it; the worker binds the query."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cancel: Callable[[], None] | None = None
        self._fired = False

    def bind(self, cancel: Callable[[], None]) -> bool:
        """Register `cancel`. Return False when the caller already disconnected."""
        with self._lock:
            if self._fired:
                pending = cancel
            else:
                self._cancel = cancel
                pending = None
        if pending is not None:
            self._invoke(pending)
            return False
        return True

    def fire(self) -> None:
        with self._lock:
            self._fired = True
            cancel = self._cancel
            self._cancel = None
        if cancel is not None:
            self._invoke(cancel)

    def clear(self) -> None:
        """Drop the callback. A later fire must not cancel rollback after success."""
        with self._lock:
            self._cancel = None

    @property
    def fired(self) -> bool:
        with self._lock:
            return self._fired

    def _invoke(self, cancel: Callable[[], None]) -> None:
        try:
            cancel()
        except Exception:
            logger.exception("admission cancel hook failed")


def _current_bridge() -> _QueryCancelBridge | None:
    bridge = getattr(_bridge_local, "bridge", None)
    return bridge if isinstance(bridge, _QueryCancelBridge) else None


def bind_admission_cancel(cancel: Callable[[], None]) -> bool:
    """Bind the active query's cancel hook. False means do not start the query."""
    bridge = _current_bridge()
    if bridge is None:
        return True
    return bridge.bind(cancel)


def clear_admission_cancel() -> None:
    bridge = _current_bridge()
    if bridge is not None:
        bridge.clear()


def admission_cancel_fired() -> bool:
    bridge = _current_bridge()
    return bridge is not None and bridge.fired


def _install_bridge(bridge: _QueryCancelBridge) -> None:
    _bridge_local.bridge = bridge


def _remove_bridge() -> None:
    _bridge_local.bridge = None


def _consume_admitted(future: Future[object]) -> None:
    if future.cancelled():
        return
    exc = future.exception()
    if exc is not None:
        logger.debug("admitted work finished after the caller disconnected", exc_info=exc)


def _reject_capacity(exc: CapacityExceeded, actor_key: str) -> AdmissionCapacityExceeded:
    record_reject(AdmissionCapacityExceeded.code)
    logger.warning(
        "admission reject code=%s actor=%s occupied=%s limit=%s request_id=%s",
        AdmissionCapacityExceeded.code,
        actor_key,
        exc.occupied,
        exc.limit,
        get_request_id() or "-",
    )
    return AdmissionCapacityExceeded()


def _reject_share(exc: ActorShareExceeded, actor_key: str) -> AdmissionActorLimitExceeded:
    record_reject(AdmissionActorLimitExceeded.code)
    logger.warning(
        "admission reject code=%s actor=%s occupied=%s limit=%s request_id=%s",
        AdmissionActorLimitExceeded.code,
        actor_key,
        exc.occupied,
        exc.limit,
        get_request_id() or "-",
    )
    return AdmissionActorLimitExceeded()


async def await_cancellable(fn: Callable[[], T]) -> T:
    """Run ``fn`` on the request thread limiter. Disconnect cancels the backend.

    The worker keeps the bridge so an in-flight query can ``PQcancel`` and
    finish its own cleanup after the HTTP task has been abandoned.
    """

    bridge = _QueryCancelBridge()

    def _call() -> T:
        _install_bridge(bridge)
        try:
            return fn()
        finally:
            _remove_bridge()

    try:
        return await anyio.to_thread.run_sync(_call, abandon_on_cancel=True)
    except anyio.get_cancelled_exc_class():
        bridge.fire()
        raise


async def await_admitted(actor_key: str, fn: Callable[[], T]) -> T:
    """Run `fn` in the admission pool. No queue: full pool / share fails immediately.

    Client disconnect cancels this coroutine. The worker keeps the bridge so
    the in-flight query can cancel its backend and finish its own cleanup.
    """

    bridge = _QueryCancelBridge()

    def _call() -> T:
        _install_bridge(bridge)
        try:
            return fn()
        finally:
            _remove_bridge()

    try:
        future = get_peek_bulkhead().submit_nowait(actor_key, _call)
    except ActorShareExceeded as exc:
        raise _reject_share(exc, actor_key) from exc
    except CapacityExceeded as exc:
        raise _reject_capacity(exc, actor_key) from exc
    try:
        return await asyncio.wrap_future(future)
    except asyncio.CancelledError:
        bridge.fire()
        future.add_done_callback(_consume_admitted)
        raise
