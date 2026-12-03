"""Hourly Call Usage Ledger: in-process O(1) aggregation + 60s flush + 90-day retention."""

from __future__ import annotations

import math
import threading
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal, Protocol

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


OutcomeClass = Literal["service", "caller"]


@dataclass(frozen=True, slots=True)
class HourlyUsagePoint:
    hour: datetime
    calls: int
    errors: int
    service_errors: int
    caller_rejects: int


@dataclass(frozen=True, slots=True)
class TargetUsageSummary:
    surface: str
    target: str
    calls: int
    errors: int
    service_errors: int
    caller_rejects: int
    error_rate: float
    service_error_rate: float
    caller_reject_rate: float
    p95_ms: int | None
    top_codes: tuple[tuple[str, int], ...]


@dataclass(frozen=True, slots=True)
class ActorUsage:
    actor_key: str
    user_id: str | None
    pat_id: str | None
    credential_kind: str | None
    calls: int
    errors: int
    service_errors: int
    caller_rejects: int


@dataclass(frozen=True, slots=True)
class RedactedActorUsage:
    actor_key: str
    user_id: str | None
    user_label: str | None
    pat_id: str | None
    credential_kind: str | None
    calls: int
    errors: int
    service_errors: int
    caller_rejects: int
    anonymized: bool


@dataclass(frozen=True, slots=True)
class CallUsageSummary:
    total: int
    errors: int
    service_errors: int
    caller_rejects: int
    p95_ms: int | None
    hourly: tuple[HourlyUsagePoint, ...]
    by_target: tuple[TargetUsageSummary, ...]
    codes: tuple[tuple[str, int], ...]
    actors: tuple[ActorUsage, ...]


@dataclass(frozen=True, slots=True)
class SloReading:
    availability_target: float
    latency_target_ms: int
    attainment: float | None
    error_budget_remaining: float
    budget_exhausted: bool
    latency_compliant: bool | None


def summarize_call_usage(
    surface: str | Mapping[str, Collection[str] | None],
    since: datetime,
    *,
    targets: Collection[str] | None = None,
    classify: Callable[[str], OutcomeClass] | None = None,
    until: datetime | None = None,
) -> CallUsageSummary:
    """Aggregate call_usage_hourly rows into totals, P95, zero-filled hourly series, targets, codes, and actors."""
    surface_filters: dict[str, set[str] | None]
    if isinstance(surface, str):
        surface_filters = {surface: set(targets) if targets is not None else None}
    else:
        surface_filters = {
            surf: set(tgt) if tgt is not None else None
            for surf, tgt in surface.items()
        }

    end_ts = until or utc_now()
    start_hour = _truncate_hour(since)
    end_hour = _truncate_hour(end_ts)

    rows: list[CallUsageRecord] = []
    for surf in surface_filters:
        rows.extend(get_call_usage_store().read(surface=surf, since=since))

    total = 0
    errors = 0
    service_errors = 0
    caller_rejects = 0
    overall_buckets = [0] * _NUM_BUCKETS

    hourly_map: dict[datetime, list[int]] = {}
    target_acc: dict[tuple[str, str], dict[str, Any]] = {}
    code_map: dict[str, int] = {}
    actor_map: dict[tuple[str | None, str | None, str | None], list[int]] = {}

    for row in rows:
        allowed_targets = surface_filters.get(row.surface)
        if allowed_targets is not None and row.target not in allowed_targets:
            continue

        c_cnt = row.call_count
        e_cnt = row.error_count
        if e_cnt > 0:
            outcome_cls: OutcomeClass = classify(row.outcome) if classify is not None else "service"
            svc_e = e_cnt if outcome_cls == "service" else 0
            cal_e = e_cnt if outcome_cls == "caller" else 0
        else:
            svc_e = 0
            cal_e = 0

        total += c_cnt
        errors += e_cnt
        service_errors += svc_e
        caller_rejects += cal_e
        for i in range(min(_NUM_BUCKETS, len(row.duration_buckets))):
            overall_buckets[i] += row.duration_buckets[i]

        row_hour = _truncate_hour(row.hour)
        h_entry = hourly_map.setdefault(row_hour, [0, 0, 0, 0])
        h_entry[0] += c_cnt
        h_entry[1] += e_cnt
        h_entry[2] += svc_e
        h_entry[3] += cal_e

        t_key = (row.surface, row.target)
        t_entry = target_acc.setdefault(
            t_key,
            {
                "calls": 0,
                "errors": 0,
                "service_errors": 0,
                "caller_rejects": 0,
                "buckets": [0] * _NUM_BUCKETS,
                "codes": {},
            },
        )
        t_entry["calls"] += c_cnt
        t_entry["errors"] += e_cnt
        t_entry["service_errors"] += svc_e
        t_entry["caller_rejects"] += cal_e
        for i in range(min(_NUM_BUCKETS, len(row.duration_buckets))):
            t_entry["buckets"][i] += row.duration_buckets[i]

        if e_cnt > 0:
            code_map[row.outcome] = code_map.get(row.outcome, 0) + e_cnt
            t_entry["codes"][row.outcome] = t_entry["codes"].get(row.outcome, 0) + e_cnt

        a_key = (row.credential_kind, row.actor_token_id, row.user_id)
        a_entry = actor_map.setdefault(a_key, [0, 0, 0, 0])
        a_entry[0] += c_cnt
        a_entry[1] += e_cnt
        a_entry[2] += svc_e
        a_entry[3] += cal_e

    hourly: list[HourlyUsagePoint] = []
    cur = start_hour
    while cur <= end_hour:
        vals = hourly_map.get(cur, [0, 0, 0, 0])
        hourly.append(
            HourlyUsagePoint(
                hour=cur,
                calls=vals[0],
                errors=vals[1],
                service_errors=vals[2],
                caller_rejects=vals[3],
            )
        )
        cur += timedelta(hours=1)

    by_target: list[TargetUsageSummary] = []
    for (surf, tgt), td in sorted(
        target_acc.items(), key=lambda kv: kv[1]["calls"], reverse=True
    ):
        tc = td["calls"]
        te = td["errors"]
        tse = td["service_errors"]
        tcr = td["caller_rejects"]
        top_c = tuple(
            sorted(td["codes"].items(), key=lambda kv: kv[1], reverse=True)[:5]
        )
        by_target.append(
            TargetUsageSummary(
                surface=surf,
                target=tgt,
                calls=tc,
                errors=te,
                service_errors=tse,
                caller_rejects=tcr,
                error_rate=round(te / tc, 4) if tc > 0 else 0.0,
                service_error_rate=round(tse / tc, 4) if tc > 0 else 0.0,
                caller_reject_rate=round(tcr / tc, 4) if tc > 0 else 0.0,
                p95_ms=estimate_p95_from_buckets(td["buckets"]),
                top_codes=top_c,
            )
        )

    codes = tuple(sorted(code_map.items(), key=lambda kv: kv[1], reverse=True))
    actors = tuple(
        ActorUsage(
            actor_key=f"{cred or ''}:{tok or ''}:{uid or ''}",
            user_id=uid,
            pat_id=tok,
            credential_kind=cred,
            calls=vals[0],
            errors=vals[1],
            service_errors=vals[2],
            caller_rejects=vals[3],
        )
        for (cred, tok, uid), vals in sorted(
            actor_map.items(), key=lambda kv: kv[1][0], reverse=True
        )
    )

    return CallUsageSummary(
        total=total,
        errors=errors,
        service_errors=service_errors,
        caller_rejects=caller_rejects,
        p95_ms=estimate_p95_from_buckets(overall_buckets),
        hourly=tuple(hourly),
        by_target=tuple(by_target),
        codes=codes,
        actors=actors,
    )


