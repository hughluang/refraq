"""SQLAlchemy engine and session factory for persistent User/Role stores."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from functools import lru_cache

from pgvector.psycopg import register_vector
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import NullPool, QueuePool
from sqlalchemy.util import queue as sqla_queue

from backend.core.config import get_settings
from backend.core.errors import AppError, PlatformCapacityExceeded, PlatformTimeout
from backend.core.metrics import observe_pool_checkout_wait, record_reject, set_pool_gauges
from backend.core.runtime import get_runtime_capacity

_SQLSTATE_CAPACITY = frozenset({"53300", "08001", "08004"})
_SQLSTATE_TIMEOUT = frozenset({"57014"})
_CAPACITY_TYPE_NAMES = frozenset({"ConnectionTimeout", "TooManyConnections"})
_TIMEOUT_TYPE_NAMES = frozenset({"QueryCanceled"})
_HTTP_ROLES = frozenset({"api", "mcp", "entity_mcp"})
_HTTP_IDLE_IN_TRANSACTION_MS = 60_000
_PROBE_CONNECT_TIMEOUT_SEC = 2
_PROBE_STATEMENT_TIMEOUT_MS = 2_000
_probe_engine: Engine | None = None
_probe_engine_lock = threading.Lock()
_checkout_budget_sec: ContextVar[float | None] = ContextVar(
    "refraq_checkout_budget_sec", default=None
)


class CheckoutBudgetExceeded(PoolTimeoutError):
    """Checkout wait used up the caller's remaining request budget."""


@contextmanager
def bind_checkout_budget(seconds: float | None) -> Iterator[None]:
    """Cap the next pool checkout on this context. ``None`` keeps the pool timeout."""
    if seconds is None:
        yield
        return
    token: Token[float | None] = _checkout_budget_sec.set(max(0.001, float(seconds)))
    try:
        yield
    finally:
        _checkout_budget_sec.reset(token)


class Base(DeclarativeBase):
    """Shared metadata root; domain packages define tables against this base."""


class ObservedQueuePool(QueuePool):
    """QueuePool that records checkout wait, including time blocked on a full pool.

    A context-local budget shorter than ``pool_timeout`` fails as
    ``CheckoutBudgetExceeded`` instead of waiting out the pool timeout.
    """

    def _do_get(self):  # type: ignore[no-untyped-def]
        started = time.perf_counter()
        budget = _checkout_budget_sec.get()
        try:
            if budget is None or budget >= self._timeout:
                return super()._do_get()
            return self._do_get_bounded(max(0.001, budget))
        finally:
            observe_pool_checkout_wait(time.perf_counter() - started)

    def _do_get_bounded(self, timeout: float):  # type: ignore[no-untyped-def]
        use_overflow = self._max_overflow > -1
        wait = use_overflow and self._overflow >= self._max_overflow
        try:
            return self._pool.get(wait, timeout)
        except sqla_queue.Empty:
            pass
        if use_overflow and self._overflow >= self._max_overflow:
            if not wait:
                return self._do_get_bounded(timeout)
            raise CheckoutBudgetExceeded(
                "QueuePool checkout exceeded the request budget, "
                "timeout %0.2f" % timeout,
                code="3o7r",
            )
        if self._inc_overflow():
            try:
                return self._create_connection()
            except BaseException:
                self._dec_overflow()
                raise
        return self._do_get_bounded(timeout)


def _sync_pool_gauges(engine: Engine) -> None:
    pool = engine.pool
    overflow = pool.overflow()
    checked_out = pool.checkedout()
    size = pool.size()
    cap = get_runtime_capacity()
    set_pool_gauges(
        checked_out=checked_out,
        overflow=overflow,
        size=size,
        max_overflow=cap.max_overflow,
    )


def _connect_args(database_url: str) -> dict[str, str | int]:
    options = ["-c TimeZone=UTC"]
    cap = get_runtime_capacity()
    if cap.statement_timeout_ms is not None:
        options.append(f"-c statement_timeout={int(cap.statement_timeout_ms)}")
    if cap.role in _HTTP_ROLES:
        options.append(
            f"-c idle_in_transaction_session_timeout={_HTTP_IDLE_IN_TRANSACTION_MS}"
        )
    connect_args: dict[str, str | int] = {}
    if database_url.startswith("postgresql"):
        connect_args["options"] = " ".join(options)
        connect_args["connect_timeout"] = int(cap.connect_timeout_sec)
    return connect_args


