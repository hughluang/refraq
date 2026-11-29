"""Business Domain store ports and adapters."""

from __future__ import annotations

import threading
from collections.abc import Callable
from functools import lru_cache
from typing import Protocol

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.core.config import get_settings
from backend.core.db import session_scope
from backend.tags.errors import (
    DomainCycleInvalid,
    DomainDepthExceeded,
    DomainInUse,
    DomainNameConflict,
    DomainNotFound,
    DomainParentNotFound,
)
from backend.tags.models import DomainRow
from backend.tags.records import DomainRecord

__all__ = [
    "DOMAIN_MAX_DEPTH",
    "DomainStore",
    "MemoryDomainStore",
    "SqlDomainStore",
    "get_domain_store",
    "reset_domain_store",
]

DOMAIN_MAX_DEPTH = 3


def _row_to_record(row: DomainRow) -> DomainRecord:
    return DomainRecord(
        id=row.id,
        name=row.name,
        name_key=row.name_key,
        description=row.description,
        parent_id=row.parent_id,
        sort_order=row.sort_order,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _subtree_height(
    children_by_parent: dict[str | None, list[DomainRecord]], node_id: str
) -> int:
    children = children_by_parent.get(node_id, [])
    if not children:
        return 1
    return 1 + max(_subtree_height(children_by_parent, child.id) for child in children)


def _depth_of(by_id: dict[str, DomainRecord], domain_id: str | None) -> int:
    depth = 0
    cursor = domain_id
    visited: set[str] = set()
    while cursor is not None:
        if cursor in visited:
            raise DomainCycleInvalid()
        visited.add(cursor)
        node = by_id.get(cursor)
        if node is None:
            raise DomainParentNotFound()
        depth += 1
        cursor = node.parent_id
    return depth


def _validate_parent_and_depth(
    all_records: list[DomainRecord],
    *,
    domain_id: str | None,
    parent_id: str | None,
) -> None:
    if parent_id is None:
        return
    by_id = {rec.id: rec for rec in all_records}
    if domain_id is not None and parent_id == domain_id:
        raise DomainCycleInvalid()
    if parent_id not in by_id:
        raise DomainParentNotFound()

    # Check cycle when moving existing domain.
    if domain_id is not None:
        cursor: str | None = parent_id
        visited: set[str] = set()
        while cursor is not None:
            if cursor == domain_id:
                raise DomainCycleInvalid()
            if cursor in visited:
                break
            visited.add(cursor)
            node = by_id.get(cursor)
            cursor = node.parent_id if node else None

    parent_depth = _depth_of(by_id, parent_id)
    if domain_id is None:
        if parent_depth + 1 > DOMAIN_MAX_DEPTH:
            raise DomainDepthExceeded()
        return

    children_by_parent: dict[str | None, list[DomainRecord]] = {}
    for rec in all_records:
        children_by_parent.setdefault(rec.parent_id, []).append(rec)
    height = _subtree_height(children_by_parent, domain_id)
    if parent_depth + height > DOMAIN_MAX_DEPTH:
        raise DomainDepthExceeded()


def _sibling_conflict(
    all_records: list[DomainRecord],
    *,
    exclude_id: str | None,
    parent_id: str | None,
    name_key: str,
) -> bool:
    for rec in all_records:
        if exclude_id is not None and rec.id == exclude_id:
            continue
        if rec.parent_id == parent_id and rec.name_key == name_key:
            return True
    return False


class DomainStore(Protocol):
    def list_all(self) -> list[DomainRecord]: ...

    def get(self, domain_id: str) -> DomainRecord | None: ...

    def create(self, record: DomainRecord) -> DomainRecord: ...

    def update(
        self, domain_id: str, apply: Callable[[DomainRecord], DomainRecord]
    ) -> DomainRecord: ...

    def delete(
        self, domain_id: str, *, usage_counts: Callable[[str], tuple[int, int]]
    ) -> None: ...


class MemoryDomainStore:
    def __init__(self) -> None:
        self._rows: dict[str, DomainRecord] = {}
        self._lock = threading.Lock()

    def list_all(self) -> list[DomainRecord]:
        with self._lock:
            items = list(self._rows.values())
        items.sort(key=lambda r: (r.sort_order, r.name_key, r.id))
        return items

    def get(self, domain_id: str) -> DomainRecord | None:
        with self._lock:
            return self._rows.get(domain_id)

    def create(self, record: DomainRecord) -> DomainRecord:
        with self._lock:
            all_records = list(self._rows.values())
            _validate_parent_and_depth(
                all_records, domain_id=None, parent_id=record.parent_id
            )
            if _sibling_conflict(
                all_records,
                exclude_id=None,
                parent_id=record.parent_id,
                name_key=record.name_key,
            ):
                raise DomainNameConflict()
            self._rows[record.id] = record
            return record

    def update(
        self, domain_id: str, apply: Callable[[DomainRecord], DomainRecord]
    ) -> DomainRecord:
        with self._lock:
            current = self._rows.get(domain_id)
            if current is None:
                raise DomainNotFound()
            patched = apply(current)
            all_records = list(self._rows.values())
            if patched.parent_id != current.parent_id:
                _validate_parent_and_depth(
                    all_records, domain_id=domain_id, parent_id=patched.parent_id
                )
            if (
                patched.parent_id != current.parent_id
                or patched.name_key != current.name_key
            ):
                if _sibling_conflict(
                    all_records,
                    exclude_id=domain_id,
                    parent_id=patched.parent_id,
                    name_key=patched.name_key,
                ):
                    raise DomainNameConflict()
            self._rows[domain_id] = patched
            return patched

    def delete(
        self, domain_id: str, *, usage_counts: Callable[[str], tuple[int, int]]
    ) -> None:
        with self._lock:
            if domain_id not in self._rows:
                raise DomainNotFound()
            child_count = sum(
                1 for r in self._rows.values() if r.parent_id == domain_id
            )
            entity_count, channel_count = usage_counts(domain_id)
            if child_count or entity_count or channel_count:
                raise DomainInUse(child_count, entity_count, channel_count)
            self._rows.pop(domain_id, None)


class SqlDomainStore:
    def list_all(self) -> list[DomainRecord]:
        with session_scope() as session:
            rows = (
                session.execute(
                    select(DomainRow).order_by(
                        DomainRow.sort_order.asc(),
                        DomainRow.name_key.asc(),
                        DomainRow.id.asc(),
                    )
                )
                .scalars()
                .all()
            )
            return [_row_to_record(r) for r in rows]

    def get(self, domain_id: str) -> DomainRecord | None:
        with session_scope() as session:
            row = session.get(DomainRow, domain_id)
            return _row_to_record(row) if row is not None else None

    def create(self, record: DomainRecord) -> DomainRecord:
        with session_scope() as session:
            all_records = [
                _row_to_record(r)
                for r in session.execute(select(DomainRow)).scalars().all()
            ]
            _validate_parent_and_depth(
                all_records, domain_id=None, parent_id=record.parent_id
            )
            if _sibling_conflict(
                all_records,
                exclude_id=None,
                parent_id=record.parent_id,
                name_key=record.name_key,
            ):
                raise DomainNameConflict()
            row = DomainRow(
                id=record.id,
                name=record.name,
                name_key=record.name_key,
                description=record.description,
                parent_id=record.parent_id,
                sort_order=record.sort_order,
                created_at=record.created_at,
                updated_at=record.updated_at,
            )
            session.add(row)
            try:
                session.flush()
            except IntegrityError as exc:
                raise DomainNameConflict() from exc
            return _row_to_record(row)

    def update(
        self, domain_id: str, apply: Callable[[DomainRecord], DomainRecord]
    ) -> DomainRecord:
        with session_scope() as session:
            row = session.get(DomainRow, domain_id, with_for_update=True)
            if row is None:
                raise DomainNotFound()
            current = _row_to_record(row)
            patched = apply(current)
            all_records = [
                _row_to_record(r)
                for r in session.execute(select(DomainRow)).scalars().all()
            ]
            if patched.parent_id != current.parent_id:
                _validate_parent_and_depth(
                    all_records, domain_id=domain_id, parent_id=patched.parent_id
                )
            if (
                patched.parent_id != current.parent_id
                or patched.name_key != current.name_key
            ):
                if _sibling_conflict(
                    all_records,
                    exclude_id=domain_id,
                    parent_id=patched.parent_id,
                    name_key=patched.name_key,
                ):
                    raise DomainNameConflict()
            row.name = patched.name
            row.name_key = patched.name_key
            row.description = patched.description
            row.parent_id = patched.parent_id
            row.sort_order = patched.sort_order
            row.updated_at = patched.updated_at
            try:
                session.flush()
            except IntegrityError as exc:
                raise DomainNameConflict() from exc
            return _row_to_record(row)

    def delete(
        self, domain_id: str, *, usage_counts: Callable[[str], tuple[int, int]]
    ) -> None:
        with session_scope() as session:
            row = session.get(DomainRow, domain_id, with_for_update=True)
            if row is None:
                raise DomainNotFound()
            child_count = int(
                session.execute(
                    select(func.count())
                    .select_from(DomainRow)
                    .where(DomainRow.parent_id == domain_id)
                ).scalar_one()
            )
            entity_count, channel_count = usage_counts(domain_id)
            if child_count or entity_count or channel_count:
                raise DomainInUse(child_count, entity_count, channel_count)
            session.delete(row)
            session.flush()


_memory_domain_singleton: MemoryDomainStore | None = None
_memory_domain_lock = threading.Lock()


@lru_cache
def get_domain_store() -> DomainStore:
    settings = get_settings()
    if settings.store_backend == "memory":
        global _memory_domain_singleton
        with _memory_domain_lock:
            if _memory_domain_singleton is None:
                _memory_domain_singleton = MemoryDomainStore()
            return _memory_domain_singleton
    return SqlDomainStore()


def reset_domain_store() -> None:
    global _memory_domain_singleton
    with _memory_domain_lock:
        _memory_domain_singleton = None
    get_domain_store.cache_clear()
