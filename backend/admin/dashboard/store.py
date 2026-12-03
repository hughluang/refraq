"""Persistence store for per-User Console home dashboard layouts."""

from __future__ import annotations

import copy
import threading
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from typing import Any, Protocol

from backend.admin.models import UserDashboardLayoutRow
from backend.core.config import get_settings
from backend.core.db import session_scope
from backend.core.time import utc_now

SCHEMA_VERSION = 1


@dataclass(frozen=True, slots=True)
class DashboardLayoutRecord:
    user_id: str
    schema_version: int
    items: list[dict[str, Any]]
    updated_at: datetime


class DashboardStore(Protocol):
    def get(self, user_id: str) -> DashboardLayoutRecord | None: ...

    def upsert(
        self, user_id: str, *, schema_version: int, items: list[dict[str, Any]]
    ) -> DashboardLayoutRecord: ...

    def delete(self, user_id: str) -> bool: ...


class MemoryDashboardStore:
    def __init__(self) -> None:
        self._by_user: dict[str, DashboardLayoutRecord] = {}
        self._lock = threading.Lock()

    def get(self, user_id: str) -> DashboardLayoutRecord | None:
        with self._lock:
            rec = self._by_user.get(user_id)
            return copy.deepcopy(rec) if rec is not None else None

    def upsert(
        self, user_id: str, *, schema_version: int, items: list[dict[str, Any]]
    ) -> DashboardLayoutRecord:
        now = utc_now()
        rec = DashboardLayoutRecord(
            user_id=user_id,
            schema_version=schema_version,
            items=copy.deepcopy(items),
            updated_at=now,
        )
        with self._lock:
            self._by_user[user_id] = rec
            return copy.deepcopy(rec)

    def delete(self, user_id: str) -> bool:
        with self._lock:
            return self._by_user.pop(user_id, None) is not None


class SqlDashboardStore:
    def get(self, user_id: str) -> DashboardLayoutRecord | None:
        with session_scope() as session:
            row = session.get(UserDashboardLayoutRow, user_id)
            if row is None:
                return None
            return DashboardLayoutRecord(
                user_id=row.user_id,
                schema_version=row.schema_version,
                items=copy.deepcopy(list(row.items or [])),
                updated_at=row.updated_at,
            )

    def upsert(
        self, user_id: str, *, schema_version: int, items: list[dict[str, Any]]
    ) -> DashboardLayoutRecord:
        now = utc_now()
        with session_scope() as session:
            row = session.get(UserDashboardLayoutRow, user_id)
            if row is None:
                row = UserDashboardLayoutRow(
                    user_id=user_id,
                    schema_version=schema_version,
                    items=copy.deepcopy(items),
                    updated_at=now,
                )
                session.add(row)
            else:
                row.schema_version = schema_version
                row.items = copy.deepcopy(items)
                row.updated_at = now
            session.flush()
            return DashboardLayoutRecord(
                user_id=row.user_id,
                schema_version=row.schema_version,
                items=copy.deepcopy(list(row.items or [])),
                updated_at=row.updated_at,
            )

    def delete(self, user_id: str) -> bool:
        with session_scope() as session:
            row = session.get(UserDashboardLayoutRow, user_id)
            if row is None:
                return False
            session.delete(row)
            session.flush()
            return True


_memory: MemoryDashboardStore | None = None
_lock = threading.Lock()


@lru_cache
def get_dashboard_store() -> DashboardStore:
    if get_settings().store_backend == "memory":
        global _memory
        with _lock:
            if _memory is None:
                _memory = MemoryDashboardStore()
            return _memory
    return SqlDashboardStore()


def reset_dashboard_store() -> None:
    global _memory
    with _lock:
        _memory = None
    get_dashboard_store.cache_clear()
