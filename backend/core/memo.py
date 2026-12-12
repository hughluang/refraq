"""Process-local single-flight TTL memoization."""

from __future__ import annotations

import threading
import time
import weakref
from collections.abc import Callable, Hashable
from typing import Any, TypeVar

__all__ = ["SingleFlightMemo", "clear_all"]

T = TypeVar("T")

_INSTANCES_LOCK = threading.Lock()
_INSTANCES: weakref.WeakSet[SingleFlightMemo] = weakref.WeakSet()


class _InFlight:
    __slots__ = ("event", "exc", "value")

    def __init__(self) -> None:
        self.event = threading.Event()
        self.value: Any = None
        self.exc: BaseException | None = None


class SingleFlightMemo:
    """Coalesce concurrent calls per key and cache successes for ``ttl_seconds``."""

    def __init__(
        self,
        ttl_seconds: float,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl = ttl_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: dict[Hashable, tuple[float, Any]] = {}
        self._inflight: dict[Hashable, _InFlight] = {}
        with _INSTANCES_LOCK:
            _INSTANCES.add(self)

    def get(self, key: Hashable, compute: Callable[[], T]) -> T:
        with self._lock:
            cached = self._entries.get(key)
            if cached is not None:
                expires_at, value = cached
                if self._clock() < expires_at:
                    return value
                del self._entries[key]
            flight = self._inflight.get(key)
            if flight is None:
                flight = _InFlight()
                self._inflight[key] = flight
                is_owner = True
            else:
                is_owner = False

        if not is_owner:
            flight.event.wait()
            if flight.exc is not None:
                raise flight.exc
            return flight.value

        try:
            result = compute()
        except BaseException as exc:
            with self._lock:
                if self._inflight.get(key) is flight:
                    del self._inflight[key]
            flight.exc = exc
            flight.event.set()
            raise

        with self._lock:
            if self._inflight.get(key) is flight:
                del self._inflight[key]
                if self._ttl > 0:
                    self._entries[key] = (self._clock() + self._ttl, result)
        flight.value = result
        flight.event.set()
        return result

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._inflight.clear()


def clear_all() -> None:
    """Clear every SingleFlightMemo instance (for test isolation)."""
    with _INSTANCES_LOCK:
        instances = list(_INSTANCES)
    for instance in instances:
        instance.clear()
