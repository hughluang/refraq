"""Published Data Channel -> Business Entity reference projection.

``project_graph`` reads a channel graph and returns explicit entity ids plus
SQL relation names. It does not query Business Entity. ``resolve`` loads those
projections and binds relation names to entities that exist now.

``ChannelEntityLinks`` is the adapter composition binds to the Entity channel-link
port. Entity never imports this module.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from backend.admin.deps import resolve_user_permissions
from backend.admin.role_store import get_role_store
from backend.admin.user_store import UserRecord
from backend.channel.schedules import schedule_key_for
from backend.channel.sql_table_refs import dataset_aliases_of, extract_sql_table_refs
from backend.channel.store import (
    ChannelCallRef,
    get_channel_store,
)
from backend.channel.subject_displays import channel_subject_displays
from backend.entity.channel_links import (
    EntityChannelLinkSummary,
    EntityChannelLinkTarget,
)
from backend.entity.heads import (
    resolve_entity_ids_by_table_names,
    resolve_relation_names_by_entity_ids,
)
from backend.worker.schedules import get_schedule_store

__all__ = [
    "ChannelCallRef",
    "ChannelEntityEdge",
    "ChannelEntityLinks",
    "Projection",
    "effective_call_refs",
    "project_graph",
    "resolve",
]

_EXPLICIT_READ = frozenset({"read.entity", "read.changes", "volume.changes_dataset"})
_SQL_NODES = frozenset({"read.sql", "volume.dataset_query"})
ScopeName = Literal["effective", "published", "draft"]


@dataclass(frozen=True, slots=True)
class Projection:
    """References found in one graph, before any entity lookup."""

    explicit: frozenset[tuple[str, str]]
    sql: frozenset[tuple[str, str]]


@dataclass(frozen=True, slots=True)
class ChannelEntityEdge:
    channel_id: str
    entity_id: str
    role: str
    source: Literal["explicit", "sql"]
    scope: str


def project_graph(graph: Mapping[str, object] | None) -> Projection:
    """Extract explicit entity ids and entity-database SQL relation names.

    Bad SQL contributes nothing. This function never reads the entity store.
    """
    nodes = _nodes(graph)
    explicit: set[tuple[str, str]] = set()
    sql: set[tuple[str, str]] = set()
    for node in nodes:
        node_type = node.get("type")
        config = node.get("config")
        if not isinstance(node_type, str) or not isinstance(config, Mapping):
            continue
        entity_id = config.get("entity_id")
        if isinstance(entity_id, str) and entity_id:
            if node_type == "write.entity":
                explicit.add((entity_id, "write"))
            elif node_type in _EXPLICIT_READ:
                explicit.add((entity_id, "read"))
        if node_type not in _SQL_NODES:
            continue
        source = config.get("source")
        if not isinstance(source, Mapping) or source.get("kind") != "entity":
            continue
        statement = config.get("sql")
        if not isinstance(statement, str) or not statement.strip():
            continue
        sql |= extract_sql_table_refs(
            statement,
            dataset_aliases=dataset_aliases_of(config),
            allow_writes=node_type == "read.sql",
        )
    return Projection(explicit=frozenset(explicit), sql=frozenset(sql))


def resolve(
    *,
    channel_ids: Sequence[str] | None = None,
    entity_ids: Sequence[str] | None = None,
    scope: ScopeName = "effective",
) -> list[ChannelEntityEdge]:
    """Return deduped entity edges for the requested channels, entities, and scope.

    Explicit rows are returned as stored. SQL rows appear only when the relation
    name currently belongs to a Business Entity. When both name the same entity
    and role, the edge source is ``explicit``.
    """
    if channel_ids is not None and len(channel_ids) == 0:
        return []
    if entity_ids is not None and len(entity_ids) == 0:
        return []
    store = get_channel_store()
    channel_list = None if channel_ids is None else list(channel_ids)
    entity_list = None if entity_ids is None else list(entity_ids)
    if scope == "effective":
        explicit_refs = store.list_effective_entity_refs(
            channel_ids=channel_list,
            entity_ids=entity_list,
        )
    else:
        explicit_refs = store.list_entity_refs(
            scope=scope,
            channel_ids=channel_list,
            entity_ids=entity_list,
        )
    table_names = _table_names_for(entity_list)
    if scope == "effective":
        sql_refs = store.list_effective_sql_table_refs(
            channel_ids=channel_list,
            table_names=table_names,
        )
    else:
        sql_refs = store.list_sql_table_refs(
            scope=scope,
            channel_ids=channel_list,
            table_names=table_names,
        )
    bound = resolve_entity_ids_by_table_names([ref.table_name for ref in sql_refs])
    found: dict[tuple[str, str, str], ChannelEntityEdge] = {}
    for ref in explicit_refs:
        _prefer(
            found,
            ChannelEntityEdge(
                channel_id=ref.channel_id,
                entity_id=ref.entity_id,
                role=ref.role,
                source="explicit",
                scope=ref.scope,
            ),
        )
    for ref in sql_refs:
        entity_id = bound.get(ref.table_name)
        if entity_id is None:
            continue
        _prefer(
            found,
            ChannelEntityEdge(
                channel_id=ref.channel_id,
                entity_id=entity_id,
                role=ref.role,
                source="sql",
                scope=ref.scope,
            ),
        )
    return sorted(
        found.values(),
        key=lambda edge: (edge.channel_id, edge.scope, edge.entity_id, edge.role),
    )


def effective_call_refs(
    *,
    channel_ids: Sequence[str] | None = None,
    target_channel_ids: Sequence[str] | None = None,
) -> list[ChannelCallRef]:
    """Return channel-call refs under effective scope (published if published, else draft)."""
    return get_channel_store().list_effective_call_refs(
        channel_ids=channel_ids,
        target_channel_ids=target_channel_ids,
    )


class ChannelEntityLinks:
    """Effective write and read channels for Entity list and detail.

    ``channel:read`` is decided here. Without it, every target is unnamed and
    inaccessible. With it, a channel that still exists carries its name; a
    missing channel stays inaccessible.

    Schedule cadence is attached only to an explicit ``write.entity`` edge.
    A write that exists only as entity-database SQL does not feed Freshness.
    """

    def links_for_entities(
        self, entity_ids: list[str], *, user: UserRecord | None
    ) -> dict[str, EntityChannelLinkSummary]:
        edges = resolve(entity_ids=entity_ids, scope="effective") if entity_ids else []
        grouped = _group_edges(entity_ids, edges)
        can_read = (
            user is not None
            and "channel:read" in resolve_user_permissions(user, get_role_store())
        )
        names: dict[str, str] = {}
        if can_read and entity_ids:
            ordered: list[str] = []
            seen: set[str] = set()
            for entity_id in entity_ids:
                for edge in (*grouped[entity_id][0], *grouped[entity_id][1]):
                    if edge.channel_id not in seen:
                        seen.add(edge.channel_id)
                        ordered.append(edge.channel_id)
            for item in channel_subject_displays(ordered):
                names[item.id] = item.name

        explicit_writers = {
            edge.channel_id
            for edge in edges
            if edge.role == "write" and edge.source == "explicit"
        }
        write_cadence: dict[str, int | None] = {}
        if explicit_writers:
            by_key = {
                record.key: record for record in get_schedule_store().list_enabled()
            }
            for channel_id in explicit_writers:
                record = by_key.get(schedule_key_for(channel_id))
                if record is not None:
                    write_cadence[channel_id] = record.interval_seconds

        def targets(
            items: tuple[ChannelEntityEdge, ...],
            *,
            include_cadence: bool,
        ) -> tuple[EntityChannelLinkTarget, ...]:
            built: list[EntityChannelLinkTarget] = []
            for edge in items:
                cadence = (
                    write_cadence.get(edge.channel_id)
                    if include_cadence and edge.source == "explicit"
                    else None
                )
                name = names.get(edge.channel_id) if can_read else None
                built.append(
                    EntityChannelLinkTarget(
                        channel_id=edge.channel_id,
                        name=None if name is None else name,
                        inaccessible=name is None,
                        schedule_interval_seconds=cadence,
                        sql_only=edge.source == "sql",
                    )
                )
            return tuple(built)

        return {
            entity_id: EntityChannelLinkSummary(
                writes=targets(grouped[entity_id][0], include_cadence=True),
                reads=targets(grouped[entity_id][1], include_cadence=False),
            )
            for entity_id in entity_ids
        }


def _nodes(graph: Mapping[str, object] | None) -> list[Mapping[str, object]]:
    if not isinstance(graph, Mapping):
        return []
    nodes = graph.get("nodes")
    if not isinstance(nodes, list):
        return []
    return [node for node in nodes if isinstance(node, Mapping)]


def _table_names_for(entity_ids: list[str] | None) -> list[str] | None:
    if entity_ids is None:
        return None
    names: list[str] = []
    for relation_names in resolve_relation_names_by_entity_ids(entity_ids).values():
        names.extend(relation_names)
    return names


def _prefer(
    found: dict[tuple[str, str, str], ChannelEntityEdge],
    edge: ChannelEntityEdge,
) -> None:
    key = (edge.channel_id, edge.entity_id, edge.role)
    if key not in found:
        found[key] = edge


def _group_edges(
    entity_ids: list[str],
    edges: Sequence[ChannelEntityEdge],
) -> dict[str, tuple[tuple[ChannelEntityEdge, ...], tuple[ChannelEntityEdge, ...]]]:
    writes: dict[str, list[ChannelEntityEdge]] = {entity_id: [] for entity_id in entity_ids}
    reads: dict[str, list[ChannelEntityEdge]] = {entity_id: [] for entity_id in entity_ids}
    for edge in edges:
        if edge.role == "write":
            writes[edge.entity_id].append(edge)
        else:
            reads[edge.entity_id].append(edge)
    return {
        entity_id: (tuple(writes[entity_id]), tuple(reads[entity_id]))
        for entity_id in entity_ids
    }
