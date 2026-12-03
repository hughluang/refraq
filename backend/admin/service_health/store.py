"""Service Event storage (Memory and SQL) and 7-day retention."""

from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Protocol

from sqlalchemy import DateTime, Index, Integer, String, Text, delete, func, select
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.config import get_settings
from backend.core.db import Base, session_scope
from backend.core.pagination import apply_offset_page, apply_sql_page
from backend.core.telemetry import ServiceEventInput
from backend.core.time import utc_now

SERVICE_EVENT_RETENTION_DAYS = 7
SERVICE_EVENT_SCHEDULE_KEY = "system:service-event-purge"
SERVICE_EVENT_TASK_NAME = "backend.worker.tasks.purge_service_events"


class ServiceEventRow(Base):
    __tablename__ = "service_events"
    __table_args__ = (
        Index("ix_service_events_created_at", "created_at"),
        Index("ix_service_events_request_id", "request_id"),
        Index("ix_service_events_process_code", "process", "code"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    process: Mapped[str] = mapped_column(String(32), nullable=False)
    surface: Mapped[str] = mapped_column(String(32), nullable=False)
    route_or_tool: Mapped[str] = mapped_column(String(256), nullable=False)
    method: Mapped[str | None] = mapped_column(String(16), nullable=True)
    status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    user_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    actor_token_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False)


@dataclass(frozen=True)
class ServiceEventRecord:
    id: str
    created_at: datetime
    request_id: str
    process: str
    surface: str
    route_or_tool: str
    method: str | None
    status_code: int | None
    user_id: str | None
    actor_token_id: str | None
    code: str
    message: str | None
    duration_ms: int


def _row_to_record(row: ServiceEventRow) -> ServiceEventRecord:
    return ServiceEventRecord(
        id=row.id,
        created_at=row.created_at,
        request_id=row.request_id,
        process=row.process,
        surface=row.surface,
        route_or_tool=row.route_or_tool,
        method=row.method,
        status_code=row.status_code,
        user_id=row.user_id,
        actor_token_id=row.actor_token_id,
        code=row.code,
        message=row.message,
        duration_ms=row.duration_ms,
    )


class ServiceEventStore(Protocol):
    def append(self, record: ServiceEventRecord) -> None: ...

    def list_events(
        self,
        *,
        process: str | None = None,
        surface: str | None = None,
        route_or_tool: str | None = None,
        code: str | None = None,
        request_id: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int | None = 50,
        offset: int = 0,
    ) -> tuple[list[ServiceEventRecord], int]: ...

    def get_by_request_id(self, request_id: str) -> list[ServiceEventRecord]: ...

    def summarize_since(self, since: datetime) -> dict[str, Any]: ...

    def purge_older_than(self, cutoff: datetime) -> int: ...


class MemoryServiceEventStore:
    def __init__(self) -> None:
        self._items: list[ServiceEventRecord] = []
        self._lock = threading.Lock()

    def append(self, record: ServiceEventRecord) -> None:
        with self._lock:
            self._items.append(record)

    def list_events(
        self,
        *,
        process: str | None = None,
        surface: str | None = None,
        route_or_tool: str | None = None,
        code: str | None = None,
        request_id: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int | None = 50,
        offset: int = 0,
    ) -> tuple[list[ServiceEventRecord], int]:
        with self._lock:
            rows = list(self._items)
        if process:
            rows = [r for r in rows if r.process == process]
        if surface:
            rows = [r for r in rows if r.surface == surface]
        if route_or_tool:
            rows = [r for r in rows if r.route_or_tool == route_or_tool]
        if code:
            rows = [r for r in rows if r.code == code]
        if request_id:
            rows = [r for r in rows if r.request_id == request_id]
        if since is not None:
            rows = [r for r in rows if r.created_at >= since]
        if until is not None:
            rows = [r for r in rows if r.created_at <= until]
        rows.sort(key=lambda r: (r.created_at, r.id), reverse=True)
        return apply_offset_page(rows, limit=limit, offset=offset)

    def get_by_request_id(self, request_id: str) -> list[ServiceEventRecord]:
        with self._lock:
            rows = [r for r in self._items if r.request_id == request_id]
        rows.sort(key=lambda r: (r.created_at, r.id), reverse=True)
        return rows

    def summarize_since(self, since: datetime) -> dict[str, Any]:
        with self._lock:
            rows = [r for r in self._items if r.created_at >= since]
        return _summarize_records(rows)

    def purge_older_than(self, cutoff: datetime) -> int:
        with self._lock:
            before = len(self._items)
            self._items = [r for r in self._items if r.created_at >= cutoff]
            return before - len(self._items)


class SqlServiceEventStore:
    def append(self, record: ServiceEventRecord) -> None:
        with session_scope() as session:
            session.add(
                ServiceEventRow(
                    id=record.id,
                    created_at=record.created_at,
                    request_id=record.request_id,
                    process=record.process,
                    surface=record.surface,
                    route_or_tool=record.route_or_tool,
                    method=record.method,
                    status_code=record.status_code,
                    user_id=record.user_id,
                    actor_token_id=record.actor_token_id,
                    code=record.code,
                    message=record.message,
                    duration_ms=record.duration_ms,
                )
            )

    def list_events(
        self,
        *,
        process: str | None = None,
        surface: str | None = None,
        route_or_tool: str | None = None,
        code: str | None = None,
        request_id: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int | None = 50,
        offset: int = 0,
    ) -> tuple[list[ServiceEventRecord], int]:
        preds = []
        if process:
            preds.append(ServiceEventRow.process == process)
        if surface:
            preds.append(ServiceEventRow.surface == surface)
        if route_or_tool:
            preds.append(ServiceEventRow.route_or_tool == route_or_tool)
        if code:
            preds.append(ServiceEventRow.code == code)
        if request_id:
            preds.append(ServiceEventRow.request_id == request_id)
        if since is not None:
            preds.append(ServiceEventRow.created_at >= since)
        if until is not None:
            preds.append(ServiceEventRow.created_at <= until)
        with session_scope() as session:
            total = int(
                session.scalar(
                    select(func.count()).select_from(ServiceEventRow).where(*preds)
                )
                or 0
            )
            stmt = apply_sql_page(
                select(ServiceEventRow)
                .where(*preds)
                .order_by(ServiceEventRow.created_at.desc(), ServiceEventRow.id.desc()),
                limit=limit,
                offset=offset,
            )
            rows = session.scalars(stmt).all()
            return [_row_to_record(r) for r in rows], total

    def get_by_request_id(self, request_id: str) -> list[ServiceEventRecord]:
        with session_scope() as session:
            stmt = (
                select(ServiceEventRow)
                .where(ServiceEventRow.request_id == request_id)
                .order_by(ServiceEventRow.created_at.desc(), ServiceEventRow.id.desc())
            )
            return [_row_to_record(r) for r in session.scalars(stmt).all()]

    def summarize_since(self, since: datetime) -> dict[str, Any]:
        with session_scope() as session:
            top_codes_rows = session.execute(
                select(ServiceEventRow.code, func.count().label("cnt"))
                .where(ServiceEventRow.created_at >= since)
                .group_by(ServiceEventRow.code)
                .order_by(func.count().desc(), ServiceEventRow.code.asc())
                .limit(10)
            ).all()
            top_targets_rows = session.execute(
                select(
                    ServiceEventRow.process,
                    ServiceEventRow.surface,
                    ServiceEventRow.route_or_tool,
                    func.count().label("cnt"),
                    func.max(ServiceEventRow.duration_ms).label("max_ms"),
                )
                .where(ServiceEventRow.created_at >= since)
                .group_by(
                    ServiceEventRow.process,
                    ServiceEventRow.surface,
                    ServiceEventRow.route_or_tool,
                )
                .order_by(func.count().desc(), ServiceEventRow.route_or_tool.asc())
                .limit(10)
            ).all()
            by_process_rows = session.execute(
                select(ServiceEventRow.process, func.count().label("cnt"))
                .where(ServiceEventRow.created_at >= since)
                .group_by(ServiceEventRow.process)
            ).all()
            return {
                "top_codes": [
                    {"code": row.code, "count": int(row.cnt)} for row in top_codes_rows
                ],
                "top_targets": [
                    {
                        "process": row.process,
                        "surface": row.surface,
                        "target": row.route_or_tool,
                        "count": int(row.cnt),
                        "max_duration_ms": int(row.max_ms or 0),
                    }
                    for row in top_targets_rows
                ],
                "events_by_process": {
                    row.process: int(row.cnt) for row in by_process_rows
                },
            }

    def purge_older_than(self, cutoff: datetime) -> int:
        with session_scope() as session:
            result = session.execute(
                delete(ServiceEventRow).where(ServiceEventRow.created_at < cutoff)
            )
            return int(result.rowcount or 0)


def _summarize_records(rows: list[ServiceEventRecord]) -> dict[str, Any]:
    codes: dict[str, int] = {}
    targets: dict[tuple[str, str, str], list[int]] = {}
    by_process: dict[str, int] = {}
    for row in rows:
        codes[row.code] = codes.get(row.code, 0) + 1
        by_process[row.process] = by_process.get(row.process, 0) + 1
        key = (row.process, row.surface, row.route_or_tool)
        targets.setdefault(key, []).append(row.duration_ms)
    top_codes = [
        {"code": k, "count": v}
        for k, v in sorted(codes.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
    ]
    top_targets = [
        {
            "process": proc,
            "surface": surf,
            "target": tgt,
            "count": len(durs),
            "max_duration_ms": max(durs),
        }
        for (proc, surf, tgt), durs in sorted(
            targets.items(), key=lambda kv: (-len(kv[1]), kv[0][2])
        )[:10]
    ]
    return {
        "top_codes": top_codes,
        "top_targets": top_targets,
        "events_by_process": by_process,
    }


_store_lock = threading.Lock()
_store: ServiceEventStore | None = None


def get_service_event_store() -> ServiceEventStore:
    global _store
    if _store is not None:
        return _store
    with _store_lock:
        if _store is None:
            if get_settings().store_backend == "memory":
                _store = MemoryServiceEventStore()
            else:
                _store = SqlServiceEventStore()
    return _store


def reset_service_event_store() -> None:
    global _store
    with _store_lock:
        _store = None


def record_service_event(event: ServiceEventInput) -> None:
    get_service_event_store().append(
        ServiceEventRecord(
            id=f"sve_{uuid.uuid4().hex[:12]}",
            created_at=event.created_at,
            request_id=event.request_id,
            process=event.process,
            surface=event.surface,
            route_or_tool=event.route_or_tool,
            method=event.method,
            status_code=event.status_code,
            user_id=event.user_id,
            actor_token_id=event.actor_token_id,
            code=event.code,
            message=event.message,
            duration_ms=event.duration_ms,
        )
    )


def purge_expired_service_events(now: datetime | None = None) -> int:
    cutoff = (now or utc_now()) - timedelta(days=SERVICE_EVENT_RETENTION_DAYS)
    return get_service_event_store().purge_older_than(cutoff)
