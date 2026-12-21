"""Data Channel store ports and adapters."""

from __future__ import annotations

import copy
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from typing import Any, Protocol

from sqlalchemy import case, delete, exists, false, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.channel.errors import ChannelDraftConflict, ChannelNotFound
from backend.channel.models import (
    ChannelCallRefRow,
    ChannelEntityRefRow,
    ChannelRow,
    ChannelSqlTableRefRow,
    ChannelVersionRow,
)
from backend.core.config import get_settings
from backend.core.db import session_scope
from backend.domains.api import DomainNotFound

__all__ = [
    "ChannelCallRef",
    "ChannelEntityRef",
    "ChannelRecord",
    "ChannelSummary",
    "ChannelStore",
    "ChannelVersionRecord",
    "MemoryChannelStore",
    "SqlChannelStore",
    "any_live_channel_graph",
    "empty_graph",
    "get_channel_store",
    "reset_channel_store",
]


def empty_graph() -> dict[str, Any]:
    return {
        "nodes": [],
        "edges": [],
        "settings": {
            "run_timeout_sec": None,
            "run_retry_limit": None,
            "error_channel_id": None,
            "keep_succeeded_runs": True,
            "keep_failed_runs": True,
            "keep_test_runs": True,
        },
    }


@dataclass
class ChannelRecord:
    id: str
    name: str
    description: str | None
    active: bool
    draft_graph: dict[str, Any]
    draft_revision: int
    draft_updated_at: datetime
    created_at: datetime
    updated_at: datetime
    failure_streak: int = 0
    runs_unhealthy: bool = False
    domain_id: str | None = None
    draft_trigger_type: str | None = None
    published_version_number: int | None = None
    published_at: datetime | None = None
    published_trigger_type: str | None = None
    draft_ahead: bool = True


@dataclass(frozen=True, slots=True)
class ChannelSummary:
    id: str
    name: str
    description: str | None
    domain_id: str | None
    active: bool
    published_version_number: int | None


@dataclass(frozen=True, slots=True)
class ChannelEntityRef:
    channel_id: str
    scope: str
    entity_id: str
    role: str


@dataclass(frozen=True, slots=True)
class ChannelSqlTableRef:
    channel_id: str
    scope: str
    table_name: str
    role: str


@dataclass(frozen=True, slots=True)
class ChannelCallRef:
    channel_id: str
    scope: str
    target_channel_id: str


@dataclass
class ChannelVersionRecord:
    channel_id: str
    number: int
    graph: dict[str, Any]
    published_at: datetime
    published_by_user_id: str


class ChannelStore(Protocol):
    def create(
        self,
        record: ChannelRecord,
        *,
        after: Callable[[Session | None], None] | None = None,
    ) -> ChannelRecord: ...

    def get(self, channel_id: str) -> ChannelRecord | None: ...

    def list_channels(
        self,
        *,
        q: str | None,
        active: bool | None,
        subject_ids: frozenset[str] | None = None,
        published_trigger_type: str | None = None,
        domain_ids: frozenset[str] | None = None,
        uncategorized: bool = False,
        trigger_type: str | None = None,
        health: str | None = None,
        entity_id: str | None = None,
        entity_table_names: Sequence[str] | None = None,
        sort: str = "created_desc",
        limit: int,
        offset: int,
    ) -> tuple[list[ChannelRecord], int]: ...

    def list_all_channels(self) -> list[ChannelRecord]: ...

    def list_channel_summaries(self) -> list[ChannelSummary]: ...

    def list_channel_ids(self) -> list[str]: ...

    def count_by_domain(
        self, domain_id: str, *, session: Session | None = None
    ) -> int: ...

    def count_by_domain_grouped(self) -> tuple[dict[str, int], int]: ...

    def facet_summary(self) -> tuple[int, dict[str, int], dict[str, int]]: ...

    def list_entity_refs(
        self,
        *,
        scope: str | None = None,
        channel_ids: list[str] | None = None,
        entity_ids: list[str] | None = None,
    ) -> list[ChannelEntityRef]: ...

    def list_effective_entity_refs(
        self,
        *,
        channel_ids: Sequence[str] | None = None,
        entity_ids: Sequence[str] | None = None,
    ) -> list[ChannelEntityRef]: ...

    def list_sql_table_refs(
        self,
        *,
        scope: str | None = None,
        channel_ids: Sequence[str] | None = None,
        table_names: Sequence[str] | None = None,
    ) -> list[ChannelSqlTableRef]: ...

    def list_effective_sql_table_refs(
        self,
        *,
        channel_ids: Sequence[str] | None = None,
        table_names: Sequence[str] | None = None,
    ) -> list[ChannelSqlTableRef]: ...

    def list_effective_call_refs(
        self,
        *,
        channel_ids: Sequence[str] | None = None,
        target_channel_ids: Sequence[str] | None = None,
    ) -> list[ChannelCallRef]: ...

    def save(self, record: ChannelRecord) -> ChannelRecord: ...

    def assign_domains(
        self,
        channel_ids: Sequence[str],
        *,
        domain_id: str | None,
        now: datetime,
        bulk: bool = False,
        after: Callable[[Session | None, list[ChannelRecord]], None] | None = None,
    ) -> list[ChannelRecord]: ...

    def reassign_domain(
        self,
        *,
        source_domain_id: str,
        target_domain_id: str | None,
        now: datetime,
        session: Session | None = None,
    ) -> int: ...

    def delete(
        self,
        channel_id: str,
        *,
        after: Callable[[Session | None], None] | None = None,
    ) -> bool: ...

    def replace_draft(
        self,
        channel_id: str,
        *,
        base_revision: int,
        graph: dict[str, Any],
        now: datetime,
    ) -> ChannelRecord: ...

    def publish_version(
        self,
        channel_id: str,
        *,
        draft_revision: int,
        published_at: datetime,
        published_by_user_id: str,
    ) -> ChannelVersionRecord: ...

    def latest_versions(
        self, channel_ids: list[str]
    ) -> dict[str, tuple[int, datetime, str | None]]: ...

    def list_versions(
        self, channel_id: str, *, limit: int, offset: int
    ) -> tuple[list[ChannelVersionRecord], int]: ...

    def get_version(
        self, channel_id: str, number: int
    ) -> ChannelVersionRecord | None: ...

    def published_graphs(self, channel_ids: Sequence[str]) -> dict[str, dict[str, Any]]: ...


