"""Hourly Call Usage Ledger: in-process O(1) aggregation + 60s flush + 90-day retention."""

from __future__ import annotations

import math
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Protocol

from sqlalchemy import BigInteger, DateTime, Index, Integer, String, delete, select
from sqlalchemy.dialects.postgresql import JSONB, insert as pg_insert
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.config import get_settings
from backend.core.db import Base, session_scope
from backend.core.metrics import SERVICE_EVENT_WRITE_ERRORS
from backend.core.telemetry import CallObservation
from backend.core.time import utc_now

CALL_USAGE_RETENTION_DAYS = 90
CALL_USAGE_SCHEDULE_KEY = "system:call-usage-purge"
CALL_USAGE_TASK_NAME = "backend.worker.tasks.purge_call_usage"
_FLUSH_INTERVAL_SEC = 60.0

# Upper bounds in milliseconds for 10 histogram buckets (last bucket is +inf).
DURATION_BUCKET_BOUNDS_MS: tuple[int | None, ...] = (
    50,
    100,
    250,
    500,
    1_000,
    2_500,
    5_000,
    10_000,
    30_000,
    None,
)
_NUM_BUCKETS = len(DURATION_BUCKET_BOUNDS_MS)


def _bucket_index(duration_ms: int) -> int:
    for idx, bound in enumerate(DURATION_BUCKET_BOUNDS_MS):
        if bound is None or duration_ms <= bound:
            return idx
    return _NUM_BUCKETS - 1


def estimate_p95_from_buckets(buckets: list[int] | tuple[int, ...]) -> int | None:
    total = sum(buckets)
    if total <= 0:
        return None
    target = math.ceil(total * 0.95)
    acc = 0
    for idx, count in enumerate(buckets):
        acc += count
        if acc >= target:
            bound = DURATION_BUCKET_BOUNDS_MS[idx]
            return bound if bound is not None else 30_000
    return 30_000


def _truncate_hour(ts: datetime) -> datetime:
    return ts.replace(minute=0, second=0, microsecond=0)


def _is_error_observation(obs: CallObservation) -> bool:
    if obs.kind == "mcp_tool":
        return obs.code != "ok"
    status = obs.status_code if obs.status_code is not None else 500
    return status >= 400 or obs.code not in ("ok", "OK")


class CallUsageHourlyRow(Base):
    __tablename__ = "call_usage_hourly"
    __table_args__ = (
        Index("ix_call_usage_hourly_hour_surface", "hour", "surface"),
    )

    hour: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    surface: Mapped[str] = mapped_column(String(32), primary_key=True)
    target: Mapped[str] = mapped_column(String(256), primary_key=True)
    outcome: Mapped[str] = mapped_column(String(64), primary_key=True)
    credential_kind: Mapped[str] = mapped_column(String(32), primary_key=True)
    actor_token_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    call_count: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    error_count: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    duration_buckets: Mapped[list[int]] = mapped_column(JSONB, nullable=False)


@dataclass(frozen=True, slots=True)
class CallUsageRecord:
    hour: datetime
    surface: str
    target: str
    outcome: str
    credential_kind: str | None
    actor_token_id: str | None
    user_id: str | None
    call_count: int
    error_count: int
    duration_buckets: tuple[int, ...]


_UsageKey = tuple[datetime, str, str, str, str, str, str]


@dataclass
class _Accumulator:
    call_count: int = 0
    error_count: int = 0
    buckets: list[int] | None = None

    def add(self, *, is_error: bool, duration_ms: int) -> None:
        self.call_count += 1
        if is_error:
            self.error_count += 1
        if self.buckets is None:
            self.buckets = [0] * _NUM_BUCKETS
        self.buckets[_bucket_index(duration_ms)] += 1


class CallUsageStore(Protocol):
    def upsert_batch(self, batch: dict[_UsageKey, _Accumulator]) -> None: ...
    def read(self, *, surface: str, since: datetime) -> list[CallUsageRecord]: ...
    def purge_older_than(self, cutoff: datetime) -> int: ...


class MemoryCallUsageStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._rows: dict[_UsageKey, list[Any]] = {}

    def upsert_batch(self, batch: dict[_UsageKey, _Accumulator]) -> None:
        with self._lock:
            for key, acc in batch.items():
                existing = self._rows.get(key)
                acc_buckets = acc.buckets or [0] * _NUM_BUCKETS
                if existing is None:
                    self._rows[key] = [acc.call_count, acc.error_count, list(acc_buckets)]
                else:
                    existing[0] += acc.call_count
                    existing[1] += acc.error_count
                    for i in range(_NUM_BUCKETS):
                        existing[2][i] += acc_buckets[i]

    def read(self, *, surface: str, since: datetime) -> list[CallUsageRecord]:
        since_hour = _truncate_hour(since)
        with self._lock:
            out: list[CallUsageRecord] = []
            for (hour, surf, target, outcome, cred, tok, uid), vals in self._rows.items():
                if surf != surface or hour < since_hour:
                    continue
                out.append(
                    CallUsageRecord(
                        hour=hour,
                        surface=surf,
                        target=target,
                        outcome=outcome,
                        credential_kind=cred or None,
                        actor_token_id=tok or None,
                        user_id=uid or None,
                        call_count=vals[0],
                        error_count=vals[1],
                        duration_buckets=tuple(vals[2]),
                    )
                )
            return out

    def purge_older_than(self, cutoff: datetime) -> int:
        cutoff_hour = _truncate_hour(cutoff)
        with self._lock:
            stale = [k for k in self._rows if k[0] < cutoff_hour]
            for k in stale:
                del self._rows[k]
            return len(stale)


