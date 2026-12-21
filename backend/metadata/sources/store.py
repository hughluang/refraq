"""Source store ports/adapters (encrypted access blob on Source)."""

from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime
from functools import lru_cache
from typing import Protocol

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.core.config import get_settings
from backend.core.db import session_scope
from backend.core.pagination import apply_offset_page, apply_sql_page
from backend.metadata.errors import SourceKeyDuplicate, SourceNotFound
from backend.metadata.locators import format_source_locator
from backend.metadata.models import SourceRow


class AllVisibleSources:
    """Caller asked for every Source id.

    ``list_sources(..., visible_ids=None)`` is the historical unfiltered read.
    An empty frozenset is an empty page, not every Source.
    """


ALL_SOURCES = AllVisibleSources()

SUPPORTED_KINDS = frozenset({"database"})


@dataclass
class SourceRecord:
    id: str
    key: str
    locator_key: str
    name: str
    kind: str
    status: str
    description: str | None
    engine: str | None
    access_ciphertext: str | None = field(repr=False)
    access_updated_at: datetime | None
    created_at: datetime
    updated_at: datetime
    capture_credential_ciphertext: str | None = field(default=None, repr=False)
    capture_credential_updated_at: datetime | None = None
    capture_revision: int = 0
    snapshot_window: dict[str, str] | None = None
    capture_transport: dict[str, str] | None = field(default=None, repr=False)

    @property
    def has_access(self) -> bool:
        return bool(self.access_ciphertext)


def new_source_id() -> str:
    return f"src_{uuid.uuid4().hex[:12]}"


def ensure_source_locator(record: SourceRecord) -> SourceRecord:
    """Recompute locator_key from key/engine/kind."""
    locator = format_source_locator(
        engine=record.engine, kind=record.kind, key=record.key
    )
    if record.locator_key == locator:
        return record
    return replace(record, locator_key=locator)


class SourceStore(Protocol):
    def list_sources(
        self,
        *,
        query_text: str | None = None,
        engine: str | None = None,
        limit: int | None = None,
        offset: int = 0,
        visible_ids: frozenset[str] | AllVisibleSources | None = None,
    ) -> tuple[list[SourceRecord], int]: ...
    def get_source(self, source_id: str) -> SourceRecord | None: ...

    def get_source_by_key(self, key: str) -> SourceRecord | None: ...
    def get_source_by_locator(self, locator_key: str) -> SourceRecord | None: ...

    def create_source(self, record: SourceRecord) -> SourceRecord: ...
    def save_source(self, record: SourceRecord) -> SourceRecord: ...

    def delete_source(self, source_id: str) -> bool: ...