def _clone_channel(record: ChannelRecord) -> ChannelRecord:
    return ChannelRecord(
        id=record.id,
        name=record.name,
        description=record.description,
        active=record.active,
        draft_graph=copy.deepcopy(record.draft_graph),
        draft_revision=record.draft_revision,
        draft_updated_at=record.draft_updated_at,
        created_at=record.created_at,
        updated_at=record.updated_at,
        failure_streak=record.failure_streak,
        runs_unhealthy=record.runs_unhealthy,
        domain_id=record.domain_id,
        draft_trigger_type=record.draft_trigger_type,
        published_version_number=record.published_version_number,
        published_at=record.published_at,
        published_trigger_type=record.published_trigger_type,
        draft_ahead=record.draft_ahead,
    )


def _graph_projection(
    graph: Mapping[str, Any] | None,
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Explicit entity ids and SQL relation names. Import is lazy to keep store load acyclic."""
    from backend.channel.entity_refs import project_graph

    projected = project_graph(graph)
    return sorted(projected.explicit), sorted(projected.sql)


def _effective_scope(published_version_number: int | None) -> str:
    return "published" if published_version_number is not None else "draft"


def _extract_call_refs(graph: Mapping[str, Any] | None) -> list[str]:
    if not isinstance(graph, Mapping):
        return []
    nodes = graph.get("nodes")
    if not isinstance(nodes, list):
        return []
    targets: set[str] = set()
    for node in nodes:
        if not isinstance(node, Mapping) or node.get("type") != "action.call_channel":
            continue
        config = node.get("config")
        if not isinstance(config, Mapping):
            continue
        target_id = config.get("channel_id")
        if isinstance(target_id, str) and target_id:
            targets.add(target_id)
    return sorted(targets)


def _clone_version(record: ChannelVersionRecord) -> ChannelVersionRecord:
    return ChannelVersionRecord(
        channel_id=record.channel_id,
        number=record.number,
        graph=copy.deepcopy(record.graph),
        published_at=record.published_at,
        published_by_user_id=record.published_by_user_id,
    )


def _graph_trigger_type(graph: Mapping[str, Any] | None) -> str | None:
    if not isinstance(graph, Mapping):
        return None
    nodes = graph.get("nodes")
    if not isinstance(nodes, list):
        return None
    triggers = [
        str(node.get("type") or "")
        for node in nodes
        if isinstance(node, Mapping) and str(node.get("type") or "").startswith("trigger.")
    ]
    if len(triggers) != 1:
        return None
    return triggers[0]


class MemoryChannelStore:
    def __init__(self) -> None:
        self._channels: dict[str, ChannelRecord] = {}
        self._versions: dict[tuple[str, int], ChannelVersionRecord] = {}
        self._entity_refs: set[tuple[str, str, str, str]] = set()
        self._sql_refs: set[tuple[str, str, str, str]] = set()
        self._call_refs: set[tuple[str, str, str]] = set()
        self._lock = threading.Lock()

    def _sync_refs_locked(
        self, channel_id: str, scope: str, graph: Mapping[str, Any] | None
    ) -> None:
        explicit, sql_refs = _graph_projection(graph)
        self._entity_refs = {
            ref
            for ref in self._entity_refs
            if not (ref[0] == channel_id and ref[1] == scope)
        }
        for entity_id, role in explicit:
            self._entity_refs.add((channel_id, scope, entity_id, role))
        self._sql_refs = {
            ref
            for ref in self._sql_refs
            if not (ref[0] == channel_id and ref[1] == scope)
        }
        for table_name, role in sql_refs:
            self._sql_refs.add((channel_id, scope, table_name, role))
        self._call_refs = {
            ref
            for ref in self._call_refs
            if not (ref[0] == channel_id and ref[1] == scope)
        }
        for target_id in _extract_call_refs(graph):
            self._call_refs.add((channel_id, scope, target_id))

    def create(
        self,
        record: ChannelRecord,
        *,
        after: Callable[[Session | None], None] | None = None,
    ) -> ChannelRecord:
        with self._lock:
            if record.id in self._channels:
                raise ValueError("Channel id already exists")
            stored = _clone_channel(record)
            stored.draft_trigger_type = _graph_trigger_type(stored.draft_graph)
            stored.draft_ahead = stored.published_version_number is None
            self._channels[record.id] = stored
            self._sync_refs_locked(record.id, "draft", stored.draft_graph)
            if after is not None:
                try:
                    after(None)
                except Exception:
                    self._channels.pop(record.id, None)
                    self._sync_refs_locked(record.id, "draft", None)
                    raise
            return _clone_channel(self._channels[record.id])

    def get(self, channel_id: str) -> ChannelRecord | None:
        with self._lock:
            record = self._channels.get(channel_id)
            return None if record is None else _clone_channel(record)

    def list_channels(
        self,
        *,
        q: str | None,
        active: bool | None,
        subject_ids: frozenset[str] | None = None,
        published_trigger_type: str | None = None,
        domain_ids: frozenset[str] | None = None,
        uncategorized: bool = False,
        trigger_type: str | None = None,
        health: str | None = None,
        entity_id: str | None = None,
        entity_table_names: Sequence[str] | None = None,
        sort: str = "created_desc",
        limit: int,
        offset: int,
    ) -> tuple[list[ChannelRecord], int]:
        with self._lock:
            rows = list(self._channels.values())
            versions = list(self._versions.values())
            entity_refs = set(self._entity_refs)
            sql_refs = set(self._sql_refs)
        needle = (q or "").strip()
        if needle:
            folded = needle.lower()
            rows = [row for row in rows if folded in row.name.lower()]
        if active is not None:
            rows = [row for row in rows if row.active is active]
        if subject_ids is not None:
            rows = [row for row in rows if row.id in subject_ids]
        if uncategorized:
            rows = [row for row in rows if row.domain_id is None]
        elif domain_ids is not None:
            rows = [row for row in rows if row.domain_id in domain_ids]
        if trigger_type is not None:
            rows = [
                row
                for row in rows
                if (row.published_trigger_type or row.draft_trigger_type) == trigger_type
            ]
        if health == "failing":
            rows = [row for row in rows if row.runs_unhealthy]
        elif health == "never_published":
            rows = [row for row in rows if row.published_version_number is None]
        elif health == "draft_ahead":
            rows = [row for row in rows if row.draft_ahead]
        if entity_id is not None:
            names = set(entity_table_names or ())
            matching = {
                (cid, scope)
                for (cid, scope, eid, _role) in entity_refs
                if eid == entity_id
            }
            matching.update(
                (cid, scope)
                for (cid, scope, table_name, _role) in sql_refs
                if table_name in names
            )
            rows = [
                row
                for row in rows
                if (row.id, _effective_scope(row.published_version_number)) in matching
            ]
        if published_trigger_type is not None:
            best: dict[str, ChannelVersionRecord] = {}
            for version in versions:
                current = best.get(version.channel_id)
                if current is None or version.number > current.number:
                    best[version.channel_id] = version
            rows = [
                row
                for row in rows
                if row.id in best
                and _graph_trigger_type(best[row.id].graph) == published_trigger_type
            ]
        if sort == "updated_desc":
            rows.sort(key=lambda row: (row.updated_at, row.id), reverse=True)
        elif sort == "name_asc":
            rows.sort(key=lambda row: (row.name.lower(), row.id))
        else:
            rows.sort(key=lambda row: (row.created_at, row.id), reverse=True)
        total = len(rows)
        page = rows[offset : offset + limit]
        return [_clone_channel(row) for row in page], total

    def list_all_channels(self) -> list[ChannelRecord]:
        with self._lock:
            return [_clone_channel(row) for row in self._channels.values()]

    def list_channel_summaries(self) -> list[ChannelSummary]:
        with self._lock:
            return [
                ChannelSummary(
                    row.id,
                    row.name,
                    row.description,
                    row.domain_id,
                    row.active,
                    row.published_version_number,
                )
                for row in self._channels.values()
            ]

    def list_channel_ids(self) -> list[str]:
        with self._lock:
            return list(self._channels.keys())

    def count_by_domain(
        self, domain_id: str, *, session: Session | None = None
    ) -> int:
        with self._lock:
            return sum(
                1 for row in self._channels.values() if row.domain_id == domain_id
            )

    def count_by_domain_grouped(self) -> tuple[dict[str, int], int]:
        by_domain: dict[str, int] = {}
        uncategorized = 0
        with self._lock:
            for row in self._channels.values():
                if row.domain_id is None:
                    uncategorized += 1
                else:
                    by_domain[row.domain_id] = by_domain.get(row.domain_id, 0) + 1
        return by_domain, uncategorized

    def facet_summary(self) -> tuple[int, dict[str, int], dict[str, int]]:
        by_state = {
            "active": 0,
            "inactive": 0,
            "failing": 0,
            "never_published": 0,
            "draft_ahead": 0,
        }
        by_trigger: dict[str, int] = {}
        with self._lock:
            channels = list(self._channels.values())
        for row in channels:
            if row.active:
                by_state["active"] += 1
            else:
                by_state["inactive"] += 1
            if row.runs_unhealthy:
                by_state["failing"] += 1
            if row.published_version_number is None:
                by_state["never_published"] += 1
            if row.draft_ahead:
                by_state["draft_ahead"] += 1
            eff_trigger = row.published_trigger_type or row.draft_trigger_type
            if eff_trigger:
                by_trigger[eff_trigger] = by_trigger.get(eff_trigger, 0) + 1
        return len(channels), by_state, by_trigger

    def list_entity_refs(
        self,
        *,
        scope: str | None = None,
        channel_ids: list[str] | None = None,
        entity_ids: list[str] | None = None,
    ) -> list[ChannelEntityRef]:
        cid_set = set(channel_ids) if channel_ids is not None else None
        eid_set = set(entity_ids) if entity_ids is not None else None
        with self._lock:
            refs = list(self._entity_refs)
        return [
            ChannelEntityRef(
                channel_id=cid, scope=sc, entity_id=eid, role=role
            )
            for (cid, sc, eid, role) in refs
            if (scope is None or sc == scope)
            and (cid_set is None or cid in cid_set)
            and (eid_set is None or eid in eid_set)
        ]

    def list_effective_entity_refs(
        self,
        *,
        channel_ids: Sequence[str] | None = None,
        entity_ids: Sequence[str] | None = None,
    ) -> list[ChannelEntityRef]:
        if channel_ids is not None and not channel_ids:
            return []
        if entity_ids is not None and not entity_ids:
            return []
        cid_set = set(channel_ids) if channel_ids is not None else None
        eid_set = set(entity_ids) if entity_ids is not None else None
        with self._lock:
            effective_scopes = {
                cid: (
                    "published"
                    if ch.published_version_number is not None
                    else "draft"
                )
                for cid, ch in self._channels.items()
            }
            refs = list(self._entity_refs)
        return [
            ChannelEntityRef(
                channel_id=cid, scope=sc, entity_id=eid, role=role
            )
            for (cid, sc, eid, role) in refs
            if sc == effective_scopes.get(cid)
            and (cid_set is None or cid in cid_set)
            and (eid_set is None or eid in eid_set)
        ]

    def list_sql_table_refs(
        self,
        *,
        scope: str | None = None,
        channel_ids: Sequence[str] | None = None,
        table_names: Sequence[str] | None = None,
    ) -> list[ChannelSqlTableRef]:
        if channel_ids is not None and not channel_ids:
            return []
        if table_names is not None and not table_names:
            return []
        cid_set = set(channel_ids) if channel_ids is not None else None
        name_set = set(table_names) if table_names is not None else None
        with self._lock:
            refs = list(self._sql_refs)
        return [
            ChannelSqlTableRef(
                channel_id=cid, scope=sc, table_name=table_name, role=role
            )
            for (cid, sc, table_name, role) in refs
            if (scope is None or sc == scope)
            and (cid_set is None or cid in cid_set)
            and (name_set is None or table_name in name_set)
        ]

    def list_effective_sql_table_refs(
        self,
        *,
        channel_ids: Sequence[str] | None = None,
        table_names: Sequence[str] | None = None,
    ) -> list[ChannelSqlTableRef]:
        if channel_ids is not None and not channel_ids:
            return []
        if table_names is not None and not table_names:
            return []
        cid_set = set(channel_ids) if channel_ids is not None else None
        name_set = set(table_names) if table_names is not None else None
        with self._lock:
            effective_scopes = {
                cid: _effective_scope(ch.published_version_number)
                for cid, ch in self._channels.items()
            }
            refs = list(self._sql_refs)
        return [
            ChannelSqlTableRef(
                channel_id=cid, scope=sc, table_name=table_name, role=role
            )
            for (cid, sc, table_name, role) in refs
            if sc == effective_scopes.get(cid)
            and (cid_set is None or cid in cid_set)
            and (name_set is None or table_name in name_set)
        ]

    def list_effective_call_refs(
        self,
        *,
        channel_ids: Sequence[str] | None = None,
        target_channel_ids: Sequence[str] | None = None,
    ) -> list[ChannelCallRef]:
        if channel_ids is not None and not channel_ids:
            return []
        if target_channel_ids is not None and not target_channel_ids:
            return []
        cid_set = set(channel_ids) if channel_ids is not None else None
        tid_set = set(target_channel_ids) if target_channel_ids is not None else None
        with self._lock:
            effective_scopes = {
                cid: (
                    "published"
                    if ch.published_version_number is not None
                    else "draft"
                )
                for cid, ch in self._channels.items()
            }
            refs = list(self._call_refs)
        return [
            ChannelCallRef(
                channel_id=cid, scope=sc, target_channel_id=tid
            )
            for (cid, sc, tid) in refs
            if sc == effective_scopes.get(cid)
            and (cid_set is None or cid in cid_set)
            and (tid_set is None or tid in tid_set)
        ]

    def save(self, record: ChannelRecord) -> ChannelRecord:
        with self._lock:
            if record.id not in self._channels:
                raise ChannelNotFound()
            self._channels[record.id] = _clone_channel(record)
            return _clone_channel(self._channels[record.id])

    def assign_domains(
        self,
        channel_ids: Sequence[str],
        *,
        domain_id: str | None,
        now: datetime,
        bulk: bool = False,
        after: Callable[[Session | None, list[ChannelRecord]], None] | None = None,
    ) -> list[ChannelRecord]:
        ordered_ids = list(channel_ids)
        if not ordered_ids:
            return []
        with self._lock:
            missing = [cid for cid in ordered_ids if cid not in self._channels]
            if missing:
                if bulk:
                    raise ChannelNotFound(
                        subjects=[{"kind": "channel", "id": cid} for cid in missing]
                    )
                raise ChannelNotFound()
            snapshots: dict[str, ChannelRecord] = {}
            changed: list[ChannelRecord] = []
            for cid in ordered_ids:
                current = self._channels[cid]
                if current.domain_id != domain_id:
                    snapshots[cid] = current
                    updated = _clone_channel(current)
                    updated.domain_id = domain_id
                    updated.updated_at = now
                    self._channels[cid] = updated
                    changed.append(_clone_channel(updated))
            if after is not None:
                try:
                    after(None, changed)
                except Exception:
                    self._channels.update(snapshots)
                    raise
            return [_clone_channel(self._channels[cid]) for cid in ordered_ids]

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
            for row in self._channels.values():
                if row.domain_id == source_domain_id:
                    row.domain_id = target_domain_id
                    row.updated_at = now
                    moved += 1
            return moved

    @contextmanager
    def lock_channel(
        self, channel_id: str
    ) -> Iterator[tuple[Session | None, ChannelRecord | None]]:
        with self._lock:
            record = self._channels.get(channel_id)
            yield None, None if record is None else _clone_channel(record)

    def delete(
        self,
        channel_id: str,
        *,
        after: Callable[[Session | None], None] | None = None,
    ) -> bool:
        with self._lock:
            existing = self._channels.pop(channel_id, None)
            if existing is None:
                return False
            removed = {
                key: self._versions.pop(key)
                for key in [key for key in self._versions if key[0] == channel_id]
            }
            removed_refs = {
                ref for ref in self._entity_refs if ref[0] == channel_id
            }
            self._entity_refs -= removed_refs
            removed_sql_refs = {
                ref for ref in self._sql_refs if ref[0] == channel_id
            }
            self._sql_refs -= removed_sql_refs
            removed_call_refs = {
                ref for ref in self._call_refs if ref[0] == channel_id
            }
            self._call_refs -= removed_call_refs
            if after is not None:
                try:
                    after(None)
                except Exception:
                    self._channels[channel_id] = existing
                    self._versions.update(removed)
                    self._entity_refs |= removed_refs
                    self._sql_refs |= removed_sql_refs
                    self._call_refs |= removed_call_refs
                    raise
            return True

    def replace_draft(
        self,
        channel_id: str,
        *,
        base_revision: int,
        graph: dict[str, Any],
        now: datetime,
    ) -> ChannelRecord:
        with self._lock:
            record = self._channels.get(channel_id)
            if record is None:
                raise ChannelNotFound()
            if record.draft_revision != base_revision:
                raise ChannelDraftConflict()
            record.draft_graph = copy.deepcopy(graph)
            record.draft_revision += 1
            record.draft_updated_at = now
            record.updated_at = now
            record.draft_trigger_type = _graph_trigger_type(graph)
            record.draft_ahead = True
            self._sync_refs_locked(channel_id, "draft", graph)
            return _clone_channel(record)

    def publish_version(
        self,
        channel_id: str,
        *,
        draft_revision: int,
        published_at: datetime,
        published_by_user_id: str,
    ) -> ChannelVersionRecord:
        with self._lock:
            record = self._channels.get(channel_id)
            if record is None:
                raise ChannelNotFound()
            if record.draft_revision != draft_revision:
                raise ChannelDraftConflict()
            numbers = [
                number for (cid, number) in self._versions if cid == channel_id
            ]
            number = (max(numbers) if numbers else 0) + 1
            version = ChannelVersionRecord(
                channel_id=channel_id,
                number=number,
                graph=copy.deepcopy(record.draft_graph),
                published_at=published_at,
                published_by_user_id=published_by_user_id,
            )
            self._versions[(channel_id, number)] = version
            record.updated_at = published_at
            record.published_version_number = number
            record.published_at = published_at
            record.published_trigger_type = _graph_trigger_type(version.graph)
            record.draft_ahead = False
            self._sync_refs_locked(channel_id, "published", version.graph)
            return _clone_version(version)

    def latest_versions(
        self, channel_ids: list[str]
    ) -> dict[str, tuple[int, datetime, str | None]]:
        wanted = set(channel_ids)
        best: dict[str, ChannelVersionRecord] = {}
        with self._lock:
            versions = list(self._versions.values())
        for version in versions:
            if version.channel_id not in wanted:
                continue
            current = best.get(version.channel_id)
            if current is None or version.number > current.number:
                best[version.channel_id] = version
        return {
            channel_id: (
                version.number,
                version.published_at,
                _graph_trigger_type(version.graph),
            )
            for channel_id, version in best.items()
        }

    def list_versions(
        self, channel_id: str, *, limit: int, offset: int
    ) -> tuple[list[ChannelVersionRecord], int]:
        with self._lock:
            rows = [
                version
                for version in self._versions.values()
                if version.channel_id == channel_id
            ]
        rows.sort(key=lambda version: version.number, reverse=True)
        total = len(rows)
        page = rows[offset : offset + limit]
        return [_clone_version(row) for row in page], total

    def get_version(
        self, channel_id: str, number: int
    ) -> ChannelVersionRecord | None:
        with self._lock:
            record = self._versions.get((channel_id, number))
            return None if record is None else _clone_version(record)

    def published_graphs(self, channel_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
        wanted = list(dict.fromkeys(channel_ids))
        if not wanted:
            return {}
        with self._lock:
            found: dict[str, dict[str, Any]] = {}
            for channel_id in wanted:
                channel = self._channels.get(channel_id)
                if channel is None or channel.published_version_number is None:
                    continue
                version = self._versions.get(
                    (channel_id, channel.published_version_number)
                )
                if version is not None:
                    found[channel_id] = copy.deepcopy(version.graph)
            return found


def _channel_from_row(row: ChannelRow) -> ChannelRecord:
    return ChannelRecord(
        id=row.id,
        name=row.name,
        description=row.description,
        active=bool(row.active),
        draft_graph=copy.deepcopy(dict(row.draft_graph)),
        draft_revision=int(row.draft_revision),
        draft_updated_at=row.draft_updated_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
        failure_streak=int(row.failure_streak),
        runs_unhealthy=bool(row.runs_unhealthy),
        domain_id=row.domain_id,
        draft_trigger_type=row.draft_trigger_type,
        published_version_number=row.published_version_number,
        published_at=row.published_at,
        published_trigger_type=row.published_trigger_type,
        draft_ahead=bool(row.draft_ahead),
    )


def _sync_sql_refs(
    session: Session, channel_id: str, scope: str, graph: Mapping[str, Any] | None
) -> None:
    explicit, sql_refs = _graph_projection(graph)
    session.execute(
        delete(ChannelEntityRefRow).where(
            ChannelEntityRefRow.channel_id == channel_id,
            ChannelEntityRefRow.scope == scope,
        )
    )
    for entity_id, role in explicit:
        session.add(
            ChannelEntityRefRow(
                channel_id=channel_id,
                scope=scope,
                entity_id=entity_id,
                role=role,
            )
        )
    session.execute(
        delete(ChannelSqlTableRefRow).where(
            ChannelSqlTableRefRow.channel_id == channel_id,
            ChannelSqlTableRefRow.scope == scope,
        )
    )
    for table_name, role in sql_refs:
        session.add(
            ChannelSqlTableRefRow(
                channel_id=channel_id,
                scope=scope,
                table_name=table_name,
                role=role,
            )
        )
    session.execute(
        delete(ChannelCallRefRow).where(
            ChannelCallRefRow.channel_id == channel_id,
            ChannelCallRefRow.scope == scope,
        )
    )
    for target_id in _extract_call_refs(graph):
        session.add(
            ChannelCallRefRow(
                channel_id=channel_id,
                scope=scope,
                target_channel_id=target_id,
            )
        )


def _channel_order_by(sort: str):
    if sort == "updated_desc":
        return (ChannelRow.updated_at.desc(), ChannelRow.id.desc())
    if sort == "name_asc":
        return (func.lower(ChannelRow.name).asc(), ChannelRow.id.asc())
    return (ChannelRow.created_at.desc(), ChannelRow.id.desc())


def _version_from_row(row: ChannelVersionRow) -> ChannelVersionRecord:
    return ChannelVersionRecord(
        channel_id=row.channel_id,
        number=int(row.number),
        graph=copy.deepcopy(dict(row.graph)),
        published_at=row.published_at,
        published_by_user_id=row.published_by_user_id,
    )


class SqlChannelStore:
    def create(
        self,
        record: ChannelRecord,
        *,
        after: Callable[[Session | None], None] | None = None,
    ) -> ChannelRecord:
        draft_trigger = _graph_trigger_type(record.draft_graph)
        with session_scope() as session:
            statement = insert(ChannelRow).values(
                id=record.id,
                name=record.name,
                description=record.description,
                active=record.active,
                draft_graph=copy.deepcopy(record.draft_graph),
                draft_revision=record.draft_revision,
                draft_updated_at=record.draft_updated_at,
                created_at=record.created_at,
                updated_at=record.updated_at,
                failure_streak=record.failure_streak,
                runs_unhealthy=record.runs_unhealthy,
                domain_id=record.domain_id,
                draft_trigger_type=draft_trigger,
                published_version_number=record.published_version_number,
                published_at=record.published_at,
                published_trigger_type=record.published_trigger_type,
                draft_ahead=record.published_version_number is None,
            )
            try:
                session.execute(statement)
            except IntegrityError as exc:
                if _is_channel_domain_fk_violation(exc):
                    raise DomainNotFound() from exc
                raise
            _sync_sql_refs(session, record.id, "draft", record.draft_graph)
            if after is not None:
                after(session)
            created = _clone_channel(record)
            created.draft_trigger_type = draft_trigger
            created.draft_ahead = record.published_version_number is None
            return created

    def get(self, channel_id: str) -> ChannelRecord | None:
        with session_scope() as session:
            row = session.get(ChannelRow, channel_id)
            return None if row is None else _channel_from_row(row)

    def list_channels(
        self,
        *,
        q: str | None,
        active: bool | None,
        subject_ids: frozenset[str] | None = None,
        published_trigger_type: str | None = None,
        domain_ids: frozenset[str] | None = None,
        uncategorized: bool = False,
        trigger_type: str | None = None,
        health: str | None = None,
        entity_id: str | None = None,
        entity_table_names: Sequence[str] | None = None,
        sort: str = "created_desc",
        limit: int,
        offset: int,
    ) -> tuple[list[ChannelRecord], int]:
        with session_scope() as session:
            stmt = select(ChannelRow)
            needle = (q or "").strip()
            if needle:
                stmt = stmt.where(ChannelRow.name.icontains(needle, autoescape=True))
            if active is not None:
                stmt = stmt.where(ChannelRow.active.is_(active))
            if subject_ids is not None:
                stmt = stmt.where(
                    false() if not subject_ids else ChannelRow.id.in_(subject_ids)
                )
            if uncategorized:
                stmt = stmt.where(ChannelRow.domain_id.is_(None))
            elif domain_ids is not None:
                stmt = stmt.where(
                    false() if not domain_ids else ChannelRow.domain_id.in_(domain_ids)
                )
            if trigger_type is not None:
                stmt = stmt.where(
                    func.coalesce(
                        ChannelRow.published_trigger_type,
                        ChannelRow.draft_trigger_type,
                    )
                    == trigger_type
                )
            if health == "failing":
                stmt = stmt.where(ChannelRow.runs_unhealthy.is_(True))
            elif health == "never_published":
                stmt = stmt.where(ChannelRow.published_version_number.is_(None))
            elif health == "draft_ahead":
                stmt = stmt.where(ChannelRow.draft_ahead.is_(True))
            if entity_id is not None:
                effective_scope = case(
                    (ChannelRow.published_version_number.is_not(None), "published"),
                    else_="draft",
                )
                matched = exists(
                    select(1).where(
                        ChannelEntityRefRow.channel_id == ChannelRow.id,
                        ChannelEntityRefRow.entity_id == entity_id,
                        ChannelEntityRefRow.scope == effective_scope,
                    )
                )
                if entity_table_names:
                    matched = or_(
                        matched,
                        exists(
                            select(1).where(
                                ChannelSqlTableRefRow.channel_id == ChannelRow.id,
                                ChannelSqlTableRefRow.table_name.in_(
                                    list(entity_table_names)
                                ),
                                ChannelSqlTableRefRow.scope == effective_scope,
                            )
                        ),
                    )
                stmt = stmt.where(matched)
            if published_trigger_type is not None:
                stmt = stmt.where(
                    ChannelRow.published_trigger_type == published_trigger_type
                )
            total = int(
                session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
            )
            rows = session.scalars(
                stmt.order_by(*_channel_order_by(sort))
                .limit(limit)
                .offset(offset)
            ).all()
            return [_channel_from_row(row) for row in rows], total

    def list_all_channels(self) -> list[ChannelRecord]:
        with session_scope() as session:
            rows = session.scalars(select(ChannelRow)).all()
            return [_channel_from_row(row) for row in rows]

    def list_channel_summaries(self) -> list[ChannelSummary]:
        with session_scope() as session:
            rows = session.execute(
                select(
                    ChannelRow.id,
                    ChannelRow.name,
                    ChannelRow.description,
                    ChannelRow.domain_id,
                    ChannelRow.active,
                    ChannelRow.published_version_number,
                )
            ).all()
            return [
                ChannelSummary(
                    row.id,
                    row.name,
                    row.description,
                    row.domain_id,
                    bool(row.active),
                    row.published_version_number,
                )
                for row in rows
            ]

    def list_channel_ids(self) -> list[str]:
        with session_scope() as session:
            return list(session.scalars(select(ChannelRow.id)).all())

    def count_by_domain(
        self, domain_id: str, *, session: Session | None = None
    ) -> int:
        def _run(sess: Session) -> int:
            return int(
                sess.scalar(
                    select(func.count())
                    .select_from(ChannelRow)
                    .where(ChannelRow.domain_id == domain_id)
                )
                or 0
            )

        if session is not None:
            return _run(session)
        with session_scope() as own_session:
            return _run(own_session)

    def count_by_domain_grouped(self) -> tuple[dict[str, int], int]:
        by_domain: dict[str, int] = {}
        uncategorized = 0
        with session_scope() as session:
            rows = session.execute(
                select(ChannelRow.domain_id, func.count()).group_by(
                    ChannelRow.domain_id
                )
            ).all()
        for domain_id, cnt in rows:
            if domain_id is None:
                uncategorized += int(cnt)
            else:
                by_domain[str(domain_id)] = int(cnt)
        return by_domain, uncategorized

    def facet_summary(self) -> tuple[int, dict[str, int], dict[str, int]]:
        with session_scope() as session:
            counts_row = session.execute(
                select(
                    func.count(),
                    func.coalesce(
                        func.sum(case((ChannelRow.active.is_(True), 1), else_=0)), 0
                    ),
                    func.coalesce(
                        func.sum(case((ChannelRow.active.is_(False), 1), else_=0)), 0
                    ),
                    func.coalesce(
                        func.sum(
                            case(
                                (ChannelRow.runs_unhealthy.is_(True), 1),
                                else_=0,
                            )
                        ),
                        0,
                    ),
                    func.coalesce(
                        func.sum(
                            case(
                                (ChannelRow.published_version_number.is_(None), 1),
                                else_=0,
                            )
                        ),
                        0,
                    ),
                    func.coalesce(
                        func.sum(
                            case((ChannelRow.draft_ahead.is_(True), 1), else_=0)
                        ),
                        0,
                    ),
                )
            ).one()
            eff_trig = func.coalesce(
                ChannelRow.published_trigger_type, ChannelRow.draft_trigger_type
            )
            trig_rows = session.execute(
                select(eff_trig, func.count())
                .where(eff_trig.is_not(None))
                .group_by(eff_trig)
            ).all()
        total = int(counts_row[0] or 0)
        by_state = {
            "active": int(counts_row[1] or 0),
            "inactive": int(counts_row[2] or 0),
            "failing": int(counts_row[3] or 0),
            "never_published": int(counts_row[4] or 0),
            "draft_ahead": int(counts_row[5] or 0),
        }
        by_trigger = {str(trig): int(cnt) for trig, cnt in trig_rows if trig}
        return total, by_state, by_trigger

    def list_entity_refs(
        self,
        *,
        scope: str | None = None,
        channel_ids: list[str] | None = None,
        entity_ids: list[str] | None = None,
    ) -> list[ChannelEntityRef]:
        with session_scope() as session:
            stmt = select(ChannelEntityRefRow)
            if scope is not None:
                stmt = stmt.where(ChannelEntityRefRow.scope == scope)
            if channel_ids is not None:
                if not channel_ids:
                    return []
                stmt = stmt.where(ChannelEntityRefRow.channel_id.in_(channel_ids))
            if entity_ids is not None:
                if not entity_ids:
                    return []
                stmt = stmt.where(ChannelEntityRefRow.entity_id.in_(entity_ids))
            rows = session.scalars(stmt).all()
            return [
                ChannelEntityRef(
                    channel_id=row.channel_id,
                    scope=row.scope,
                    entity_id=row.entity_id,
                    role=row.role,
                )
                for row in rows
            ]

    def list_effective_entity_refs(
        self,
        *,
        channel_ids: Sequence[str] | None = None,
        entity_ids: Sequence[str] | None = None,
    ) -> list[ChannelEntityRef]:
        if channel_ids is not None and not channel_ids:
            return []
        if entity_ids is not None and not entity_ids:
            return []
        effective_scope = case(
            (ChannelRow.published_version_number.is_not(None), "published"),
            else_="draft",
        )
        with session_scope() as session:
            stmt = (
                select(ChannelEntityRefRow)
                .join(ChannelRow, ChannelRow.id == ChannelEntityRefRow.channel_id)
                .where(ChannelEntityRefRow.scope == effective_scope)
            )
            if channel_ids is not None:
                stmt = stmt.where(ChannelEntityRefRow.channel_id.in_(channel_ids))
            if entity_ids is not None:
                stmt = stmt.where(ChannelEntityRefRow.entity_id.in_(entity_ids))
            rows = session.scalars(stmt).all()
            return [
                ChannelEntityRef(
                    channel_id=row.channel_id,
                    scope=row.scope,
                    entity_id=row.entity_id,
                    role=row.role,
                )
                for row in rows
            ]

    def list_sql_table_refs(
        self,
        *,
        scope: str | None = None,
        channel_ids: Sequence[str] | None = None,
        table_names: Sequence[str] | None = None,
    ) -> list[ChannelSqlTableRef]:
        if channel_ids is not None and not channel_ids:
            return []
        if table_names is not None and not table_names:
            return []
        with session_scope() as session:
            stmt = select(ChannelSqlTableRefRow)
            if scope is not None:
                stmt = stmt.where(ChannelSqlTableRefRow.scope == scope)
            if channel_ids is not None:
                stmt = stmt.where(ChannelSqlTableRefRow.channel_id.in_(list(channel_ids)))
            if table_names is not None:
                stmt = stmt.where(
                    ChannelSqlTableRefRow.table_name.in_(list(table_names))
                )
            rows = session.scalars(stmt).all()
            return [
                ChannelSqlTableRef(
                    channel_id=row.channel_id,
                    scope=row.scope,
                    table_name=row.table_name,
                    role=row.role,
                )
                for row in rows
            ]

    def list_effective_sql_table_refs(
        self,
        *,
        channel_ids: Sequence[str] | None = None,
        table_names: Sequence[str] | None = None,
    ) -> list[ChannelSqlTableRef]:
        if channel_ids is not None and not channel_ids:
            return []
        if table_names is not None and not table_names:
            return []
        effective_scope = case(
            (ChannelRow.published_version_number.is_not(None), "published"),
            else_="draft",
        )
        with session_scope() as session:
            stmt = (
                select(ChannelSqlTableRefRow)
                .join(ChannelRow, ChannelRow.id == ChannelSqlTableRefRow.channel_id)
                .where(ChannelSqlTableRefRow.scope == effective_scope)
            )
            if channel_ids is not None:
                stmt = stmt.where(ChannelSqlTableRefRow.channel_id.in_(list(channel_ids)))
            if table_names is not None:
                stmt = stmt.where(
                    ChannelSqlTableRefRow.table_name.in_(list(table_names))
                )
            rows = session.scalars(stmt).all()
            return [
                ChannelSqlTableRef(
                    channel_id=row.channel_id,
                    scope=row.scope,
                    table_name=row.table_name,
                    role=row.role,
                )
                for row in rows
            ]

    def list_effective_call_refs(
        self,
        *,
        channel_ids: Sequence[str] | None = None,
        target_channel_ids: Sequence[str] | None = None,
    ) -> list[ChannelCallRef]:
        if channel_ids is not None and not channel_ids:
            return []
        if target_channel_ids is not None and not target_channel_ids:
            return []
        effective_scope = case(
            (ChannelRow.published_version_number.is_not(None), "published"),
            else_="draft",
        )
        with session_scope() as session:
            stmt = (
                select(ChannelCallRefRow)
                .join(ChannelRow, ChannelRow.id == ChannelCallRefRow.channel_id)
                .where(ChannelCallRefRow.scope == effective_scope)
            )
            if channel_ids is not None:
                stmt = stmt.where(ChannelCallRefRow.channel_id.in_(channel_ids))
            if target_channel_ids is not None:
                stmt = stmt.where(
                    ChannelCallRefRow.target_channel_id.in_(target_channel_ids)
                )
            rows = session.scalars(stmt).all()
            return [
                ChannelCallRef(
                    channel_id=row.channel_id,
                    scope=row.scope,
                    target_channel_id=row.target_channel_id,
                )
                for row in rows
            ]

    def save(self, record: ChannelRecord) -> ChannelRecord:
        with session_scope() as session:
            row = session.get(ChannelRow, record.id)
            if row is None:
                raise ChannelNotFound()
            row.name = record.name
            row.description = record.description
            row.active = record.active
            row.failure_streak = record.failure_streak
            row.runs_unhealthy = record.runs_unhealthy
            row.domain_id = record.domain_id
            row.updated_at = record.updated_at
            session.flush()
            return _channel_from_row(row)

    def assign_domains(
        self,
        channel_ids: Sequence[str],
        *,
        domain_id: str | None,
        now: datetime,
        bulk: bool = False,
        after: Callable[[Session | None, list[ChannelRecord]], None] | None = None,
    ) -> list[ChannelRecord]:
        ordered_ids = list(channel_ids)
        if not ordered_ids:
            return []
        with session_scope() as session:
            rows = (
                session.scalars(
                    select(ChannelRow)
                    .where(ChannelRow.id.in_(ordered_ids))
                    .order_by(ChannelRow.id.asc())
                    .with_for_update()
                )
                .all()
            )
            by_id = {row.id: row for row in rows}
            missing = [cid for cid in ordered_ids if cid not in by_id]
            if missing:
                if bulk:
                    raise ChannelNotFound(
                        subjects=[{"kind": "channel", "id": cid} for cid in missing]
                    )
                raise ChannelNotFound()
            changed_rows: list[ChannelRow] = []
            for cid in ordered_ids:
                row = by_id[cid]
                if row.domain_id != domain_id:
                    row.domain_id = domain_id
                    row.updated_at = now
                    changed_rows.append(row)
            if changed_rows:
                try:
                    session.flush()
                except IntegrityError as exc:
                    if _is_channel_domain_fk_violation(exc):
                        raise DomainNotFound() from exc
                    raise
            changed_records = [_channel_from_row(row) for row in changed_rows]
            if after is not None:
                after(session, changed_records)
            return [_channel_from_row(by_id[cid]) for cid in ordered_ids]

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
                update(ChannelRow)
                .where(ChannelRow.domain_id == source_domain_id)
                .values(domain_id=target_domain_id, updated_at=now)
            )
            try:
                res = sess.execute(stmt)
                sess.flush()
            except IntegrityError as exc:
                if _is_channel_domain_fk_violation(exc):
                    raise DomainNotFound() from exc
                raise
            return int(res.rowcount or 0)

        if session is not None:
            return _run(session)
        with session_scope() as own_session:
            return _run(own_session)

    @contextmanager
    def lock_channel(
        self, channel_id: str
    ) -> Iterator[tuple[Session | None, ChannelRecord | None]]:
        with session_scope() as session:
            row = session.get(ChannelRow, channel_id, with_for_update=True)
            yield session, None if row is None else _channel_from_row(row)

    def delete(
        self,
        channel_id: str,
        *,
        after: Callable[[Session | None], None] | None = None,
    ) -> bool:
        with session_scope() as session:
            row = session.get(ChannelRow, channel_id, with_for_update=True)
            if row is None:
                return False
            if after is not None:
                after(session)
            session.delete(row)
            return True

    def replace_draft(
        self,
        channel_id: str,
        *,
        base_revision: int,
        graph: dict[str, Any],
        now: datetime,
    ) -> ChannelRecord:
        with session_scope() as session:
            row = _locked_channel(session, channel_id)
            if row.draft_revision != base_revision:
                raise ChannelDraftConflict()
            row.draft_graph = copy.deepcopy(graph)
            row.draft_revision = int(row.draft_revision) + 1
            row.draft_updated_at = now
            row.updated_at = now
            row.draft_trigger_type = _graph_trigger_type(graph)
            row.draft_ahead = True
            _sync_sql_refs(session, channel_id, "draft", graph)
            session.flush()
            return _channel_from_row(row)

    def publish_version(
        self,
        channel_id: str,
        *,
        draft_revision: int,
        published_at: datetime,
        published_by_user_id: str,
    ) -> ChannelVersionRecord:
        with session_scope() as session:
            row = _locked_channel(session, channel_id)
            if row.draft_revision != draft_revision:
                raise ChannelDraftConflict()
            previous = _latest_version(session, channel_id)
            number = previous.number + 1 if previous else 1
            published_graph = copy.deepcopy(dict(row.draft_graph))
            version = ChannelVersionRow(
                channel_id=channel_id,
                number=number,
                graph=published_graph,
                published_at=published_at,
                published_by_user_id=published_by_user_id,
            )
            session.add(version)
            row.updated_at = published_at
            row.published_version_number = number
            row.published_at = published_at
            row.published_trigger_type = _graph_trigger_type(published_graph)
            row.draft_ahead = False
            _sync_sql_refs(session, channel_id, "published", published_graph)
            session.flush()
            return _version_from_row(version)

    def latest_versions(
        self, channel_ids: list[str]
    ) -> dict[str, tuple[int, datetime, str | None]]:
        if not channel_ids:
            return {}
        with session_scope() as session:
            rows = session.execute(
                select(
                    ChannelVersionRow.channel_id,
                    ChannelVersionRow.number,
                    ChannelVersionRow.published_at,
                    ChannelVersionRow.graph,
                )
                .where(ChannelVersionRow.channel_id.in_(channel_ids))
                .distinct(ChannelVersionRow.channel_id)
                .order_by(
                    ChannelVersionRow.channel_id,
                    ChannelVersionRow.number.desc(),
                )
            ).all()
        return {
            str(channel_id): (
                int(number),
                published_at,
                _graph_trigger_type(graph if isinstance(graph, dict) else None),
            )
            for channel_id, number, published_at, graph in rows
        }

    def list_versions(
        self, channel_id: str, *, limit: int, offset: int
    ) -> tuple[list[ChannelVersionRecord], int]:
        with session_scope() as session:
            stmt = select(ChannelVersionRow).where(
                ChannelVersionRow.channel_id == channel_id
            )
            total = int(
                session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
            )
            rows = session.scalars(
                stmt.order_by(ChannelVersionRow.number.desc()).limit(limit).offset(offset)
            ).all()
            return [_version_from_row(row) for row in rows], total

    def get_version(
        self, channel_id: str, number: int
    ) -> ChannelVersionRecord | None:
        with session_scope() as session:
            row = session.get(ChannelVersionRow, (channel_id, number))
            return None if row is None else _version_from_row(row)

    def published_graphs(self, channel_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
        wanted = list(dict.fromkeys(channel_ids))
        if not wanted:
            return {}
        with session_scope() as session:
            rows = session.execute(
                select(ChannelVersionRow.channel_id, ChannelVersionRow.graph)
                .join(
                    ChannelRow,
                    (ChannelRow.id == ChannelVersionRow.channel_id)
                    & (
                        ChannelRow.published_version_number
                        == ChannelVersionRow.number
                    ),
                )
                .where(ChannelVersionRow.channel_id.in_(wanted))
            ).all()
            return {
                str(channel_id): copy.deepcopy(dict(graph))
                for channel_id, graph in rows
            }


_CHANNEL_DOMAIN_FK = "channels_domain_id_fkey"


def _is_channel_domain_fk_violation(exc: BaseException) -> bool:
    orig = getattr(exc, "orig", None)
    if orig is None:
        return False
    code = getattr(orig, "pgcode", None) or getattr(orig, "sqlstate", None)
    if code != "23503":
        return False
    diag = getattr(orig, "diag", None)
    name = getattr(diag, "constraint_name", None) if diag is not None else None
    if not isinstance(name, str) or not name:
        name = getattr(orig, "constraint_name", None)
    return name is None or name == _CHANNEL_DOMAIN_FK


def _latest_version(session: Session, channel_id: str) -> ChannelVersionRecord | None:
    row = session.scalar(select(ChannelVersionRow).where(
        ChannelVersionRow.channel_id == channel_id
    ).order_by(ChannelVersionRow.number.desc()).limit(1))
    return _version_from_row(row) if row is not None else None


def _locked_channel(session: Session, channel_id: str) -> ChannelRow:
    row = session.scalar(
        select(ChannelRow).where(ChannelRow.id == channel_id).with_for_update()
    )
    if row is None:
        raise ChannelNotFound()
    return row


_memory_singleton: MemoryChannelStore | None = None
_memory_lock = threading.Lock()


@lru_cache
def get_channel_store() -> MemoryChannelStore | SqlChannelStore:
    settings = get_settings()
    if settings.store_backend == "memory":
        global _memory_singleton
        with _memory_lock:
            if _memory_singleton is None:
                _memory_singleton = MemoryChannelStore()
            return _memory_singleton
    return SqlChannelStore()


def reset_channel_store() -> None:
    global _memory_singleton
    with _memory_lock:
        _memory_singleton = None
    get_channel_store.cache_clear()


def any_live_channel_graph(
    predicate: Callable[[dict[str, Any] | None], bool],
    *,
    exclude_channel_id: str | None = None,
) -> bool:
    """True when a channel draft or its latest published graph matches ``predicate``."""
    store = get_channel_store()
    offset = 0
    while True:
        rows, total = store.list_channels(q=None, active=None, limit=200, offset=offset)
        for row in rows:
            if exclude_channel_id is not None and row.id == exclude_channel_id:
                continue
            if predicate(row.draft_graph):
                return True
            versions, _version_total = store.list_versions(row.id, limit=1, offset=0)
            if versions and predicate(versions[0].graph):
                return True
        offset += len(rows)
        if not rows or offset >= total:
            return False
