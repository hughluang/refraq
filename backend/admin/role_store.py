"""Role repository ports and adapters for the Management Foundation."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Protocol

from sqlalchemy import case, func, or_, select
from sqlalchemy.exc import IntegrityError

from backend.admin.errors import RoleKeyDuplicate
from backend.admin.models import RoleRow
from backend.core.config import get_settings
from backend.core.db import session_scope
from backend.core.pagination import apply_offset_page, apply_sql_page


@dataclass
class RoleRecord:
    id: str
    key: str
    name: str
    permissions: list[str]
    locked: bool = False
    created_at: float = field(default_factory=time.time)

class RoleStore(Protocol):
    def count(self) -> int: ...
    def get_by_id(self, role_id: str) -> RoleRecord | None: ...

    def get_by_ids(self, ids: Iterable[str]) -> dict[str, RoleRecord]: ...
    def get_by_key(self, key: str) -> RoleRecord | None: ...
    def list_roles(
        self, *, q: str | None = None, limit: int | None = None, offset: int = 0
    ) -> tuple[list[RoleRecord], int]: ...

    def insert(self, record: RoleRecord) -> None: ...
    def save(self, record: RoleRecord) -> None: ...

    def delete(self, role_id: str) -> RoleRecord | None: ...


def _query_needle(q: str | None) -> str:
    return (q or "").strip()


def _role_matches_query(record: RoleRecord, needle: str) -> bool:
    if not needle:
        return True
    return needle in record.key.lower() or needle in record.name.lower()


def _role_query_sql(q: str | None):
    needle = _query_needle(q)
    if not needle:
        return None
    return or_(
        RoleRow.key.icontains(needle, autoescape=True),
        RoleRow.name.icontains(needle, autoescape=True),
    )


class MemoryRoleStore:
    def __init__(self) -> None:
        self._by_id: dict[str, RoleRecord] = {}
        self._by_key: dict[str, str] = {}
        self._lock = threading.Lock()

    def count(self) -> int:
        with self._lock:
            return len(self._by_id)

    def get_by_id(self, role_id: str) -> RoleRecord | None:
        with self._lock:
            return self._by_id.get(role_id)

    def get_by_ids(self, ids: Iterable[str]) -> dict[str, RoleRecord]:
        with self._lock:
            return {key: self._by_id[key] for key in set(ids) if key in self._by_id}

    def get_by_key(self, key: str) -> RoleRecord | None:
        with self._lock:
            role_id = self._by_key.get(key)
            if role_id is None:
                return None
            return self._by_id.get(role_id)

    def list_roles(
        self, *, q: str | None = None, limit: int | None = None, offset: int = 0
    ) -> tuple[list[RoleRecord], int]:
        needle = _query_needle(q).lower()
        with self._lock:
            items = sorted(
                (
                    record
                    for record in self._by_id.values()
                    if _role_matches_query(record, needle)
                ),
                key=lambda record: (0 if record.locked else 1, record.key, record.id),
            )
            return apply_offset_page(items, limit=limit, offset=offset)

    def insert(self, record: RoleRecord) -> None:
        with self._lock:
            if record.key in self._by_key or record.id in self._by_id:
                raise RoleKeyDuplicate()
            self._by_id[record.id] = record
            self._by_key[record.key] = record.id

    def save(self, record: RoleRecord) -> None:
        with self._lock:
            previous = self._by_id.get(record.id)
            if previous is None:
                return
            previous.name = record.name
            previous.permissions = record.permissions
            previous.locked = record.locked

    def delete(self, role_id: str) -> RoleRecord | None:
        with self._lock:
            record = self._by_id.pop(role_id, None)
            if record is None:
                return None
            self._by_key.pop(record.key, None)
            return record

class SqlRoleStore:
    def count(self) -> int:
        with session_scope() as session:
            return session.query(RoleRow).count()

    def get_by_id(self, role_id: str) -> RoleRecord | None:
        with session_scope() as session:
            row = session.get(RoleRow, role_id)
            return _row_to_role(row) if row else None

    def get_by_ids(self, ids: Iterable[str]) -> dict[str, RoleRecord]:
        keys = set(ids)
        if not keys:
            return {}
        with session_scope() as session:
            rows = session.scalars(select(RoleRow).where(RoleRow.id.in_(keys)))
            return {row.id: _row_to_role(row) for row in rows}

    def get_by_key(self, key: str) -> RoleRecord | None:
        with session_scope() as session:
            row = session.scalar(select(RoleRow).where(RoleRow.key == key))
            return _row_to_role(row) if row else None

    def list_roles(
        self, *, q: str | None = None, limit: int | None = None, offset: int = 0
    ) -> tuple[list[RoleRecord], int]:
        with session_scope() as session:
            count_stmt = select(func.count()).select_from(RoleRow)
            stmt = select(RoleRow)
            match = _role_query_sql(q)
            if match is not None:
                count_stmt = count_stmt.where(match)
                stmt = stmt.where(match)
            total = int(session.scalar(count_stmt) or 0)
            stmt = apply_sql_page(
                stmt.order_by(
                    case((RoleRow.locked.is_(True), 0), else_=1),
                    RoleRow.key,
                    RoleRow.id,
                ),
                limit=limit,
                offset=offset,
            )
            return [_row_to_role(row) for row in session.scalars(stmt).all()], total

    def insert(self, record: RoleRecord) -> None:
        try:
            with session_scope() as session:
                session.add(
                    RoleRow(
                        id=record.id,
                        key=record.key,
                        name=record.name,
                        permissions=list(record.permissions),
                        locked=record.locked,
                        created_at=record.created_at,
                    )
                )
                session.flush()
        except IntegrityError as exc:
            raise RoleKeyDuplicate() from exc

    def save(self, record: RoleRecord) -> None:
        with session_scope() as session:
            row = session.get(RoleRow, record.id)
            if row is None:
                return
            row.name = record.name
            row.permissions = list(record.permissions)
            row.locked = record.locked
            session.flush()

    def delete(self, role_id: str) -> RoleRecord | None:
        with session_scope() as session:
            row = session.get(RoleRow, role_id)
            if row is None:
                return None
            record = _row_to_role(row)
            session.delete(row)
            return record

def _row_to_role(row: object) -> RoleRecord:
    assert isinstance(row, RoleRow)
    return RoleRecord(
        id=row.id,
        key=row.key,
        name=row.name,
        permissions=list(row.permissions or []),
        locked=bool(row.locked),
        created_at=float(row.created_at),
    )

RoleStoreImpl = MemoryRoleStore

_memory_singleton: MemoryRoleStore | None = None
_memory_lock = threading.Lock()

@lru_cache
def get_role_store() -> RoleStore:
    settings = get_settings()
    if settings.store_backend == "memory":
        global _memory_singleton
        with _memory_lock:
            if _memory_singleton is None:
                _memory_singleton = MemoryRoleStore()
            return _memory_singleton
    return SqlRoleStore()

def reset_role_store() -> None:
    global _memory_singleton
    with _memory_lock:
        _memory_singleton = None
    get_role_store.cache_clear()