class SqlCallUsageStore:
    def upsert_batch(self, batch: dict[_UsageKey, _Accumulator]) -> None:
        if not batch:
            return
        with session_scope() as session:
            for (hour, surface, target, outcome, cred, tok, uid), acc in batch.items():
                acc_buckets = acc.buckets or [0] * _NUM_BUCKETS
                existing = session.get(
                    CallUsageHourlyRow,
                    (hour, surface, target, outcome, cred, tok, uid),
                )
                if existing is None:
                    stmt = pg_insert(CallUsageHourlyRow).values(
                        hour=hour,
                        surface=surface,
                        target=target,
                        outcome=outcome,
                        credential_kind=cred,
                        actor_token_id=tok,
                        user_id=uid,
                        call_count=acc.call_count,
                        error_count=acc.error_count,
                        duration_buckets=list(acc_buckets),
                    ).on_conflict_do_nothing()
                    session.execute(stmt)
                    existing = session.get(
                        CallUsageHourlyRow,
                        (hour, surface, target, outcome, cred, tok, uid),
                    )
                    if existing is not None and existing.call_count == acc.call_count:
                        continue
                if existing is not None:
                    existing.call_count = int(existing.call_count) + acc.call_count
                    existing.error_count = int(existing.error_count) + acc.error_count
                    merged = list(existing.duration_buckets or [0] * _NUM_BUCKETS)
                    for i in range(_NUM_BUCKETS):
                        merged[i] = int(merged[i]) + acc_buckets[i]
                    existing.duration_buckets = merged

    def read(self, *, surface: str, since: datetime) -> list[CallUsageRecord]:
        since_hour = _truncate_hour(since)
        with session_scope() as session:
            rows = session.scalars(
                select(CallUsageHourlyRow).where(
                    CallUsageHourlyRow.surface == surface,
                    CallUsageHourlyRow.hour >= since_hour,
                )
            ).all()
            return [
                CallUsageRecord(
                    hour=row.hour,
                    surface=row.surface,
                    target=row.target,
                    outcome=row.outcome,
                    credential_kind=row.credential_kind or None,
                    actor_token_id=row.actor_token_id or None,
                    user_id=row.user_id or None,
                    call_count=int(row.call_count),
                    error_count=int(row.error_count),
                    duration_buckets=tuple(int(x) for x in (row.duration_buckets or [0] * _NUM_BUCKETS)),
                )
                for row in rows
            ]

    def purge_older_than(self, cutoff: datetime) -> int:
        cutoff_hour = _truncate_hour(cutoff)
        with session_scope() as session:
            res = session.execute(
                delete(CallUsageHourlyRow).where(CallUsageHourlyRow.hour < cutoff_hour)
            )
            return int(res.rowcount or 0)


_store_lock = threading.Lock()
_store: CallUsageStore | None = None

_buffer_lock = threading.Lock()
_buffer: dict[_UsageKey, _Accumulator] = {}
_flusher_started = False


def get_call_usage_store() -> CallUsageStore:
    global _store
    with _store_lock:
        if _store is None:
            if get_settings().store_backend == "memory":
                _store = MemoryCallUsageStore()
            else:
                _store = SqlCallUsageStore()
    return _store


def reset_call_usage_store() -> None:
    global _store
    with _store_lock:
        _store = None
    with _buffer_lock:
        _buffer.clear()


def _flusher_loop() -> None:
    while True:
        threading.Event().wait(_FLUSH_INTERVAL_SEC)
        flush_call_usage()


def _ensure_flusher() -> None:
    global _flusher_started
    if _flusher_started:
        return
    with _buffer_lock:
        if _flusher_started:
            return
        thread = threading.Thread(
            target=_flusher_loop,
            name="refraq-call-usage-flush",
            daemon=True,
        )
        thread.start()
        _flusher_started = True


def observe_call_usage(obs: CallObservation) -> None:
    """O(1) in-memory accumulation of every HTTP and MCP call."""
    key: _UsageKey = (
        _truncate_hour(obs.created_at),
        obs.surface,
        obs.target[:256],
        obs.code[:64],
        (obs.credential_kind or "")[:32],
        (obs.actor_token_id or "")[:64],
        (obs.user_id or "")[:64],
    )
    is_error = _is_error_observation(obs)
    if get_settings().store_backend == "memory":
        acc = _Accumulator()
        acc.add(is_error=is_error, duration_ms=obs.duration_ms)
        get_call_usage_store().upsert_batch({key: acc})
        return
    with _buffer_lock:
        acc = _buffer.get(key)
        if acc is None:
            acc = _Accumulator()
            _buffer[key] = acc
        acc.add(is_error=is_error, duration_ms=obs.duration_ms)
    _ensure_flusher()


def flush_call_usage() -> int:
    """Flush buffered call usage to the store. Never raises."""
    with _buffer_lock:
        if not _buffer:
            return 0
        batch = dict(_buffer)
        _buffer.clear()
    try:
        get_call_usage_store().upsert_batch(batch)
        return len(batch)
    except Exception:  # noqa: BLE001 — telemetry flush must never break caller
        SERVICE_EVENT_WRITE_ERRORS.inc()
        return 0


def read_call_usage(*, surface: str, since: datetime) -> list[CallUsageRecord]:
    """Read hourly call usage rows for a surface since the given instant."""
    return get_call_usage_store().read(surface=surface, since=since)


def purge_expired_call_usage(now: datetime | None = None) -> int:
    cutoff = (now or utc_now()) - timedelta(days=CALL_USAGE_RETENTION_DAYS)
    return get_call_usage_store().purge_older_than(cutoff)
