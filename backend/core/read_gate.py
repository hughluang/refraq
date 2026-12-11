"""Per-caller share of the entity reader pools, and the slow-lane slot.

The share is checked before a connection is taken, so a caller over the share
is rejected immediately instead of waiting out the pool timeout.

Share percent is supplied by a callable. The default is 50, the parameter
seed. The entity package binds the live parameter when it is imported.
"""

from __future__ import annotations

import math
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token

from backend.core.errors import ReaderShareExceeded
from backend.core.metrics import record_reject
from backend.core.runtime import get_runtime_capacity

_actor: ContextVar[str | None] = ContextVar("entity_reader_actor", default=None)
_depth = threading.local()
_share_percent_provider: Callable[[], int] = lambda: 50


def bind_reader_share_percent(provider: Callable[[], int]) -> None:
    """Use ``provider`` for gates that were not given their own."""
    global _share_percent_provider
    _share_percent_provider = provider


def bind_reader_actor(actor_id: str) -> Token[str | None]:
    return _actor.set(actor_id)


def reset_reader_actor(token: Token[str | None]) -> None:
    _actor.reset(token)


def current_reader_actor() -> str | None:
    return _actor.get()


class ReaderGate:
    def __init__(self, share_percent_provider: Callable[[], int] | None = None) -> None:
        self._lock = threading.Lock()
        self._per_actor: dict[str, int] = {}
        self._total = 0
        self._slow = 0
        self._share_percent_provider = share_percent_provider

    def snapshot(self) -> tuple[int, int, int]:
        """Return ``(occupied, share_limit, slow_occupied)``."""
        with self._lock:
            return self._total, self.share_limit(), self._slow

    def share_limit(self) -> int:
        cap = get_runtime_capacity()
        slots = max(1, cap.reader_fast_pool_size + cap.reader_slow_pool_size)
        provider = self._share_percent_provider or _share_percent_provider
        percent = provider()
        return max(1, math.ceil(slots * int(percent) / 100))

    @contextmanager
    def hold(self, actor: str | None) -> Iterator[None]:
        """Count nested checkouts in one request as a single share hold."""
        depth = int(getattr(_depth, "n", 0))
        acquired = False
        if depth == 0 and actor:
            limit = self.share_limit()
            with self._lock:
                used = self._per_actor.get(actor, 0)
                if used >= limit:
                    record_reject(ReaderShareExceeded.code)
                    raise ReaderShareExceeded()
                self._per_actor[actor] = used + 1
                self._total += 1
            acquired = True
        _depth.n = depth + 1
        try:
            yield
        finally:
            _depth.n = depth
            if acquired:
                with self._lock:
                    self._total = max(0, self._total - 1)
                    left = self._per_actor.get(actor or "", 0) - 1
                    if left <= 0:
                        self._per_actor.pop(actor or "", None)
                    elif actor:
                        self._per_actor[actor] = left

    def try_slow(self) -> bool:
        limit = max(1, get_runtime_capacity().reader_slow_pool_size)
        with self._lock:
            if self._slow >= limit:
                return False
            self._slow += 1
            return True

    def release_slow(self) -> None:
        with self._lock:
            self._slow = max(0, self._slow - 1)


_gate = ReaderGate()


def get_reader_gate() -> ReaderGate:
    return _gate
