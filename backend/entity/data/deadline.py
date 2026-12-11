"""Per-request deadline for interactive entity reads.

The API owns the budget. The gateway timeout is only an outer backstop.
Checkout wait and ``statement_timeout`` both consume whatever is left.
"""

from __future__ import annotations

import time
from contextvars import ContextVar, Token

from backend.core.errors import PlatformTimeout

_deadline_at: ContextVar[float | None] = ContextVar(
    "entity_request_deadline", default=None
)


def begin_request_deadline(budget_ms: int) -> Token[float | None]:
    return _deadline_at.set(time.monotonic() + max(1, int(budget_ms)) / 1000.0)


def end_request_deadline(token: Token[float | None]) -> None:
    _deadline_at.reset(token)


def deadline_active() -> bool:
    return _deadline_at.get() is not None


def remaining_ms() -> int:
    """Milliseconds still inside the deadline. Raises when the budget is spent."""
    deadline = _deadline_at.get()
    if deadline is None:
        raise PlatformTimeout()
    left = int((deadline - time.monotonic()) * 1000)
    if left < 1:
        raise PlatformTimeout()
    return left
