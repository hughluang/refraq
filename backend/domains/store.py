"""Business Domain store ports and adapters."""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import datetime
from functools import lru_cache
from typing import Protocol

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.core.config import get_settings
from backend.core.db import session_scope
from backend.core.time import utc_now
from backend.domains.errors import (
    DomainCycleInvalid,
    DomainDepthExceeded,
    DomainInUse,
    DomainNameConflict,
    DomainNotFound,
    DomainOrderInvalid,
    DomainParentNotFound,
    DomainTransferInvalid,
)
from backend.domains.models import DomainRow
from backend.domains.records import DomainRecord

__all__ = [
    "DOMAIN_MAX_DEPTH",
    "DomainStore",
    "MemoryDomainStore",
    "SqlDomainStore",
    "get_domain_store",
    "reset_domain_store",
]

DOMAIN_MAX_DEPTH = 64

_TOPOLOGY_LOCK_KEY = "domains:topology"
_UQ_PARENT_NAME_KEY = "uq_domains_parent_name_key"
_FK_PARENT_ID = "domains_parent_id_fkey"
_FK_ON_DELETE = frozenset(
    {
        "domains_parent_id_fkey",
        "business_entities_domain_id_fkey",
        "channels_domain_id_fkey",
    }
)


def _acquire_topology_lock(session: Session) -> None:
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": _TOPOLOGY_LOCK_KEY},
    )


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


def _raise_mapped_write_integrity(exc: IntegrityError) -> None:
    pgcode = _pgcode(exc)
    constraint = _constraint_name(exc)
    if pgcode == "23505" and constraint == _UQ_PARENT_NAME_KEY:
        raise DomainNameConflict() from exc
    if pgcode == "23503" and constraint == _FK_PARENT_ID:
        raise DomainParentNotFound() from exc
    raise exc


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
    max_height = 1
    stack: list[tuple[str, int]] = [(node_id, 1)]
    visited: set[str] = set()
    while stack:
        current_id, height = stack.pop()
        if current_id in visited:
            continue
        visited.add(current_id)
        if height > max_height:
            max_height = height
        for child in children_by_parent.get(current_id, []):
            stack.append((child.id, height + 1))
    return max_height