def slo_attainment(
    summary: CallUsageSummary,
    *,
    availability_target: float,
    latency_target_ms: int,
) -> SloReading:
    """Compute SLO availability attainment, remaining error budget, and latency compliance."""
    latency_compliant: bool | None = (
        summary.p95_ms <= latency_target_ms if summary.p95_ms is not None else None
    )
    if summary.total <= 0:
        return SloReading(
            availability_target=availability_target,
            latency_target_ms=latency_target_ms,
            attainment=None,
            error_budget_remaining=1.0,
            budget_exhausted=False,
            latency_compliant=latency_compliant,
        )

    actual_error_rate = summary.service_errors / summary.total
    attainment = round(max(0.0, 1.0 - actual_error_rate), 6)
    allowed_error_rate = max(0.0, 1.0 - availability_target)
    if allowed_error_rate <= 0.0:
        remaining = 0.0 if summary.service_errors > 0 else 1.0
        exhausted = summary.service_errors > 0
    else:
        remaining = round(max(0.0, 1.0 - (actual_error_rate / allowed_error_rate)), 4)
        exhausted = actual_error_rate > allowed_error_rate

    return SloReading(
        availability_target=availability_target,
        latency_target_ms=latency_target_ms,
        attainment=attainment,
        error_budget_remaining=remaining,
        budget_exhausted=exhausted,
        latency_compliant=latency_compliant,
    )


def _extract_label(lbl: object, fallback: str | None) -> str | None:
    if lbl is None:
        return fallback
    if isinstance(lbl, str):
        return lbl
    val = getattr(lbl, "display_name", None) or getattr(lbl, "account", None) or fallback
    return str(val) if val is not None else None


def redact_actors(
    actors: Sequence[ActorUsage],
    *,
    reveal: bool,
    label_lookup: Callable[[list[str]], Mapping[str, object]] | None = None,
) -> tuple[RedactedActorUsage, ...]:
    """Redact actor identities unless ``reveal`` is True."""
    if not reveal:
        return tuple(
            RedactedActorUsage(
                actor_key=f"actor_{idx + 1}",
                user_id=None,
                user_label=f"Consumer #{idx + 1}",
                pat_id=None,
                credential_kind=actor.credential_kind,
                calls=actor.calls,
                errors=actor.errors,
                service_errors=actor.service_errors,
                caller_rejects=actor.caller_rejects,
                anonymized=True,
            )
            for idx, actor in enumerate(actors)
        )

    labels: Mapping[str, object] = {}
    if label_lookup is not None and actors:
        uids = [a.user_id for a in actors if a.user_id]
        if uids:
            labels = label_lookup(uids)

    return tuple(
        RedactedActorUsage(
            actor_key=actor.actor_key,
            user_id=actor.user_id,
            user_label=_extract_label(labels.get(actor.user_id), actor.user_id)
            if actor.user_id
            else None,
            pat_id=actor.pat_id,
            credential_kind=actor.credential_kind,
            calls=actor.calls,
            errors=actor.errors,
            service_errors=actor.service_errors,
            caller_rejects=actor.caller_rejects,
            anonymized=False,
        )
        for actor in actors
    )


def purge_expired_call_usage(now: datetime | None = None) -> int:
    cutoff = (now or utc_now()) - timedelta(days=CALL_USAGE_RETENTION_DAYS)
    return get_call_usage_store().purge_older_than(cutoff)
