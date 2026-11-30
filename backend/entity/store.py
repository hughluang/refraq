"""Business Entity store ports and adapters."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime
from functools import lru_cache
from typing import Any, Protocol

from sqlalchemy import ColumnElement, and_, exists, false, func, not_, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.core.config import get_settings
from backend.core.db import session_scope
from backend.tags.api import DomainNotFound
from backend.entity.errors import (
    EntityNotFound,
    EntityTableNameDup,
    EntityVersionIdConflict,
    EntityVersionNotFound,
)
from backend.entity.lifecycle import PUBLISHED, EntityListStatus, entity_list_status
from backend.entity.models import BusinessEntityRow, EntityVersionRow
from backend.entity.records import (
    BusinessEntityRecord,
    EntityVersionRecord,
    attribute_from_dict,
    attribute_to_stored,
)

__all__ = [
    "EntityStore",
    "MemoryEntityStore",
    "SqlEntityStore",
    "get_entity_store",
    "reset_entity_store",
]


class EntityStore(Protocol):
    def list_entities(
        self,
        *,
        q: str | None,
        statuses: frozenset[EntityListStatus] | None,
        subject_ids: frozenset[str] | None = None,
        domain_ids: frozenset[str] | None = None,
        uncategorized: bool = False,
        publish_statuses: frozenset[str] | None = None,
        sort: str = "created_desc",
        limit: int,
        offset: int,
    ) -> tuple[list[BusinessEntityRecord], int]: ...

    def list_entity_candidates(
        self,
        *,
        q: str | None,
        statuses: frozenset[EntityListStatus] | None,
        subject_ids: frozenset[str] | None = None,
        domain_ids: frozenset[str] | None = None,
        uncategorized: bool = False,
        publish_statuses: frozenset[str] | None = None,
        sort: str = "created_desc",
        match_description: bool = False,
    ) -> list[BusinessEntityRecord]: ...

    def count_by_domain(self, domain_id: str) -> int: ...

    def membership_sources(
        self, entity_ids: frozenset[str]
    ) -> dict[str, tuple[BusinessEntityRecord, EntityVersionRecord | None]]: ...

    def get_entity(self, entity_id: str) -> BusinessEntityRecord | None: ...

    def get_entity_by_table_name(
        self, table_name: str
    ) -> BusinessEntityRecord | None: ...

    def list_all_entities(self) -> list[BusinessEntityRecord]: ...

    def create_entity(
        self,
        entity: BusinessEntityRecord,
        version: EntityVersionRecord,
        *,
        after: Callable[[Session | None], None] | None = None,
    ) -> tuple[BusinessEntityRecord, EntityVersionRecord]: ...

    def save_entity(self, entity: BusinessEntityRecord) -> BusinessEntityRecord: ...

    def assign_domains(
        self,
        entity_ids: Sequence[str],
        *,
        domain_id: str | None,
        now: datetime,
        bulk: bool = False,
        after: Callable[[Session | None, list[BusinessEntityRecord]], None] | None = None,
    ) -> list[BusinessEntityRecord]: ...

    def set_title_attribute(
        self,
        entity_id: str,
        *,
        title_attribute: str | None,
        now: datetime,
        after: Callable[[Session | None, BusinessEntityRecord], None] | None = None,
    ) -> BusinessEntityRecord: ...

    def save_entity_and_version(
        self,
        entity: BusinessEntityRecord,
        version: EntityVersionRecord,
    ) -> tuple[BusinessEntityRecord, EntityVersionRecord]: ...

    def delete_entity(
        self,
        entity_id: str,
        *,
        after: Callable[[Session | None], None] | None = None,
    ) -> bool: ...

    def list_versions(
        self, entity_id: str, *, limit: int, offset: int
    ) -> tuple[list[EntityVersionRecord], int]: ...

    def list_all_versions(self, entity_id: str) -> list[EntityVersionRecord]: ...

    def get_version(self, version_id: str) -> EntityVersionRecord | None: ...

    def current_version(self, entity_id: str) -> EntityVersionRecord | None: ...

    def create_version(self, version: EntityVersionRecord) -> EntityVersionRecord: ...

    def save_version(self, version: EntityVersionRecord) -> EntityVersionRecord: ...


class MemoryEntityStore:
    def __init__(self) -> None:
        self._entities: dict[str, BusinessEntityRecord] = {}
        self._by_table_name: dict[str, str] = {}
        self._versions: dict[str, EntityVersionRecord] = {}
        self._lock = threading.Lock()

    def list_entities(
        self,
        *,
        q: str | None,
        statuses: frozenset[EntityListStatus] | None,
        subject_ids: frozenset[str] | None = None,
        domain_ids: frozenset[str] | None = None,
        uncategorized: bool = False,
        publish_statuses: frozenset[str] | None = None,
        sort: str = "created_desc",
        limit: int,
        offset: int,
    ) -> tuple[list[BusinessEntityRecord], int]:
        items = self.list_entity_candidates(
            q=q,
            statuses=statuses,
            subject_ids=subject_ids,
            domain_ids=domain_ids,
            uncategorized=uncategorized,
            publish_statuses=publish_statuses,
            sort=sort,
        )
        return items[offset : offset + limit], len(items)

    def list_entity_candidates(
        self,
        *,
        q: str | None,
        statuses: frozenset[EntityListStatus] | None,
        subject_ids: frozenset[str] | None = None,
        domain_ids: frozenset[str] | None = None,
        uncategorized: bool = False,
        publish_statuses: frozenset[str] | None = None,
        sort: str = "created_desc",
        match_description: bool = False,
    ) -> list[BusinessEntityRecord]:
        with self._lock:
            items = list(self._entities.values())
            versions = list(self._versions.values())
        if q and q.strip():
            needle = q.strip().lower()
            items = [
                item
                for item in items
                if needle in item.table_name.lower()
                or needle in item.name.lower()
                or (match_description and needle in (item.description or "").lower())
            ]
        by_entity: dict[str, list[EntityVersionRecord]] = {}
        if statuses is not None or publish_statuses is not None:
            for version in versions:
                by_entity.setdefault(version.entity_id, []).append(version)
        if statuses is not None:
            items = [
                item
                for item in items
                if entity_list_status(item, by_entity.get(item.id, [])) in statuses
            ]
        if publish_statuses is not None:
            filtered: list[BusinessEntityRecord] = []
            for item in items:
                evs = by_entity.get(item.id, [])
                latest = max(evs, key=lambda v: v.version) if evs else None
                if latest is not None and latest.publish_status in publish_statuses:
                    filtered.append(item)
            items = filtered
        if uncategorized:
            items = [item for item in items if item.domain_id is None]
        elif domain_ids is not None:
            items = [item for item in items if item.domain_id in domain_ids]
        if subject_ids is not None:
            items = [item for item in items if item.id in subject_ids]
        if sort == "updated_desc":
            items.sort(key=lambda item: (item.updated_at, item.id), reverse=True)
        elif sort == "name_asc":
            items.sort(key=lambda item: (item.name.lower(), item.id))
        else:
            items.sort(key=lambda item: (item.created_at, item.id), reverse=True)
        return items

    def count_by_domain(self, domain_id: str) -> int:
        with self._lock:
            return sum(1 for item in self._entities.values() if item.domain_id == domain_id)

    def membership_sources(
        self, entity_ids: frozenset[str]
    ) -> dict[str, tuple[BusinessEntityRecord, EntityVersionRecord | None]]:
        if not entity_ids:
            return {}
        with self._lock:
            published: dict[str, EntityVersionRecord] = {}
            for version in self._versions.values():
                if version.entity_id not in entity_ids:
                    continue
                if version.publish_status != PUBLISHED:
                    continue
                current = published.get(version.entity_id)
                if current is None or version.version > current.version:
                    published[version.entity_id] = version
            return {
                entity_id: (entity, published.get(entity_id))
                for entity_id, entity in self._entities.items()
                if entity_id in entity_ids
            }

    def get_entity(self, entity_id: str) -> BusinessEntityRecord | None:
        with self._lock:
            return self._entities.get(entity_id)

    def get_entity_by_table_name(
        self, table_name: str
    ) -> BusinessEntityRecord | None:
        with self._lock:
            entity_id = self._by_table_name.get(table_name)
            if entity_id is None:
                return None
            return self._entities.get(entity_id)

    def list_all_entities(self) -> list[BusinessEntityRecord]:
        with self._lock:
            return list(self._entities.values())

    def create_entity(
        self,
        entity: BusinessEntityRecord,
        version: EntityVersionRecord,
        *,
        after: Callable[[Session | None], None] | None = None,
    ) -> tuple[BusinessEntityRecord, EntityVersionRecord]:
        with self._lock:
            if entity.table_name in self._by_table_name:
                raise EntityTableNameDup()
            if version.id in self._versions:
                raise EntityVersionIdConflict()
            self._entities[entity.id] = entity
            self._by_table_name[entity.table_name] = entity.id
            self._versions[version.id] = version
            if after is not None:
                try:
                    after(None)
                except Exception:
                    self._entities.pop(entity.id, None)
                    if self._by_table_name.get(entity.table_name) == entity.id:
                        del self._by_table_name[entity.table_name]
                    self._versions.pop(version.id, None)
                    raise
            return entity, version

    @contextmanager
    def lock_entity(
        self, entity_id: str
    ) -> Iterator[tuple[Session | None, BusinessEntityRecord | None]]:
        with self._lock:
            yield None, self._entities.get(entity_id)

    def save_entity(self, entity: BusinessEntityRecord) -> BusinessEntityRecord:
        with self._lock:
            existing = self._entities.get(entity.id)
            if existing is None:
                raise EntityNotFound()
            self._entities[entity.id] = entity
            return entity

    def assign_domains(
        self,
        entity_ids: Sequence[str],
        *,
        domain_id: str | None,
        now: datetime,
        bulk: bool = False,
        after: Callable[[Session | None, list[BusinessEntityRecord]], None] | None = None,
    ) -> list[BusinessEntityRecord]:
        ordered_ids = list(entity_ids)
        if not ordered_ids:
            return []
        with self._lock:
            missing = [eid for eid in ordered_ids if eid not in self._entities]
            if missing:
                if bulk:
                    raise EntityNotFound(
                        subjects=[{"kind": "entity", "id": eid} for eid in missing]
                    )
                raise EntityNotFound()
            snapshots: dict[str, BusinessEntityRecord] = {}
            changed: list[BusinessEntityRecord] = []
            for eid in ordered_ids:
                current = self._entities[eid]
                if current.domain_id != domain_id:
                    snapshots[eid] = current
                    updated = _clone_entity(current)
                    updated.domain_id = domain_id
                    updated.updated_at = now
                    self._entities[eid] = updated
                    changed.append(_clone_entity(updated))
            if after is not None:
                try:
                    after(None, changed)
                except Exception:
                    self._entities.update(snapshots)
                    raise
            return [_clone_entity(self._entities[eid]) for eid in ordered_ids]

    def set_title_attribute(
        self,
        entity_id: str,
        *,
        title_attribute: str | None,
        now: datetime,
        after: Callable[[Session | None, BusinessEntityRecord], None] | None = None,
    ) -> BusinessEntityRecord:
        with self._lock:
            current = self._entities.get(entity_id)
            if current is None:
                raise EntityNotFound()
            if current.title_attribute == title_attribute:
                return _clone_entity(current)
            updated = _clone_entity(current)
            updated.title_attribute = title_attribute
            updated.updated_at = now
            self._entities[entity_id] = updated
            if after is not None:
                try:
                    after(None, _clone_entity(updated))
                except Exception:
                    self._entities[entity_id] = current
                    raise
            return _clone_entity(updated)

    def save_entity_and_version(
        self,
        entity: BusinessEntityRecord,
        version: EntityVersionRecord,
    ) -> tuple[BusinessEntityRecord, EntityVersionRecord]:
        with self._lock:
            if entity.id not in self._entities:
                raise EntityNotFound()
            if version.id not in self._versions:
                raise EntityVersionNotFound()
            self._entities[entity.id] = entity
            self._versions[version.id] = version
            return entity, version

    def delete_entity(
        self,
        entity_id: str,
        *,
        after: Callable[[Session | None], None] | None = None,
    ) -> bool:
        with self._lock:
            existing = self._entities.pop(entity_id, None)
            if existing is None:
                return False
            if self._by_table_name.get(existing.table_name) == entity_id:
                del self._by_table_name[existing.table_name]
            version_ids = [
                version_id
                for version_id, version in self._versions.items()
                if version.entity_id == entity_id
            ]
            saved_versions = {
                version_id: self._versions.pop(version_id) for version_id in version_ids
            }
            if after is not None:
                try:
                    after(None)
                except Exception:
                    self._entities[entity_id] = existing
                    self._by_table_name[existing.table_name] = entity_id
                    self._versions.update(saved_versions)
                    raise
            return True

    def list_versions(
        self, entity_id: str, *, limit: int, offset: int
    ) -> tuple[list[EntityVersionRecord], int]:
        items = self.list_all_versions(entity_id)
        return items[offset : offset + limit], len(items)

    def list_all_versions(self, entity_id: str) -> list[EntityVersionRecord]:
        with self._lock:
            items = [
                version
                for version in self._versions.values()
                if version.entity_id == entity_id
            ]
        items.sort(key=lambda item: (item.version, item.id), reverse=True)
        return items

    def get_version(self, version_id: str) -> EntityVersionRecord | None:
        with self._lock:
            return self._versions.get(version_id)

    def current_version(self, entity_id: str) -> EntityVersionRecord | None:
        items = self.list_all_versions(entity_id)
        return items[0] if items else None

    def create_version(self, version: EntityVersionRecord) -> EntityVersionRecord:
        with self._lock:
            if version.entity_id not in self._entities:
                raise EntityNotFound()
            if version.id in self._versions:
                raise EntityVersionIdConflict()
            self._versions[version.id] = version
            return version

    def save_version(self, version: EntityVersionRecord) -> EntityVersionRecord:
        with self._lock:
            if version.id not in self._versions:
                raise EntityVersionNotFound()
            self._versions[version.id] = version
            return version


def _entity_status_filter(
    statuses: frozenset[EntityListStatus],
) -> ColumnElement[bool]:
    """SQL form of entity_list_status. An empty set matches nothing."""
    if not statuses:
        return false()
    published = exists(
        select(EntityVersionRow.id).where(
            EntityVersionRow.entity_id == BusinessEntityRow.id,
            EntityVersionRow.publish_status == PUBLISHED,
        )
    )
    not_deprecated = BusinessEntityRow.deprecated_at.is_(None)
    clauses = []
    if "deprecated" in statuses:
        clauses.append(BusinessEntityRow.deprecated_at.is_not(None))
    if "serving" in statuses:
        clauses.append(and_(not_deprecated, published))
    if "not_serving" in statuses:
        clauses.append(and_(not_deprecated, not_(published)))
    return or_(*clauses)


def _restrict_entities(
    stmt,
    *,
    q,
    statuses,
    subject_ids,
    domain_ids=None,
    uncategorized=False,
    publish_statuses=None,
    match_description=False,
):
    if q and q.strip():
        needle = f"%{_escape_like_literal(q.strip())}%"
        clauses = [
            BusinessEntityRow.table_name.ilike(needle, escape="\\"),
            BusinessEntityRow.name.ilike(needle, escape="\\"),
        ]
        if match_description:
            clauses.append(BusinessEntityRow.description.ilike(needle, escape="\\"))
        stmt = stmt.where(or_(*clauses))
    if statuses is not None:
        stmt = stmt.where(_entity_status_filter(statuses))
    if uncategorized:
        stmt = stmt.where(BusinessEntityRow.domain_id.is_(None))
    elif domain_ids is not None:
        stmt = stmt.where(
            false()
            if not domain_ids
            else BusinessEntityRow.domain_id.in_(domain_ids)
        )
    if publish_statuses is not None:
        if not publish_statuses:
            stmt = stmt.where(false())
        else:
            latest_ver_num = (
                select(func.max(EntityVersionRow.version))
                .where(EntityVersionRow.entity_id == BusinessEntityRow.id)
                .correlate(BusinessEntityRow)
                .scalar_subquery()
            )
            stmt = stmt.where(
                exists(
                    select(1).where(
                        EntityVersionRow.entity_id == BusinessEntityRow.id,
                        EntityVersionRow.version == latest_ver_num,
                        EntityVersionRow.publish_status.in_(publish_statuses),
                    )
                )
            )
    if subject_ids is not None:
        stmt = stmt.where(
            false() if not subject_ids else BusinessEntityRow.id.in_(subject_ids)
        )
    return stmt


def _entity_order_by(sort: str):
    if sort == "updated_desc":
        return (BusinessEntityRow.updated_at.desc(), BusinessEntityRow.id.desc())
    if sort == "name_asc":
        return (func.lower(BusinessEntityRow.name).asc(), BusinessEntityRow.id.asc())
    return (BusinessEntityRow.created_at.desc(), BusinessEntityRow.id.desc())


class SqlEntityStore:
    def list_entities(
        self,
        *,
        q: str | None,
        statuses: frozenset[EntityListStatus] | None,
        subject_ids: frozenset[str] | None = None,
        domain_ids: frozenset[str] | None = None,
        uncategorized: bool = False,
        publish_statuses: frozenset[str] | None = None,
        sort: str = "created_desc",
        limit: int,
        offset: int,
    ) -> tuple[list[BusinessEntityRecord], int]:
        with session_scope() as session:
            stmt = _restrict_entities(
                select(BusinessEntityRow),
                q=q,
                statuses=statuses,
                subject_ids=subject_ids,
                domain_ids=domain_ids,
                uncategorized=uncategorized,
                publish_statuses=publish_statuses,
            )
            count_stmt = _restrict_entities(
                select(func.count()).select_from(BusinessEntityRow),
                q=q,
                statuses=statuses,
                subject_ids=subject_ids,
                domain_ids=domain_ids,
                uncategorized=uncategorized,
                publish_statuses=publish_statuses,
            )
            total = int(session.execute(count_stmt).scalar_one())
            rows = (
                session.execute(
                    stmt.order_by(*_entity_order_by(sort))
                    .offset(offset)
                    .limit(limit)
                )
                .scalars()
                .all()
            )
            return [_entity_from_row(row) for row in rows], total

    def list_entity_candidates(
        self,
        *,
        q: str | None,
        statuses: frozenset[EntityListStatus] | None,
        subject_ids: frozenset[str] | None = None,
        domain_ids: frozenset[str] | None = None,
        uncategorized: bool = False,
        publish_statuses: frozenset[str] | None = None,
        sort: str = "created_desc",
        match_description: bool = False,
    ) -> list[BusinessEntityRecord]:
        with session_scope() as session:
            stmt = _restrict_entities(
                select(BusinessEntityRow),
                q=q,
                statuses=statuses,
                subject_ids=subject_ids,
                domain_ids=domain_ids,
                uncategorized=uncategorized,
                publish_statuses=publish_statuses,
                match_description=match_description,
            )
            rows = (
                session.execute(stmt.order_by(*_entity_order_by(sort)))
                .scalars()
                .all()
            )
            return [_entity_from_row(row) for row in rows]

    def count_by_domain(self, domain_id: str) -> int:
        with session_scope() as session:
            return int(
                session.execute(
                    select(func.count())
                    .select_from(BusinessEntityRow)
                    .where(BusinessEntityRow.domain_id == domain_id)
                ).scalar_one()
            )

    def membership_sources(
        self, entity_ids: frozenset[str]
    ) -> dict[str, tuple[BusinessEntityRecord, EntityVersionRecord | None]]:
        if not entity_ids:
            return {}
        with session_scope() as session:
            entities = session.scalars(
                select(BusinessEntityRow).where(BusinessEntityRow.id.in_(entity_ids))
            ).all()
            versions = session.scalars(
                select(EntityVersionRow).where(
                    EntityVersionRow.entity_id.in_(entity_ids),
                    EntityVersionRow.publish_status == PUBLISHED,
                )
            ).all()
            published: dict[str, EntityVersionRecord] = {}
            for row in versions:
                version = _version_from_row(row)
                current = published.get(version.entity_id)
                if current is None or version.version > current.version:
                    published[version.entity_id] = version
            return {
                row.id: (_entity_from_row(row), published.get(row.id))
                for row in entities
            }

    def get_entity(self, entity_id: str) -> BusinessEntityRecord | None:
        with session_scope() as session:
            row = session.get(BusinessEntityRow, entity_id)
            return _entity_from_row(row) if row else None

    def get_entity_by_table_name(
        self, table_name: str
    ) -> BusinessEntityRecord | None:
        with session_scope() as session:
            row = session.execute(
                select(BusinessEntityRow).where(
                    BusinessEntityRow.table_name == table_name
                )
            ).scalar_one_or_none()
            return _entity_from_row(row) if row else None

    def list_all_entities(self) -> list[BusinessEntityRecord]:
        with session_scope() as session:
            rows = session.execute(select(BusinessEntityRow)).scalars().all()
            return [_entity_from_row(row) for row in rows]

    def create_entity(
        self,
        entity: BusinessEntityRecord,
        version: EntityVersionRecord,
        *,
        after: Callable[[Session | None], None] | None = None,
    ) -> tuple[BusinessEntityRecord, EntityVersionRecord]:
        with session_scope() as session:
            _flush_entity_rows(
                session,
                (_entity_to_row(entity), _version_to_row(version)),
            )
            if after is not None:
                after(session)
            return entity, version

    @contextmanager
    def lock_entity(
        self, entity_id: str
    ) -> Iterator[tuple[Session | None, BusinessEntityRecord | None]]:
        with session_scope() as session:
            row = session.get(BusinessEntityRow, entity_id, with_for_update=True)
            yield session, _entity_from_row(row) if row is not None else None

    def save_entity(self, entity: BusinessEntityRecord) -> BusinessEntityRecord:
        with session_scope() as session:
            row = session.get(BusinessEntityRow, entity.id)
            if row is None:
                raise EntityNotFound()
            _write_entity_row(row, entity)
            session.flush()
            return _entity_from_row(row)

    def assign_domains(
        self,
        entity_ids: Sequence[str],
        *,
        domain_id: str | None,
        now: datetime,
        bulk: bool = False,
        after: Callable[[Session | None, list[BusinessEntityRecord]], None] | None = None,
    ) -> list[BusinessEntityRecord]:
        ordered_ids = list(entity_ids)
        if not ordered_ids:
            return []
        with session_scope() as session:
            rows = (
                session.scalars(
                    select(BusinessEntityRow)
                    .where(BusinessEntityRow.id.in_(ordered_ids))
                    .order_by(BusinessEntityRow.id.asc())
                    .with_for_update()
                )
                .all()
            )
            by_id = {row.id: row for row in rows}
            missing = [eid for eid in ordered_ids if eid not in by_id]
            if missing:
                if bulk:
                    raise EntityNotFound(
                        subjects=[{"kind": "entity", "id": eid} for eid in missing]
                    )
                raise EntityNotFound()
            changed_rows: list[BusinessEntityRow] = []
            for eid in ordered_ids:
                row = by_id[eid]
                if row.domain_id != domain_id:
                    row.domain_id = domain_id
                    row.updated_at = now
                    changed_rows.append(row)
            if changed_rows:
                try:
                    session.flush()
                except IntegrityError as exc:
                    if _is_entity_domain_fk_violation(exc):
                        raise DomainNotFound() from exc
                    raise
            changed_records = [_entity_from_row(row) for row in changed_rows]
            if after is not None:
                after(session, changed_records)
            return [_entity_from_row(by_id[eid]) for eid in ordered_ids]

    def set_title_attribute(
        self,
        entity_id: str,
        *,
        title_attribute: str | None,
        now: datetime,
        after: Callable[[Session | None, BusinessEntityRecord], None] | None = None,
    ) -> BusinessEntityRecord:
        with session_scope() as session:
            row = session.scalar(
                select(BusinessEntityRow)
                .where(BusinessEntityRow.id == entity_id)
                .with_for_update()
            )
            if row is None:
                raise EntityNotFound()
            if row.title_attribute == title_attribute:
                return _entity_from_row(row)
            row.title_attribute = title_attribute
            row.updated_at = now
            session.flush()
            record = _entity_from_row(row)
            if after is not None:
                after(session, record)
            return record

    def save_entity_and_version(
        self,
        entity: BusinessEntityRecord,
        version: EntityVersionRecord,
    ) -> tuple[BusinessEntityRecord, EntityVersionRecord]:
        with session_scope() as session:
            entity_row = session.get(BusinessEntityRow, entity.id)
            if entity_row is None:
                raise EntityNotFound()
            version_row = session.get(EntityVersionRow, version.id)
            if version_row is None:
                raise EntityVersionNotFound()
            _write_entity_row(entity_row, entity)
            _write_version_row(version_row, version)
            session.flush()
            return _entity_from_row(entity_row), _version_from_row(version_row)

    def delete_entity(
        self,
        entity_id: str,
        *,
        after: Callable[[Session | None], None] | None = None,
    ) -> bool:
        with session_scope() as session:
            row = session.get(BusinessEntityRow, entity_id, with_for_update=True)
            if row is None:
                return False
            session.delete(row)
            if after is not None:
                after(session)
            session.flush()
            return True

    def list_versions(
        self, entity_id: str, *, limit: int, offset: int
    ) -> tuple[list[EntityVersionRecord], int]:
        with session_scope() as session:
            filt = EntityVersionRow.entity_id == entity_id
            total = int(
                session.execute(
                    select(func.count()).select_from(EntityVersionRow).where(filt)
                ).scalar_one()
            )
            rows = (
                session.execute(
                    select(EntityVersionRow)
                    .where(filt)
                    .order_by(EntityVersionRow.version.desc(), EntityVersionRow.id.desc())
                    .offset(offset)
                    .limit(limit)
                )
                .scalars()
                .all()
            )
            return [_version_from_row(row) for row in rows], total

    def list_all_versions(self, entity_id: str) -> list[EntityVersionRecord]:
        with session_scope() as session:
            rows = (
                session.execute(
                    select(EntityVersionRow)
                    .where(EntityVersionRow.entity_id == entity_id)
                    .order_by(EntityVersionRow.version.desc(), EntityVersionRow.id.desc())
                )
                .scalars()
                .all()
            )
            return [_version_from_row(row) for row in rows]

    def get_version(self, version_id: str) -> EntityVersionRecord | None:
        with session_scope() as session:
            row = session.get(EntityVersionRow, version_id)
            return _version_from_row(row) if row else None

    def current_version(self, entity_id: str) -> EntityVersionRecord | None:
        with session_scope() as session:
            row = session.execute(
                select(EntityVersionRow)
                .where(EntityVersionRow.entity_id == entity_id)
                .order_by(EntityVersionRow.version.desc(), EntityVersionRow.id.desc())
                .limit(1)
            ).scalar_one_or_none()
            return _version_from_row(row) if row else None

    def create_version(self, version: EntityVersionRecord) -> EntityVersionRecord:
        with session_scope() as session:
            if session.get(BusinessEntityRow, version.entity_id) is None:
                raise EntityNotFound()
            _flush_entity_rows(session, (_version_to_row(version),))
            return version

    def save_version(self, version: EntityVersionRecord) -> EntityVersionRecord:
        with session_scope() as session:
            row = session.get(EntityVersionRow, version.id)
            if row is None:
                raise EntityVersionNotFound()
            _write_version_row(row, version)
            session.flush()
            return _version_from_row(row)


def _write_entity_row(row: BusinessEntityRow, entity: BusinessEntityRecord) -> None:
    row.name = entity.name
    row.description = entity.description
    row.title_attribute = entity.title_attribute
    row.deprecated_at = entity.deprecated_at
    row.domain_id = entity.domain_id
    row.updated_at = entity.updated_at


def _write_version_row(row: EntityVersionRow, version: EntityVersionRecord) -> None:
    row.attributes = [attribute_to_stored(attr) for attr in version.attributes]
    row.materialized_attributes = list(version.materialized_attributes)
    row.publish_status = version.publish_status
    row.latest_reconcile_job_id = version.latest_reconcile_job_id
    row.dictionary_snapshots = dict(version.dictionary_snapshots)
    row.reference_snapshots = dict(version.reference_snapshots)
    row.change_log_enabled = version.change_log_enabled
    row.change_log_retention_days = version.change_log_retention_days
    row.change_log_policy = version.change_log_policy
    row.updated_at = version.updated_at


_TABLE_NAME_UNIQUE = "uq_business_entities_table_name"
_VERSION_ID_PK = "entity_versions_pkey"
_ENTITY_DOMAIN_FK = "business_entities_domain_id_fkey"


def _escape_like_literal(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _pgcode(exc: BaseException) -> str | None:
    orig = getattr(exc, "orig", None)
    if orig is None:
        return None
    code = getattr(orig, "pgcode", None) or getattr(orig, "sqlstate", None)
    return code if isinstance(code, str) and code else None


def _constraint_name(exc: BaseException) -> str | None:
    orig = getattr(exc, "orig", None)
    if orig is None:
        return None
    diag = getattr(orig, "diag", None)
    name = getattr(diag, "constraint_name", None) if diag is not None else None
    if isinstance(name, str) and name:
        return name
    name = getattr(orig, "constraint_name", None)
    return name if isinstance(name, str) and name else None


def _is_version_id_conflict(exc: BaseException) -> bool:
    """True only for the entity_versions primary key."""
    if _pgcode(exc) != "23505":
        return False
    return _constraint_name(exc) == _VERSION_ID_PK


def _is_entity_table_name_dup(exc: BaseException) -> bool:
    """True only for the business-entity table_name unique constraint."""
    if _pgcode(exc) != "23505":
        return False
    name = _constraint_name(exc)
    if name is None:
        return True
    return name == _TABLE_NAME_UNIQUE


def _is_entity_domain_fk_violation(exc: BaseException) -> bool:
    if _pgcode(exc) != "23503":
        return False
    name = _constraint_name(exc)
    return name is None or name == _ENTITY_DOMAIN_FK


def _flush_entity_rows(
    session: Session,
    rows: tuple[BusinessEntityRow | EntityVersionRow, ...],
) -> None:
    for row in rows:
        session.add(row)
    try:
        session.flush()
    except IntegrityError as exc:
        if _is_entity_table_name_dup(exc):
            raise EntityTableNameDup() from exc
        if _is_version_id_conflict(exc):
            raise EntityVersionIdConflict() from exc
        if _is_entity_domain_fk_violation(exc):
            raise DomainNotFound() from exc
        raise


def _clone_entity(record: BusinessEntityRecord) -> BusinessEntityRecord:
    return BusinessEntityRecord(
        id=record.id,
        table_name=record.table_name,
        name=record.name,
        description=record.description,
        deprecated_at=record.deprecated_at,
        created_at=record.created_at,
        updated_at=record.updated_at,
        domain_id=record.domain_id,
        title_attribute=record.title_attribute,
    )


def _entity_from_row(row: BusinessEntityRow) -> BusinessEntityRecord:
    return BusinessEntityRecord(
        id=row.id,
        table_name=row.table_name,
        name=row.name,
        description=row.description,
        deprecated_at=row.deprecated_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
        domain_id=row.domain_id,
        title_attribute=row.title_attribute,
    )


def _entity_to_row(record: BusinessEntityRecord) -> BusinessEntityRow:
    return BusinessEntityRow(
        id=record.id,
        table_name=record.table_name,
        name=record.name,
        description=record.description,
        title_attribute=record.title_attribute,
        deprecated_at=record.deprecated_at,
        domain_id=record.domain_id,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _version_from_row(row: EntityVersionRow) -> EntityVersionRecord:
    return EntityVersionRecord(
        id=row.id,
        entity_id=row.entity_id,
        version=int(row.version),
        attributes=[attribute_from_dict(item) for item in row.attributes],
        materialized_attributes=[dict(item) for item in row.materialized_attributes],
        publish_status=str(row.publish_status),
        latest_reconcile_job_id=row.latest_reconcile_job_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
        dictionary_snapshots=_snapshots_from_row(row.dictionary_snapshots),
        reference_snapshots=_snapshots_from_row(row.reference_snapshots),
        change_log_enabled=bool(row.change_log_enabled),
        change_log_retention_days=row.change_log_retention_days,
        change_log_policy=row.change_log_policy,
    )


def _version_to_row(record: EntityVersionRecord) -> EntityVersionRow:
    return EntityVersionRow(
        id=record.id,
        entity_id=record.entity_id,
        version=record.version,
        attributes=[attribute_to_stored(attr) for attr in record.attributes],
        materialized_attributes=list(record.materialized_attributes),
        publish_status=record.publish_status,
        latest_reconcile_job_id=record.latest_reconcile_job_id,
        dictionary_snapshots=dict(record.dictionary_snapshots),
        reference_snapshots=dict(record.reference_snapshots),
        change_log_enabled=record.change_log_enabled,
        change_log_retention_days=record.change_log_retention_days,
        change_log_policy=record.change_log_policy,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _snapshots_from_row(raw: dict[str, Any]) -> dict[str, Any]:
    return {str(key): dict(value) for key, value in raw.items()}


_memory_singleton: MemoryEntityStore | None = None
_memory_lock = threading.Lock()


@lru_cache
def get_entity_store() -> MemoryEntityStore | SqlEntityStore:
    settings = get_settings()
    if settings.store_backend == "memory":
        global _memory_singleton
        with _memory_lock:
            if _memory_singleton is None:
                _memory_singleton = MemoryEntityStore()
            return _memory_singleton
    return SqlEntityStore()


def reset_entity_store() -> None:
    global _memory_singleton
    with _memory_lock:
        _memory_singleton = None
    get_entity_store.cache_clear()