def _next_sibling_sort_order(
    all_records: list[DomainRecord],
    *,
    parent_id: str | None,
    exclude_id: str | None = None,
) -> int:
    sibling_orders = [
        rec.sort_order
        for rec in all_records
        if rec.parent_id == parent_id and (exclude_id is None or rec.id != exclude_id)
    ]
    return max(sibling_orders) + 1 if sibling_orders else 0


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

    def reorder(
        self, *, parent_id: str | None, ordered_ids: list[str]
    ) -> list[DomainRecord]: ...

    def transfer(
        self,
        source_domain_id: str,
        *,
        target_domain_id: str | None,
        move_subdomains: bool,
        move_entities: bool,
        move_channels: bool,
        delete_source: bool,
        reassign_entities: Callable[[str, str | None, datetime, Session | None], int],
        reassign_channels: Callable[[str, str | None, datetime, Session | None], int],
        usage_counts: Callable[[str, Session | None], tuple[int, int]],
        on_committed: Callable[[Session | None, int, int, int, bool], None]
        | None = None,
    ) -> tuple[int, int, int, bool]: ...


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
            sort_order = _next_sibling_sort_order(
                all_records, parent_id=record.parent_id
            )
            stored = DomainRecord(
                id=record.id,
                name=record.name,
                name_key=record.name_key,
                description=record.description,
                parent_id=record.parent_id,
                sort_order=sort_order,
                created_at=record.created_at,
                updated_at=record.updated_at,
            )
            self._rows[stored.id] = stored
            return stored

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
                next_order = _next_sibling_sort_order(
                    all_records, parent_id=patched.parent_id, exclude_id=domain_id
                )
                patched = DomainRecord(
                    id=patched.id,
                    name=patched.name,
                    name_key=patched.name_key,
                    description=patched.description,
                    parent_id=patched.parent_id,
                    sort_order=next_order,
                    created_at=patched.created_at,
                    updated_at=patched.updated_at,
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

    def reorder(
        self, *, parent_id: str | None, ordered_ids: list[str]
    ) -> list[DomainRecord]:
        with self._lock:
            if parent_id is not None and parent_id not in self._rows:
                raise DomainParentNotFound()
            current_children = [
                r for r in self._rows.values() if r.parent_id == parent_id
            ]
            current_ids = {r.id for r in current_children}
            if len(ordered_ids) != len(current_children) or set(ordered_ids) != current_ids:
                raise DomainOrderInvalid()
            now = utc_now()
            result: list[DomainRecord] = []
            for idx, dom_id in enumerate(ordered_ids):
                rec = self._rows[dom_id]
                if rec.sort_order != idx:
                    rec = DomainRecord(
                        id=rec.id,
                        name=rec.name,
                        name_key=rec.name_key,
                        description=rec.description,
                        parent_id=rec.parent_id,
                        sort_order=idx,
                        created_at=rec.created_at,
                        updated_at=now,
                    )
                    self._rows[dom_id] = rec
                result.append(rec)
            return result

    def transfer(
        self,
        source_domain_id: str,
        *,
        target_domain_id: str | None,
        move_subdomains: bool,
        move_entities: bool,
        move_channels: bool,
        delete_source: bool,
        reassign_entities: Callable[[str, str | None, datetime, Session | None], int],
        reassign_channels: Callable[[str, str | None, datetime, Session | None], int],
        usage_counts: Callable[[str, Session | None], tuple[int, int]],
        on_committed: Callable[[Session | None, int, int, int, bool], None]
        | None = None,
    ) -> tuple[int, int, int, bool]:
        if not (move_subdomains or move_entities or move_channels or delete_source):
            raise DomainTransferInvalid()
        with self._lock:
            if source_domain_id not in self._rows:
                raise DomainNotFound()
            if target_domain_id is not None:
                if target_domain_id == source_domain_id:
                    raise DomainCycleInvalid()
                if target_domain_id not in self._rows:
                    raise DomainNotFound()

            all_records = list(self._rows.values())
            by_id = {rec.id: rec for rec in all_records}
            direct_children = sorted(
                (r for r in all_records if r.parent_id == source_domain_id),
                key=lambda r: (r.sort_order, r.name_key, r.id),
            )

            if move_subdomains and direct_children:
                if target_domain_id is not None:
                    cursor: str | None = target_domain_id
                    visited: set[str] = set()
                    while cursor is not None:
                        if cursor == source_domain_id:
                            raise DomainCycleInvalid()
                        if cursor in visited:
                            break
                        visited.add(cursor)
                        node = by_id.get(cursor)
                        cursor = node.parent_id if node else None
                    children_by_parent: dict[str | None, list[DomainRecord]] = {}
                    for rec in all_records:
                        children_by_parent.setdefault(rec.parent_id, []).append(rec)
                    target_depth = _depth_of(by_id, target_domain_id)
                    for child in direct_children:
                        if (
                            target_depth + _subtree_height(children_by_parent, child.id)
                            > DOMAIN_MAX_DEPTH
                        ):
                            raise DomainDepthExceeded()

                target_child_keys = {
                    r.name_key for r in all_records if r.parent_id == target_domain_id
                }
                conflicts = sorted(
                    child.name
                    for child in direct_children
                    if child.name_key in target_child_keys
                )
                if conflicts:
                    raise DomainNameConflict(conflicting_names=conflicts)

            if delete_source:
                rem_children = 0 if move_subdomains else len(direct_children)
                cur_ent, cur_chn = usage_counts(source_domain_id, None)
                rem_ent = 0 if move_entities else cur_ent
                rem_chn = 0 if move_channels else cur_chn
                if rem_children or rem_ent or rem_chn:
                    raise DomainInUse(rem_children, rem_ent, rem_chn)

            now = utc_now()
            moved_subdomains = 0
            if move_subdomains and direct_children:
                next_order = _next_sibling_sort_order(
                    all_records, parent_id=target_domain_id
                )
                for idx, child in enumerate(direct_children):
                    self._rows[child.id] = DomainRecord(
                        id=child.id,
                        name=child.name,
                        name_key=child.name_key,
                        description=child.description,
                        parent_id=target_domain_id,
                        sort_order=next_order + idx,
                        created_at=child.created_at,
                        updated_at=now,
                    )
                moved_subdomains = len(direct_children)

            moved_entities = (
                reassign_entities(source_domain_id, target_domain_id, now, None)
                if move_entities
                else 0
            )
            moved_channels = (
                reassign_channels(source_domain_id, target_domain_id, now, None)
                if move_channels
                else 0
            )

            deleted = False
            if delete_source:
                self._rows.pop(source_domain_id, None)
                deleted = True

        if on_committed is not None:
            on_committed(
                None, moved_subdomains, moved_entities, moved_channels, deleted
            )
        return moved_subdomains, moved_entities, moved_channels, deleted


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
            _acquire_topology_lock(session)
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
            sort_order = _next_sibling_sort_order(
                all_records, parent_id=record.parent_id
            )
            row = DomainRow(
                id=record.id,
                name=record.name,
                name_key=record.name_key,
                description=record.description,
                parent_id=record.parent_id,
                sort_order=sort_order,
                created_at=record.created_at,
                updated_at=record.updated_at,
            )
            session.add(row)
            try:
                session.flush()
            except IntegrityError as exc:
                _raise_mapped_write_integrity(exc)
            return _row_to_record(row)

    def update(
        self, domain_id: str, apply: Callable[[DomainRecord], DomainRecord]
    ) -> DomainRecord:
        with session_scope() as session:
            _acquire_topology_lock(session)
            row = session.get(DomainRow, domain_id, with_for_update=True)
            if row is None:
                raise DomainNotFound()
            current = _row_to_record(row)
            patched = apply(current)
            all_records = [
                _row_to_record(r)
                for r in session.execute(select(DomainRow)).scalars().all()
            ]
            sort_order = patched.sort_order
            if patched.parent_id != current.parent_id:
                _validate_parent_and_depth(
                    all_records, domain_id=domain_id, parent_id=patched.parent_id
                )
                sort_order = _next_sibling_sort_order(
                    all_records, parent_id=patched.parent_id, exclude_id=domain_id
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
            row.sort_order = sort_order
            row.updated_at = patched.updated_at
            try:
                session.flush()
            except IntegrityError as exc:
                _raise_mapped_write_integrity(exc)
            return _row_to_record(row)

    def delete(
        self, domain_id: str, *, usage_counts: Callable[[str], tuple[int, int]]
    ) -> None:
        with session_scope() as session:
            _acquire_topology_lock(session)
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
            try:
                session.flush()
            except IntegrityError as exc:
                if (
                    _pgcode(exc) == "23503"
                    and _constraint_name(exc) in _FK_ON_DELETE
                ):
                    child_count = int(
                        session.execute(
                            select(func.count())
                            .select_from(DomainRow)
                            .where(DomainRow.parent_id == domain_id)
                        ).scalar_one()
                    )
                    entity_count, channel_count = usage_counts(domain_id)
                    raise DomainInUse(child_count, entity_count, channel_count) from exc
                raise

    def reorder(
        self, *, parent_id: str | None, ordered_ids: list[str]
    ) -> list[DomainRecord]:
        with session_scope() as session:
            _acquire_topology_lock(session)
            if parent_id is not None and session.get(DomainRow, parent_id) is None:
                raise DomainParentNotFound()
            children = (
                session.execute(
                    select(DomainRow)
                    .where(DomainRow.parent_id == parent_id)
                    .with_for_update()
                )
                .scalars()
                .all()
            )
            by_id = {row.id: row for row in children}
            if len(ordered_ids) != len(children) or set(ordered_ids) != set(by_id):
                raise DomainOrderInvalid()
            now = utc_now()
            for idx, dom_id in enumerate(ordered_ids):
                row = by_id[dom_id]
                if row.sort_order != idx:
                    row.sort_order = idx
                    row.updated_at = now
            session.flush()
            return [_row_to_record(by_id[dom_id]) for dom_id in ordered_ids]

    def transfer(
        self,
        source_domain_id: str,
        *,
        target_domain_id: str | None,
        move_subdomains: bool,
        move_entities: bool,
        move_channels: bool,
        delete_source: bool,
        reassign_entities: Callable[[str, str | None, datetime, Session | None], int],
        reassign_channels: Callable[[str, str | None, datetime, Session | None], int],
        usage_counts: Callable[[str, Session | None], tuple[int, int]],
        on_committed: Callable[[Session | None, int, int, int, bool], None]
        | None = None,
    ) -> tuple[int, int, int, bool]:
        if not (move_subdomains or move_entities or move_channels or delete_source):
            raise DomainTransferInvalid()
        with session_scope() as session:
            _acquire_topology_lock(session)
            source_row = session.get(
                DomainRow, source_domain_id, with_for_update=True
            )
            if source_row is None:
                raise DomainNotFound()
            if target_domain_id is not None:
                if target_domain_id == source_domain_id:
                    raise DomainCycleInvalid()
                if session.get(DomainRow, target_domain_id) is None:
                    raise DomainNotFound()

            all_rows = session.execute(select(DomainRow)).scalars().all()
            all_records = [_row_to_record(r) for r in all_rows]
            by_id = {rec.id: rec for rec in all_records}
            row_by_id = {r.id: r for r in all_rows}

            direct_children = sorted(
                (r for r in all_records if r.parent_id == source_domain_id),
                key=lambda r: (r.sort_order, r.name_key, r.id),
            )

            now = utc_now()
            moved_subdomains = 0
            if move_subdomains and direct_children:
                if target_domain_id is not None:
                    cursor: str | None = target_domain_id
                    visited: set[str] = set()
                    while cursor is not None:
                        if cursor == source_domain_id:
                            raise DomainCycleInvalid()
                        if cursor in visited:
                            break
                        visited.add(cursor)
                        node = by_id.get(cursor)
                        cursor = node.parent_id if node else None
                    children_by_parent: dict[str | None, list[DomainRecord]] = {}
                    for rec in all_records:
                        children_by_parent.setdefault(rec.parent_id, []).append(rec)
                    target_depth = _depth_of(by_id, target_domain_id)
                    for child in direct_children:
                        if (
                            target_depth + _subtree_height(children_by_parent, child.id)
                            > DOMAIN_MAX_DEPTH
                        ):
                            raise DomainDepthExceeded()

                target_child_keys = {
                    r.name_key for r in all_records if r.parent_id == target_domain_id
                }
                conflicts = sorted(
                    child.name
                    for child in direct_children
                    if child.name_key in target_child_keys
                )
                if conflicts:
                    raise DomainNameConflict(conflicting_names=conflicts)

                next_order = _next_sibling_sort_order(
                    all_records, parent_id=target_domain_id
                )
                for idx, child in enumerate(direct_children):
                    child_row = row_by_id[child.id]
                    child_row.parent_id = target_domain_id
                    child_row.sort_order = next_order + idx
                    child_row.updated_at = now
                moved_subdomains = len(direct_children)
                try:
                    session.flush()
                except IntegrityError as exc:
                    _raise_mapped_write_integrity(exc)

            moved_entities = (
                reassign_entities(source_domain_id, target_domain_id, now, session)
                if move_entities
                else 0
            )
            moved_channels = (
                reassign_channels(source_domain_id, target_domain_id, now, session)
                if move_channels
                else 0
            )

            deleted = False
            if delete_source:
                rem_children = int(
                    session.execute(
                        select(func.count())
                        .select_from(DomainRow)
                        .where(DomainRow.parent_id == source_domain_id)
                    ).scalar_one()
                )
                rem_ent, rem_chn = usage_counts(source_domain_id, session)
                if rem_children or rem_ent or rem_chn:
                    raise DomainInUse(rem_children, rem_ent, rem_chn)
                session.delete(source_row)
                try:
                    session.flush()
                except IntegrityError as exc:
                    if (
                        _pgcode(exc) == "23503"
                        and _constraint_name(exc) in _FK_ON_DELETE
                    ):
                        rem_children = int(
                            session.execute(
                                select(func.count())
                                .select_from(DomainRow)
                                .where(DomainRow.parent_id == source_domain_id)
                            ).scalar_one()
                        )
                        rem_ent, rem_chn = usage_counts(source_domain_id, session)
                        raise DomainInUse(rem_children, rem_ent, rem_chn) from exc
                    raise
                deleted = True

            if on_committed is not None:
                on_committed(
                    session, moved_subdomains, moved_entities, moved_channels, deleted
                )
            return moved_subdomains, moved_entities, moved_channels, deleted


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