def _probe_connect_args(database_url: str) -> dict[str, str | int]:
    """Short connect and statement bounds for the readiness probe only."""
    if not database_url.startswith("postgresql"):
        return {}
    cap = get_runtime_capacity()
    connect_timeout = min(_PROBE_CONNECT_TIMEOUT_SEC, int(cap.connect_timeout_sec))
    return {
        "connect_timeout": max(1, connect_timeout),
        "options": (
            "-c TimeZone=UTC "
            f"-c statement_timeout={_PROBE_STATEMENT_TIMEOUT_MS}"
        ),
    }


def _probe_engine_for_ping() -> Engine:
    """A fresh connection, not a checkout from the serving pool."""
    global _probe_engine
    engine = _probe_engine
    if engine is not None:
        return engine
    with _probe_engine_lock:
        engine = _probe_engine
        if engine is None:
            settings = get_settings()
            if not settings.database_url:
                raise RuntimeError("DATABASE_URL is required for persistent Store Backend")
            engine = create_engine(
                settings.database_url,
                poolclass=NullPool,
                pool_pre_ping=False,
                hide_parameters=True,
                connect_args=_probe_connect_args(settings.database_url),
            )
            _probe_engine = engine
        return engine


@lru_cache
def get_engine() -> Engine:
    settings = get_settings()
    if not settings.database_url:
        raise RuntimeError("DATABASE_URL is required for persistent Store Backend")
    cap = get_runtime_capacity()
    engine = create_engine(
        settings.database_url,
        poolclass=ObservedQueuePool,
        pool_size=cap.pool_size,
        max_overflow=cap.max_overflow,
        pool_timeout=cap.pool_timeout_sec,
        pool_recycle=cap.pool_recycle_sec or -1,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args=_connect_args(settings.database_url),
    )

    def _on_pool_event(*_args: object, **_kwargs: object) -> None:
        _sync_pool_gauges(engine)

    event.listen(engine, "checkout", _on_pool_event)
    event.listen(engine, "checkin", _on_pool_event)
    if settings.database_url.startswith("postgresql"):

        def _register_vector(dbapi_connection: object, *_args: object) -> None:
            register_vector(dbapi_connection)

        event.listen(engine, "connect", _register_vector)
    return engine


@lru_cache
def get_session_factory() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), autoflush=False, autocommit=False)


def _exception_chain(exc: BaseException) -> list[BaseException]:
    seen: set[int] = set()
    out: list[BaseException] = []
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        out.append(current)
        orig = getattr(current, "orig", None)
        if isinstance(orig, BaseException) and id(orig) not in seen:
            seen.add(id(orig))
            out.append(orig)
        current = current.__cause__ or current.__context__
    return out


def _sqlstate(exc: BaseException) -> str | None:
    for item in _exception_chain(exc):
        code = getattr(item, "sqlstate", None) or getattr(item, "pgcode", None)
        if isinstance(code, str) and code:
            return code
    return None


def map_platform_db_error(exc: BaseException) -> AppError | None:
    """Translate platform-pool / platform-Postgres failures to Problem Codes."""
    if isinstance(exc, CheckoutBudgetExceeded):
        record_reject(PlatformTimeout.code)
        return PlatformTimeout()
    if isinstance(exc, PoolTimeoutError):
        record_reject(PlatformCapacityExceeded.code)
        return PlatformCapacityExceeded()
    state = _sqlstate(exc)
    type_names = {type(item).__name__ for item in _exception_chain(exc)}
    if state in _SQLSTATE_TIMEOUT or type_names & _TIMEOUT_TYPE_NAMES:
        record_reject(PlatformTimeout.code)
        return PlatformTimeout()
    if state in _SQLSTATE_CAPACITY or type_names & _CAPACITY_TYPE_NAMES:
        record_reject(PlatformCapacityExceeded.code)
        return PlatformCapacityExceeded()
    return None


@contextmanager
def session_scope() -> Iterator[Session]:
    factory = get_session_factory()
    session = factory()
    try:
        yield session
        session.commit()
    except Exception as exc:
        session.rollback()
        if isinstance(exc, AppError):
            raise
        mapped = map_platform_db_error(exc)
        if mapped is not None:
            raise mapped from exc
        raise
    finally:
        session.close()


def ping_database() -> None:
    """Prove Postgres accepts a new connection and a short statement.

    The probe does not check out a serving-pool connection. A stuck checkout
    or a pooled session idle in a transaction cannot pin readiness.
    """
    with _probe_engine_for_ping().connect() as conn:
        conn.execute(text("SELECT 1"))


def reset_db_singletons() -> None:
    global _probe_engine
    get_session_factory.cache_clear()
    engine = None
    try:
        engine = get_engine()
    except Exception:
        pass
    get_engine.cache_clear()
    if engine is not None:
        engine.dispose()
    with _probe_engine_lock:
        probe = _probe_engine
        _probe_engine = None
    if probe is not None:
        probe.dispose()
