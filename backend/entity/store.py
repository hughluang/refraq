"""Business Entity store ports and adapters."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from typing import Any, Protocol

from sqlalchemy import ColumnElement, and_, case, exists, false, func, not_, or_, select, true, update
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.core.config import get_settings
from backend.core.db import session_scope
from backend.domains.api import DomainNotFound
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
    "EntityReferenceAttr",
    "EntityStore",
    "MemoryEntityStore",
    "SqlEntityStore",
    "get_entity_store",
    "reset_entity_store",
]


@dataclass(frozen=True, slots=True)
class EntityReferenceAttr:
    entity_id: str
    attribute_name: str
    attribute_display_name: str | None
    target_entity_id: str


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

    def count_by_domain(
        self, domain_id: str, *, session: Session | None = None
    ) -> int: ...

    def count_by_domain_grouped(
        self, *, entity_ids: Sequence[str] | None = None
    ) -> tuple[dict[str, int], int]: ...

    def facet_summary(
        self, *, entity_ids: Sequence[str] | None = None
    ) -> tuple[int, dict[str, int], dict[str, int]]: ...

    def list_entity_ids(self) -> list[str]: ...

    def list_current_reference_attrs(
        self,
        *,
        entity_ids: Sequence[str] | None = None,
        target_entity_ids: Sequence[str] | None = None,
    ) -> list[EntityReferenceAttr]: ...

    def membership_sources(
        self, entity_ids: frozenset[str]
    ) -> dict[str, tuple[BusinessEntityRecord, EntityVersionRecord | None]]: ...

    def serving_head_ids(self, entity_ids: frozenset[str]) -> dict[str, str]: ...

    def get_entity(self, entity_id: str) -> BusinessEntityRecord | None: ...

    def get_entities(
        self, entity_ids: Sequence[str]
    ) -> dict[str, BusinessEntityRecord]: ...

    def get_entity_by_table_name(
        self, table_name: str
    ) -> BusinessEntityRecord | None: ...

    def get_entity_ids_by_table_names(
        self, table_names: Sequence[str]
    ) -> dict[str, str]: ...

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

    def reassign_domain(
        self,
        *,
        source_domain_id: str,
        target_domain_id: str | None,
        now: datetime,
        session: Session | None = None,
    ) -> int: ...

    def set_title_attribute(
        self,
        entity_id: str,
        *,
        title_attribute: str | None,
        now: datetime,
        after: Callable[[Session | None, BusinessEntityRecord], None] | None = None,
        session: Session | None = None,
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

    def versions_for(
        self, entity_ids: Sequence[str]
    ) -> dict[str, list[EntityVersionRecord]]: ...

    def get_version(self, version_id: str) -> EntityVersionRecord | None: ...

    def get_versions(
        self, version_ids: Sequence[str]
    ) -> dict[str, EntityVersionRecord]: ...

    def current_version(self, entity_id: str) -> EntityVersionRecord | None: ...

    def current_versions(
        self, entity_ids: Sequence[str]
    ) -> dict[str, EntityVersionRecord]: ...

    def create_version(self, version: EntityVersionRecord) -> EntityVersionRecord: ...

    def save_version(
        self, version: EntityVersionRecord, *, session: Session | None = None
    ) -> EntityVersionRecord: ...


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

    def count_by_domain(
        self, domain_id: str, *, session: Session | None = None
    ) -> int:
        with self._lock:
            return sum(1 for item in self._entities.values() if item.domain_id == domain_id)

    def count_by_domain_grouped(
        self, *, entity_ids: Sequence[str] | None = None
    ) -> tuple[dict[str, int], int]:
        if entity_ids is not None and not entity_ids:
            return {}, 0
        allowed = set(entity_ids) if entity_ids is not None else None
        by_domain: dict[str, int] = {}
        uncategorized = 0
        with self._lock:
            for item in self._entities.values():
                if allowed is not None and item.id not in allowed:
                    continue
                if item.domain_id is None:
                    uncategorized += 1
                else:
                    by_domain[item.domain_id] = by_domain.get(item.domain_id, 0) + 1
        return by_domain, uncategorized

    def facet_summary(
        self, *, entity_ids: Sequence[str] | None = None
    ) -> tuple[int, dict[str, int], dict[str, int]]:
        by_status = {"not_serving": 0, "serving": 0, "deprecated": 0}
        by_publish_status = {"unpublished": 0, "publishing": 0, "published": 0}
        if entity_ids is not None and not entity_ids:
            return 0, by_status, by_publish_status
        allowed = set(entity_ids) if entity_ids is not None else None
        with self._lock:
            entities = [
                item
                for item in self._entities.values()
                if allowed is None or item.id in allowed
            ]
            versions_by_entity: dict[str, list[EntityVersionRecord]] = {}
            for version in self._versions.values():
                if allowed is not None and version.entity_id not in allowed:
                    continue
                versions_by_entity.setdefault(version.entity_id, []).append(version)
        for entity in entities:
            versions = versions_by_entity.get(entity.id, [])
            st = entity_list_status(entity, versions)
            by_status[st] = by_status.get(st, 0) + 1
            if versions:
                current = max(versions, key=lambda item: (item.version, item.id))
                by_publish_status[current.publish_status] = (
                    by_publish_status.get(current.publish_status, 0) + 1
                )
        return len(entities), by_status, by_publish_status

    def list_entity_ids(self) -> list[str]:
        with self._lock:
            return list(self._entities.keys())

    def list_current_reference_attrs(
        self,
        *,
        entity_ids: Sequence[str] | None = None,
        target_entity_ids: Sequence[str] | None = None,
    ) -> list[EntityReferenceAttr]:
        if entity_ids is not None and not entity_ids:
            return []
        if target_entity_ids is not None and not target_entity_ids:
            return []
        eid_set = set(entity_ids) if entity_ids is not None else None
        tid_set = set(target_entity_ids) if target_entity_ids is not None else None
        with self._lock:
            latest: dict[str, EntityVersionRecord] = {}
            for version in self._versions.values():
                if eid_set is not None and version.entity_id not in eid_set:
                    continue
                prev = latest.get(version.entity_id)
                if prev is None or (version.version, version.id) > (
                    prev.version,
                    prev.id,
                ):
                    latest[version.entity_id] = version
        found: list[EntityReferenceAttr] = []
        for eid, version in latest.items():
            for attr in version.attributes:
                if attr.type != "reference" or not attr.target_entity_id:
                    continue
                if tid_set is not None and attr.target_entity_id not in tid_set:
                    continue
                found.append(
                    EntityReferenceAttr(
                        entity_id=eid,
                        attribute_name=attr.name,
                        attribute_display_name=attr.display_name,
                        target_entity_id=attr.target_entity_id,
                    )
                )
        found.sort(key=lambda item: (item.entity_id, item.attribute_name))
        return found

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

    def serving_head_ids(self, entity_ids: frozenset[str]) -> dict[str, str]:
        if not entity_ids:
            return {}
        with self._lock:
            published: dict[str, EntityVersionRecord] = {}
            for version in self._versions.values():
                if version.entity_id not in entity_ids:
                    continue
                if version.publish_status != PUBLISHED:
                    continue
                entity = self._entities.get(version.entity_id)
                if entity is None or entity.deprecated_at is not None:
                    continue
                current = published.get(version.entity_id)
                if current is None or version.version > current.version:
                    published[version.entity_id] = version
            return {entity_id: version.id for entity_id, version in published.items()}

    def get_entity(self, entity_id: str) -> BusinessEntityRecord | None:
        with self._lock:
            return self._entities.get(entity_id)

    def get_entities(
        self, entity_ids: Sequence[str]
    ) -> dict[str, BusinessEntityRecord]:
        ids = list(dict.fromkeys(entity_ids))
        if not ids:
            return {}
        with self._lock:
            return {
                entity_id: self._entities[entity_id]
                for entity_id in ids
                if entity_id in self._entities
            }

    def get_entity_by_table_name(
        self, table_name: str
    ) -> BusinessEntityRecord | None:
        with self._lock:
            entity_id = self._by_table_name.get(table_name)
            if entity_id is None:
                return None
            return self._entities.get(entity_id)

    def get_entity_ids_by_table_names(
        self, table_names: Sequence[str]
    ) -> dict[str, str]:
        with self._lock:
            return {
                name: self._by_table_name[name]
                for name in table_names
                if name in self._by_table_name
            }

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

    def reassign_domain(
        self,
        *,
        source_domain_id: str,
        target_domain_id: str | None,
        now: datetime,
        session: Session | None = None,
    ) -> int:
        with self._lock:
            moved = 0
            for item in self._entities.values():
                if item.domain_id == source_domain_id:
                    item.domain_id = target_domain_id
                    item.updated_at = now
                    moved += 1
            return moved

    def set_title_attribute(
        self,
        entity_id: str,
        *,
        title_attribute: str | None,
        now: datetime,
        after: Callable[[Session | None, BusinessEntityRecord], None] | None = None,
        session: Session | None = None,
    ) -> BusinessEntityRecord:
        del session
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

    def versions_for(
        self, entity_ids: Sequence[str]
    ) -> dict[str, list[EntityVersionRecord]]:
        wanted = set(entity_ids)
        if not wanted:
            return {}
        grouped: dict[str, list[EntityVersionRecord]] = {eid: [] for eid in wanted}
        with self._lock:
            for version in self._versions.values():
                if version.entity_id in wanted:
                    grouped[version.entity_id].append(version)
        for items in grouped.values():
            items.sort(key=lambda item: (item.version, item.id), reverse=True)
        return grouped

    def get_version(self, version_id: str) -> EntityVersionRecord | None:
        with self._lock:
            return self._versions.get(version_id)

    def get_versions(
        self, version_ids: Sequence[str]
    ) -> dict[str, EntityVersionRecord]:
        ids = list(dict.fromkeys(version_ids))
        if not ids:
            return {}
        with self._lock:
            return {
                version_id: self._versions[version_id]
                for version_id in ids
                if version_id in self._versions
            }

    def current_version(self, entity_id: str) -> EntityVersionRecord | None:
        items = self.list_all_versions(entity_id)
        return items[0] if items else None

    def current_versions(
        self, entity_ids: Sequence[str]
    ) -> dict[str, EntityVersionRecord]:
        wanted = set(entity_ids)
        if not wanted:
            return {}
        best: dict[str, EntityVersionRecord] = {}
        with self._lock:
            for version in self._versions.values():
                if version.entity_id not in wanted:
                    continue
                prev = best.get(version.entity_id)
                if prev is None or (version.version, version.id) > (
                    prev.version,
                    prev.id,
                ):
                    best[version.entity_id] = version
        return best

    def create_version(self, version: EntityVersionRecord) -> EntityVersionRecord:
        with self._lock:
            if version.entity_id not in self._entities:
                raise EntityNotFound()
            if version.id in self._versions:
                raise EntityVersionIdConflict()
            self._versions[version.id] = version
            return version

    def save_version(
        self, version: EntityVersionRecord, *, session: Session | None = None
    ) -> EntityVersionRecord:
        del session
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

    def count_by_domain(
        self, domain_id: str, *, session: Session | None = None
    ) -> int:
        def _run(sess: Session) -> int:
            return int(
                sess.execute(
                    select(func.count())
                    .select_from(BusinessEntityRow)
                    .where(BusinessEntityRow.domain_id == domain_id)
                ).scalar_one()
            )

        if session is not None:
            return _run(session)
        with session_scope() as own_session:
            return _run(own_session)

    def count_by_domain_grouped(
        self, *, entity_ids: Sequence[str] | None = None
    ) -> tuple[dict[str, int], int]:
        if entity_ids is not None and not entity_ids:
            return {}, 0
        by_domain: dict[str, int] = {}
        uncategorized = 0
        with session_scope() as session:
            stmt = select(BusinessEntityRow.domain_id, func.count()).group_by(
                BusinessEntityRow.domain_id
            )
            if entity_ids is not None:
                stmt = stmt.where(BusinessEntityRow.id.in_(entity_ids))
            rows = session.execute(stmt).all()
        for domain_id, cnt in rows:
            if domain_id is None:
                uncategorized += int(cnt)
            else:
                by_domain[str(domain_id)] = int(cnt)
        return by_domain, uncategorized

    def facet_summary(
        self, *, entity_ids: Sequence[str] | None = None
    ) -> tuple[int, dict[str, int], dict[str, int]]:
        by_status = {"not_serving": 0, "serving": 0, "deprecated": 0}
        by_publish_status = {"unpublished": 0, "publishing": 0, "published": 0}
        if entity_ids is not None and not entity_ids:
            return 0, by_status, by_publish_status
        has_published = exists(
            select(1).where(
                EntityVersionRow.entity_id == BusinessEntityRow.id,
                EntityVersionRow.publish_status == PUBLISHED,
            )
        )
        status_expr = case(
            (BusinessEntityRow.deprecated_at.is_not(None), "deprecated"),
            (has_published, "serving"),
            else_="not_serving",
        )
        latest_ver = (
            select(
                EntityVersionRow.entity_id.label("entity_id"),
                EntityVersionRow.publish_status.label("publish_status"),
            )
            .distinct(EntityVersionRow.entity_id)
            .order_by(
                EntityVersionRow.entity_id,
                EntityVersionRow.version.desc(),
                EntityVersionRow.id.desc(),
            )
        )
        if entity_ids is not None:
            latest_ver = latest_ver.where(EntityVersionRow.entity_id.in_(entity_ids))
        latest_sub = latest_ver.subquery()
        with session_scope() as session:
            status_stmt = select(status_expr, func.count()).select_from(
                BusinessEntityRow
            )
            if entity_ids is not None:
                status_stmt = status_stmt.where(BusinessEntityRow.id.in_(entity_ids))
            status_rows = session.execute(status_stmt.group_by(status_expr)).all()
            pub_rows = session.execute(
                select(latest_sub.c.publish_status, func.count()).group_by(
                    latest_sub.c.publish_status
                )
            ).all()
        total = 0
        for st, cnt in status_rows:
            c = int(cnt)
            total += c
            if st in by_status:
                by_status[st] = c
        for ps, cnt in pub_rows:
            if ps in by_publish_status:
                by_publish_status[ps] = int(cnt)
        return total, by_status, by_publish_status

    def list_entity_ids(self) -> list[str]:
        with session_scope() as session:
            return list(session.scalars(select(BusinessEntityRow.id)).all())

    def list_current_reference_attrs(
        self,
        *,
        entity_ids: Sequence[str] | None = None,
        target_entity_ids: Sequence[str] | None = None,
    ) -> list[EntityReferenceAttr]:
        if entity_ids is not None and not entity_ids:
            return []
        if target_entity_ids is not None and not target_entity_ids:
            return []
        latest_sub = (
            select(
                EntityVersionRow.entity_id.label("entity_id"),
                EntityVersionRow.attributes.label("attributes"),
            )
            .distinct(EntityVersionRow.entity_id)
            .order_by(
                EntityVersionRow.entity_id,
                EntityVersionRow.version.desc(),
                EntityVersionRow.id.desc(),
            )
        )
        if entity_ids is not None:
            latest_sub = latest_sub.where(EntityVersionRow.entity_id.in_(entity_ids))
        latest_cte = latest_sub.cte("latest_entity_versions")
        elem = func.jsonb_array_elements(latest_cte.c.attributes).table_valued("value")
        attr_name_expr = func.jsonb_extract_path_text(elem.c.value, "name")
        attr_display_expr = func.jsonb_extract_path_text(elem.c.value, "display_name")
        attr_type_expr = func.jsonb_extract_path_text(elem.c.value, "type")
        target_id_expr = func.coalesce(
            func.jsonb_extract_path_text(elem.c.value, "config", "target_entity_id"),
            func.jsonb_extract_path_text(elem.c.value, "target_entity_id"),
        )
        stmt = (
            select(
                latest_cte.c.entity_id,
                attr_name_expr.label("attribute_name"),
                attr_display_expr.label("attribute_display_name"),
                target_id_expr.label("target_entity_id"),
            )
            .select_from(latest_cte.join(elem, true()))
            .where(attr_type_expr == "reference")
            .where(target_id_expr.is_not(None))
            .where(target_id_expr != "")
        )
        if target_entity_ids is not None:
            stmt = stmt.where(target_id_expr.in_(target_entity_ids))
        stmt = stmt.order_by(
            latest_cte.c.entity_id,
            attr_name_expr,
        )
        with session_scope() as session:
            rows = session.execute(stmt).all()
        return [
            EntityReferenceAttr(
                entity_id=str(row.entity_id),
                attribute_name=str(row.attribute_name),
                attribute_display_name=(
                    str(row.attribute_display_name)
                    if row.attribute_display_name is not None
                    else None
                ),
                target_entity_id=str(row.target_entity_id),
            )
            for row in rows
        ]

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
                select(EntityVersionRow)
                .where(
                    EntityVersionRow.entity_id.in_(entity_ids),
                    EntityVersionRow.publish_status == PUBLISHED,
                )
                .distinct(EntityVersionRow.entity_id)
                .order_by(
                    EntityVersionRow.entity_id,
                    EntityVersionRow.version.desc(),
                    EntityVersionRow.id.desc(),
                )
            ).all()
            published = {row.entity_id: _version_from_row(row) for row in versions}
            return {
                row.id: (_entity_from_row(row), published.get(row.id))
                for row in entities
            }

    def serving_head_ids(self, entity_ids: frozenset[str]) -> dict[str, str]:
        if not entity_ids:
            return {}
        with session_scope() as session:
            rows = session.execute(
                select(EntityVersionRow.entity_id, EntityVersionRow.id)
                .join(
                    BusinessEntityRow,
                    BusinessEntityRow.id == EntityVersionRow.entity_id,
                )
                .where(
                    EntityVersionRow.entity_id.in_(entity_ids),
                    BusinessEntityRow.deprecated_at.is_(None),
                    EntityVersionRow.publish_status == PUBLISHED,
                )
                .distinct(EntityVersionRow.entity_id)
                .order_by(
                    EntityVersionRow.entity_id,
                    EntityVersionRow.version.desc(),
                    EntityVersionRow.id.desc(),
                )
            ).all()
            return {str(entity_id): str(version_id) for entity_id, version_id in rows}

    def get_entity(self, entity_id: str) -> BusinessEntityRecord | None:
        with session_scope() as session:
            row = session.get(BusinessEntityRow, entity_id)
            return _entity_from_row(row) if row else None

    def get_entities(
        self, entity_ids: Sequence[str]
    ) -> dict[str, BusinessEntityRecord]:
        ids = list(dict.fromkeys(entity_ids))
        if not ids:
            return {}
        with session_scope() as session:
            rows = (
                session.execute(
                    select(BusinessEntityRow).where(BusinessEntityRow.id.in_(ids))
                )
                .scalars()
                .all()
            )
            return {row.id: _entity_from_row(row) for row in rows}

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

    def get_entity_ids_by_table_names(
        self, table_names: Sequence[str]
    ) -> dict[str, str]:
        names = list(dict.fromkeys(table_names))
        if not names:
            return {}
        with session_scope() as session:
            rows = session.execute(
                select(BusinessEntityRow.table_name, BusinessEntityRow.id).where(
                    BusinessEntityRow.table_name.in_(names)
                )
            ).all()
            return {str(table_name): str(entity_id) for table_name, entity_id in rows}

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

    def reassign_domain(
        self,
        *,
        source_domain_id: str,
        target_domain_id: str | None,
        now: datetime,
        session: Session | None = None,
    ) -> int:
        def _run(sess: Session) -> int:
            stmt = (
                update(BusinessEntityRow)
                .where(BusinessEntityRow.domain_id == source_domain_id)
                .values(domain_id=target_domain_id, updated_at=now)
            )
            try:
                res = sess.execute(stmt)
                sess.flush()
            except IntegrityError as exc:
                if _is_entity_domain_fk_violation(exc):
                    raise DomainNotFound() from exc
                raise
            return int(res.rowcount or 0)

        if session is not None:
            return _run(session)
        with session_scope() as own_session:
            return _run(own_session)

    def set_title_attribute(
        self,
        entity_id: str,
        *,
        title_attribute: str | None,
        now: datetime,
        after: Callable[[Session | None, BusinessEntityRecord], None] | None = None,
        session: Session | None = None,
    ) -> BusinessEntityRecord:
        def _run(sess: Session) -> BusinessEntityRecord:
            row = sess.scalar(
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
            sess.flush()
            record = _entity_from_row(row)
            if after is not None:
                after(sess, record)
            return record

        if session is not None:
            return _run(session)
        with session_scope() as own_session:
            return _run(own_session)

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

    def versions_for(
        self, entity_ids: Sequence[str]
    ) -> dict[str, list[EntityVersionRecord]]:
        ids = list(dict.fromkeys(entity_ids))
        if not ids:
            return {}
        grouped: dict[str, list[EntityVersionRecord]] = {eid: [] for eid in ids}
        with session_scope() as session:
            rows = (
                session.execute(
                    select(EntityVersionRow)
                    .where(EntityVersionRow.entity_id.in_(ids))
                    .order_by(
                        EntityVersionRow.entity_id,
                        EntityVersionRow.version.desc(),
                        EntityVersionRow.id.desc(),
                    )
                )
                .scalars()
                .all()
            )
            for row in rows:
                grouped[row.entity_id].append(_version_from_row(row))
        return grouped

    def get_version(self, version_id: str) -> EntityVersionRecord | None:
        with session_scope() as session:
            row = session.get(EntityVersionRow, version_id)
            return _version_from_row(row) if row else None

    def get_versions(
        self, version_ids: Sequence[str]
    ) -> dict[str, EntityVersionRecord]:
        ids = list(dict.fromkeys(version_ids))
        if not ids:
            return {}
        with session_scope() as session:
            rows = (
                session.execute(
                    select(EntityVersionRow).where(EntityVersionRow.id.in_(ids))
                )
                .scalars()
                .all()
            )
            return {row.id: _version_from_row(row) for row in rows}

    def current_version(self, entity_id: str) -> EntityVersionRecord | None:
        with session_scope() as session:
            row = session.execute(
                select(EntityVersionRow)
                .where(EntityVersionRow.entity_id == entity_id)
                .order_by(EntityVersionRow.version.desc(), EntityVersionRow.id.desc())
                .limit(1)
            ).scalar_one_or_none()
            return _version_from_row(row) if row else None

    def current_versions(
        self, entity_ids: Sequence[str]
    ) -> dict[str, EntityVersionRecord]:
        ids = list(dict.fromkeys(entity_ids))
        if not ids:
            return {}
        with session_scope() as session:
            rows = (
                session.execute(
                    select(EntityVersionRow)
                    .ext(distinct_on(EntityVersionRow.entity_id))
                    .where(EntityVersionRow.entity_id.in_(ids))
                    .order_by(
                        EntityVersionRow.entity_id,
                        EntityVersionRow.version.desc(),
                        EntityVersionRow.id.desc(),
                    )
                )
                .scalars()
                .all()
            )
            return {row.entity_id: _version_from_row(row) for row in rows}

    def create_version(self, version: EntityVersionRecord) -> EntityVersionRecord:
        with session_scope() as session:
            if session.get(BusinessEntityRow, version.entity_id) is None:
                raise EntityNotFound()
            _flush_entity_rows(session, (_version_to_row(version),))
            return version

    def save_version(
        self, version: EntityVersionRecord, *, session: Session | None = None
    ) -> EntityVersionRecord:
        def _run(sess: Session) -> EntityVersionRecord:
            row = sess.get(EntityVersionRow, version.id)
            if row is None:
                raise EntityVersionNotFound()
            _write_version_row(row, version)
            sess.flush()
            return _version_from_row(row)

        if session is not None:
            return _run(session)
        with session_scope() as own_session:
            return _run(own_session)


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