def _escape_like_literal(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _engine_code(engine: str | None) -> str | None:
    code = (engine or "").strip()
    return code or None


def _source_matches_engine(record: SourceRecord, engine: str | None) -> bool:
    code = _engine_code(engine)
    if code is None:
        return True
    return record.engine == code


def _allowed_ids(
    visible_ids: frozenset[str] | AllVisibleSources | None,
) -> frozenset[str] | None:
    """Ids to keep, or None when the id predicate is absent.

    ``None`` and ``ALL_SOURCES`` both omit the predicate. Only an explicit
    frozenset, including an empty one, restricts ids.
    """
    if visible_ids is None or isinstance(visible_ids, AllVisibleSources):
        return None
    return visible_ids


def source_matches_query(record: SourceRecord, query_text: str | None) -> bool:
    needle = (query_text or "").strip().lower()
    if not needle:
        return True
    locator = (record.locator_key or "").lower()
    return (
        needle in record.key.lower()
        or needle in record.name.lower()
        or needle in locator
    )


def _source_query_sql_filters(query_text: str | None) -> list:
    needle = (query_text or "").strip()
    if not needle:
        return []
    pattern = f"%{_escape_like_literal(needle)}%"
    return [
        or_(
            SourceRow.key.ilike(pattern, escape="\\"),
            SourceRow.name.ilike(pattern, escape="\\"),
            SourceRow.locator_key.ilike(pattern, escape="\\"),
        )
    ]


class MemorySourceStore:
    def __init__(self) -> None:
        self.mirror_setup = {}
        self.mirror_cas = {}
        self.mirror_ca_bindings = {}
        self.capture_bindings: dict[str, dict] = {}
        self.capture_operations: dict[str, dict] = {}
        self.capture_lock = threading.RLock()
        self._sources: dict[str, SourceRecord] = {}
        self._by_key: dict[str, str] = {}
        self._by_locator: dict[str, str] = {}
        self._lock = threading.Lock()

    def list_sources(
        self,
        *,
        query_text: str | None = None,
        engine: str | None = None,
        limit: int | None = None,
        offset: int = 0,
        visible_ids: frozenset[str] | AllVisibleSources | None = None,
    ) -> tuple[list[SourceRecord], int]:
        allowed = _allowed_ids(visible_ids)
        if allowed is not None and not allowed:
            return [], 0
        with self._lock:
            items = sorted(
                (
                    r
                    for r in self._sources.values()
                    if source_matches_query(r, query_text)
                    and _source_matches_engine(r, engine)
                    and (allowed is None or r.id in allowed)
                ),
                key=lambda r: (r.key, r.id),
            )
            return apply_offset_page(items, limit=limit, offset=offset)

    def get_source(self, source_id: str) -> SourceRecord | None:
        with self._lock:
            return self._sources.get(source_id)

    def get_source_by_key(self, key: str) -> SourceRecord | None:
        with self._lock:
            source_id = self._by_key.get(key)
            return self._sources.get(source_id) if source_id else None

    def get_source_by_locator(self, locator_key: str) -> SourceRecord | None:
        with self._lock:
            source_id = self._by_locator.get(locator_key)
            return self._sources.get(source_id) if source_id else None

    def create_source(self, record: SourceRecord) -> SourceRecord:
        record = ensure_source_locator(record)
        with self._lock:
            if record.key in self._by_key:
                raise SourceKeyDuplicate()
            if record.locator_key in self._by_locator:
                raise SourceKeyDuplicate()
            self._sources[record.id] = record
            self._by_key[record.key] = record.id
            self._by_locator[record.locator_key] = record.id
            return record

    def save_source(self, record: SourceRecord) -> SourceRecord:
        record = ensure_source_locator(record)
        with self._lock:
            existing = self._sources.get(record.id)
            if existing is None:
                raise SourceNotFound()
            if existing.key != record.key:
                if record.key in self._by_key and self._by_key[record.key] != record.id:
                    raise SourceKeyDuplicate()
                del self._by_key[existing.key]
                self._by_key[record.key] = record.id
            if existing.locator_key != record.locator_key:
                if (
                    record.locator_key in self._by_locator
                    and self._by_locator[record.locator_key] != record.id
                ):
                    raise SourceKeyDuplicate()
                del self._by_locator[existing.locator_key]
                self._by_locator[record.locator_key] = record.id
            self._sources[record.id] = record
            return record

    def delete_source(self, source_id: str) -> bool:
        with self.capture_lock, self._lock:
            existing = self._sources.pop(source_id, None)
            if existing is None:
                return False
            self.mirror_setup.pop(source_id, None)
            self.mirror_ca_bindings.pop(source_id, None)
            if self._by_key.get(existing.key) == source_id:
                del self._by_key[existing.key]
            if self._by_locator.get(existing.locator_key) == source_id:
                del self._by_locator[existing.locator_key]
            return True


class SqlSourceStore:
    def list_sources(
        self,
        *,
        query_text: str | None = None,
        engine: str | None = None,
        limit: int | None = None,
        offset: int = 0,
        visible_ids: frozenset[str] | AllVisibleSources | None = None,
    ) -> tuple[list[SourceRecord], int]:
        allowed = _allowed_ids(visible_ids)
        if allowed is not None and not allowed:
            return [], 0
        with session_scope() as session:
            filters = _source_query_sql_filters(query_text)
            code = _engine_code(engine)
            if code is not None:
                filters.append(SourceRow.engine == code)
            if allowed is not None:
                filters.append(SourceRow.id.in_(allowed))
            count_stmt = select(func.count()).select_from(SourceRow)
            if filters:
                count_stmt = count_stmt.where(*filters)
            total = int(session.scalar(count_stmt) or 0)
            list_stmt = select(SourceRow).order_by(SourceRow.key, SourceRow.id)
            if filters:
                list_stmt = list_stmt.where(*filters)
            stmt = apply_sql_page(list_stmt, limit=limit, offset=offset)
            return [_row_to_source(r) for r in session.scalars(stmt).all()], total

    def get_source(self, source_id: str) -> SourceRecord | None:
        with session_scope() as session:
            row = session.get(SourceRow, source_id)
            return _row_to_source(row) if row else None

    def get_source_for_update(
        self, session: Session, source_id: str
    ) -> SourceRecord | None:
        row = session.scalars(
            select(SourceRow).where(SourceRow.id == source_id).with_for_update()
        ).first()
        return _row_to_source(row) if row else None

    def get_source_by_key(self, key: str) -> SourceRecord | None:
        with session_scope() as session:
            row = session.scalars(select(SourceRow).where(SourceRow.key == key)).first()
            return _row_to_source(row) if row else None

    def get_source_by_locator(self, locator_key: str) -> SourceRecord | None:
        with session_scope() as session:
            row = session.scalars(
                select(SourceRow).where(SourceRow.locator_key == locator_key)
            ).first()
            return _row_to_source(row) if row else None

    def create_source(self, record: SourceRecord) -> SourceRecord:
        with session_scope() as session:
            return self.create_source_on(session, record)

    def create_source_on(self, session: Session, record: SourceRecord) -> SourceRecord:
        record = ensure_source_locator(record)
        row = SourceRow(
            id=record.id,
            key=record.key,
            locator_key=record.locator_key,
            name=record.name,
            kind=record.kind,
            status=record.status,
            description=record.description,
            engine=record.engine,
            access_ciphertext=record.access_ciphertext,
            access_updated_at=record.access_updated_at,
            capture_credential_ciphertext=record.capture_credential_ciphertext,
            capture_credential_updated_at=record.capture_credential_updated_at,
            capture_revision=record.capture_revision,
            snapshot_window=record.snapshot_window,
            capture_transport=record.capture_transport,
            created_at=record.created_at,
            updated_at=record.updated_at,
        )
        session.add(row)
        try:
            session.flush()
        except IntegrityError as exc:
            raise SourceKeyDuplicate() from exc
        return _row_to_source(row)

    def save_source(self, record: SourceRecord) -> SourceRecord:
        with session_scope() as session:
            return self.save_source_on(session, record)

    def save_source_on(self, session: Session, record: SourceRecord) -> SourceRecord:
        record = ensure_source_locator(record)
        row = session.get(SourceRow, record.id)
        if row is None:
            raise SourceNotFound()
        row.key = record.key
        row.locator_key = record.locator_key
        row.name = record.name
        row.kind = record.kind
        row.status = record.status
        row.description = record.description
        row.engine = record.engine
        row.access_ciphertext = record.access_ciphertext
        row.access_updated_at = record.access_updated_at
        row.capture_credential_ciphertext = record.capture_credential_ciphertext
        row.capture_credential_updated_at = record.capture_credential_updated_at
        row.capture_revision = record.capture_revision
        row.snapshot_window = record.snapshot_window
        row.capture_transport = record.capture_transport
        row.updated_at = record.updated_at
        try:
            session.flush()
        except IntegrityError as exc:
            raise SourceKeyDuplicate() from exc
        return _row_to_source(row)

    def delete_source(self, source_id: str) -> bool:
        with session_scope() as session:
            return self.delete_source_on(session, source_id)

    def delete_source_on(self, session: Session, source_id: str) -> bool:
        row = session.get(SourceRow, source_id)
        if row is None:
            return False
        session.delete(row)
        session.flush()
        return True


def _row_to_source(row: object) -> SourceRecord:
    assert isinstance(row, SourceRow)
    return SourceRecord(
        id=row.id,
        key=row.key,
        locator_key=row.locator_key,
        name=row.name,
        kind=row.kind,
        status=row.status,
        description=row.description,
        engine=row.engine,
        access_ciphertext=row.access_ciphertext,
        access_updated_at=row.access_updated_at,
        capture_credential_ciphertext=row.capture_credential_ciphertext,
        capture_credential_updated_at=row.capture_credential_updated_at,
        capture_revision=row.capture_revision,
        snapshot_window=row.snapshot_window,
        capture_transport=row.capture_transport,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


_memory_singleton: MemorySourceStore | None = None
_memory_lock = threading.Lock()


@lru_cache
def get_source_store() -> MemorySourceStore | SqlSourceStore:
    settings = get_settings()
    if settings.store_backend == "memory":
        global _memory_singleton
        with _memory_lock:
            if _memory_singleton is None:
                _memory_singleton = MemorySourceStore()
            return _memory_singleton
    return SqlSourceStore()


def reset_source_store() -> None:
    global _memory_singleton
    with _memory_lock:
        _memory_singleton = None
    get_source_store.cache_clear()
