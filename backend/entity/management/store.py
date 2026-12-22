"""Entity Membership persistence."""

from __future__ import annotations

import threading
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from functools import lru_cache

from sqlalchemy import delete, select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.core.config import get_settings
from backend.core.db import session_scope
from backend.entity.errors import EntityMembershipDuplicate
from backend.entity.management.models import EntityMembershipRow
from backend.entity.management.records import MembershipRecord


def _subject_key(record: MembershipRecord) -> tuple[str, str, str]:
    return (record.entity_id, record.subject_type, record.subject_id)


def _row_to_record(row: EntityMembershipRow) -> MembershipRecord:
    return MembershipRecord(
        id=row.id,
        entity_id=row.entity_id,
        subject_type=row.subject_type,
        subject_id=row.subject_id,
        definition=bool(row.definition),
        access_policy=bool(row.access_policy),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


class MemoryEntityMembershipStore:
    def __init__(self) -> None:
        self._by_id: dict[str, MembershipRecord] = {}
        self._by_subject: dict[tuple[str, str, str], str] = {}
        self._lock = threading.Lock()

    def list_all(self) -> list[MembershipRecord]:
        with self._lock:
            return list(self._by_id.values())

    def list_for_entity(self, entity_id: str) -> list[MembershipRecord]:
        with self._lock:
            return [row for row in self._by_id.values() if row.entity_id == entity_id]

    def list_for_subjects(
        self, subjects: Sequence[tuple[str, str]]
    ) -> list[MembershipRecord]:
        wanted = set(subjects)
        with self._lock:
            return [
                row
                for row in self._by_id.values()
                if (row.subject_type, row.subject_id) in wanted
            ]

    def get(self, membership_id: str) -> MembershipRecord | None:
        with self._lock:
            return self._by_id.get(membership_id)

    def insert(self, record: MembershipRecord) -> MembershipRecord:
        return self.insert_on(None, record)

    def insert_on(
        self, session: Session | None, record: MembershipRecord
    ) -> MembershipRecord:
        del session
        key = _subject_key(record)
        with self._lock:
            if key in self._by_subject or record.id in self._by_id:
                raise EntityMembershipDuplicate()
            self._by_id[record.id] = record
            self._by_subject[key] = record.id
            return record

    def update_capabilities(
        self,
        membership_id: str,
        *,
        definition: bool,
        access_policy: bool,
        updated_at: datetime,
    ) -> MembershipRecord | None:
        with self._lock:
            current = self._by_id.get(membership_id)
            if current is None:
                return None
            updated = replace(
                current,
                definition=definition,
                access_policy=access_policy,
                updated_at=updated_at,
            )
            self._by_id[membership_id] = updated
            return updated

    def delete(self, membership_id: str) -> bool:
        with self._lock:
            current = self._by_id.pop(membership_id, None)
            if current is None:
                return False
            self._by_subject.pop(_subject_key(current), None)
            return True

    def delete_for_entity(self, entity_id: str) -> None:
        self.delete_for_entity_on(None, entity_id)

    def delete_for_entity_on(self, session: Session | None, entity_id: str) -> None:
        del session
        with self._lock:
            doomed = [
                record for record in self._by_id.values() if record.entity_id == entity_id
            ]
            for record in doomed:
                self._by_id.pop(record.id, None)
                self._by_subject.pop(_subject_key(record), None)


class SqlEntityMembershipStore:
    def list_all(self) -> list[MembershipRecord]:
        with session_scope() as session:
            rows = session.scalars(select(EntityMembershipRow)).all()
            return [_row_to_record(row) for row in rows]

    def list_for_entity(self, entity_id: str) -> list[MembershipRecord]:
        with session_scope() as session:
            rows = session.scalars(
                select(EntityMembershipRow).where(
                    EntityMembershipRow.entity_id == entity_id
                )
            ).all()
            return [_row_to_record(row) for row in rows]

    def list_for_subjects(
        self, subjects: Sequence[tuple[str, str]]
    ) -> list[MembershipRecord]:
        if not subjects:
            return []
        with session_scope() as session:
            rows = session.scalars(
                select(EntityMembershipRow).where(
                    tuple_(
                        EntityMembershipRow.subject_type, EntityMembershipRow.subject_id
                    ).in_(subjects)
                )
            )
            return [_row_to_record(row) for row in rows]

    def get(self, membership_id: str) -> MembershipRecord | None:
        with session_scope() as session:
            row = session.get(EntityMembershipRow, membership_id)
            return None if row is None else _row_to_record(row)

    def insert(self, record: MembershipRecord) -> MembershipRecord:
        with session_scope() as session:
            return self.insert_on(session, record)

    def insert_on(
        self, session: Session | None, record: MembershipRecord
    ) -> MembershipRecord:
        if session is None:
            raise RuntimeError("SQL membership insert requires a session")
        self._reject_duplicate(session, record)
        row = EntityMembershipRow(
            id=record.id,
            entity_id=record.entity_id,
            subject_type=record.subject_type,
            subject_id=record.subject_id,
            definition=record.definition,
            access_policy=record.access_policy,
            created_at=record.created_at,
            updated_at=record.updated_at,
        )
        session.add(row)
        try:
            session.flush()
        except IntegrityError as exc:
            raise EntityMembershipDuplicate() from exc
        return _row_to_record(row)

    def update_capabilities(
        self,
        membership_id: str,
        *,
        definition: bool,
        access_policy: bool,
        updated_at: datetime,
    ) -> MembershipRecord | None:
        with session_scope() as session:
            row = session.get(EntityMembershipRow, membership_id)
            if row is None:
                return None
            row.definition = definition
            row.access_policy = access_policy
            row.updated_at = updated_at
            session.flush()
            return _row_to_record(row)

    def delete(self, membership_id: str) -> bool:
        with session_scope() as session:
            row = session.get(EntityMembershipRow, membership_id)
            if row is None:
                return False
            session.delete(row)
            session.flush()
            return True

    def delete_for_entity(self, entity_id: str) -> None:
        with session_scope() as session:
            self.delete_for_entity_on(session, entity_id)

    def delete_for_entity_on(self, session: Session | None, entity_id: str) -> None:
        if session is None:
            raise RuntimeError("SQL membership delete requires a session")
        session.execute(
            delete(EntityMembershipRow).where(EntityMembershipRow.entity_id == entity_id)
        )
        session.flush()

    def _reject_duplicate(self, session: Session, record: MembershipRecord) -> None:
        existing = session.scalar(
            select(EntityMembershipRow.id).where(
                EntityMembershipRow.entity_id == record.entity_id,
                EntityMembershipRow.subject_type == record.subject_type,
                EntityMembershipRow.subject_id == record.subject_id,
            )
        )
        if existing is not None or session.get(EntityMembershipRow, record.id) is not None:
            raise EntityMembershipDuplicate()


_memory_singleton: MemoryEntityMembershipStore | None = None
_memory_lock = threading.Lock()


@lru_cache
def get_entity_membership_store() -> MemoryEntityMembershipStore | SqlEntityMembershipStore:
    settings = get_settings()
    if settings.store_backend == "memory":
        global _memory_singleton
        with _memory_lock:
            if _memory_singleton is None:
                _memory_singleton = MemoryEntityMembershipStore()
            return _memory_singleton
    return SqlEntityMembershipStore()


def reset_entity_membership_store() -> None:
    global _memory_singleton
    with _memory_lock:
        _memory_singleton = None
    get_entity_membership_store.cache_clear()
