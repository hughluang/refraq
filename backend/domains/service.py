"""Business Domain use cases, tree aggregation, relations, couplings, and transfer."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Protocol, TypedDict

from backend.admin.audit import persist_audit_event
from backend.core.time import utc_now
from backend.domains.errors import DomainNameInvalid, DomainNotFound
from backend.domains.ids import new_domain_id
from backend.domains.names import enforce_domain_description, enforce_domain_name
from backend.domains.records import DomainRecord
from backend.domains.store import get_domain_store

__all__ = [
    "DomainRelationsPayload",
    "DomainRelationsPort",
    "DomainTransferPort",
    "DomainTreeNode",
    "DomainUsagePort",
    "LandscapeActivity",
    "LandscapeAsset",
    "LandscapeAssetStatus",
    "LandscapeEdge",
    "LandscapeEdgeKind",
    "bind_domain_relations_port",
    "bind_domain_transfer_port",
    "bind_domain_usage_port",
    "create_domain",
    "delete_domain",
    "get_domain",
    "get_domain_couplings",
    "get_domain_relations_port",
    "get_domain_relations",
    "list_domain_tree",
    "reorder_domains",
    "transfer_domain",
    "update_domain",
]


class DomainUsagePort(Protocol):
    def domain_usage(self, domain_id: str) -> tuple[int, int]: ...

    def domain_counts_for_user(
        self, user: Any
    ) -> tuple[dict[str, tuple[int, int]], tuple[int, int]]: ...


class DomainRelationsPayload(TypedDict):
    entities: list[dict[str, Any]]
    channels: list[dict[str, Any]]
    edges: list[dict[str, str]]
    entity_references: list[dict[str, Any]]
    channel_calls: list[dict[str, str]]
    isolated_entity_count: int
    isolated_channel_count: int


type LandscapeAssetStatus = Literal[
    "serving", "not_serving", "active", "inactive", "draft"
]


class LandscapeAsset(TypedDict):
    id: str
    name: str
    description: str | None
    kind: Literal["entity", "channel"]
    domain_id: str | None
    status: LandscapeAssetStatus


class LandscapeActivity(TypedDict):
    id: str
    calls_7d: int
    row_estimate: int | None
    runs_7d: int
    rows_written_7d: int


type LandscapeEdgeKind = Literal["reference", "read", "write", "call"]


class LandscapeEdge(TypedDict):
    source: str
    target: str
    kind: LandscapeEdgeKind
    attributes: list[str]


class DomainRelationsPort(Protocol):
    def build_relations(
        self,
        user: Any,
        *,
        domain_ids: frozenset[str],
        include_entities: bool,
        include_channels: bool,
        include_isolated: bool,
    ) -> DomainRelationsPayload: ...

    def build_couplings(
        self,
        user: Any,
        *,
        include_entities: bool,
        include_channels: bool,
    ) -> list[dict[str, Any]]: ...

    def build_landscape(
        self,
        user: Any,
        *,
        include_entities: bool,
        include_channels: bool,
    ) -> tuple[list[LandscapeAsset], list[LandscapeEdge]]: ...

    def build_landscape_activity(
        self,
        user: Any,
        *,
        include_entities: bool,
        include_channels: bool,
    ) -> list[LandscapeActivity]: ...


class DomainTransferPort(Protocol):
    def reassign_entities(
        self,
        source_domain_id: str,
        target_domain_id: str | None,
        now: datetime,
        session: Any = None,
    ) -> int: ...

    def reassign_channels(
        self,
        source_domain_id: str,
        target_domain_id: str | None,
        now: datetime,
        session: Any = None,
    ) -> int: ...

    def domain_usage_on(
        self, domain_id: str, session: Any = None
    ) -> tuple[int, int]: ...


_usage_port: DomainUsagePort | None = None
_relations_port: DomainRelationsPort | None = None
_transfer_port: DomainTransferPort | None = None


def bind_domain_usage_port(port: DomainUsagePort | None) -> None:
    global _usage_port
    _usage_port = port


def bind_domain_relations_port(port: DomainRelationsPort | None) -> None:
    global _relations_port
    _relations_port = port


def get_domain_relations_port() -> DomainRelationsPort:
    if _relations_port is None:
        raise RuntimeError("Domain relations port is not bound")
    return _relations_port


def bind_domain_transfer_port(port: DomainTransferPort | None) -> None:
    global _transfer_port
    _transfer_port = port


@dataclass(frozen=True, slots=True)
class DomainTreeNode:
    record: DomainRecord
    depth: int
    path: tuple[dict[str, str], ...]
    direct_entity_count: int
    direct_channel_count: int
    entity_count: int
    channel_count: int
    children: tuple[DomainTreeNode, ...]


def create_domain(
    *,
    name: str,
    description: str | None,
    parent_id: str | None,
    actor_user_id: str | None,
    actor_token_id: str | None,
) -> DomainRecord:
    display, comparison = enforce_domain_name(name)
    desc = enforce_domain_description(description)
    now = utc_now()
    record = DomainRecord(
        id=new_domain_id(),
        name=display,
        name_key=comparison,
        description=desc,
        parent_id=parent_id,
        sort_order=0,
        created_at=now,
        updated_at=now,
    )
    created = get_domain_store().create(record)
    persist_audit_event(
        actor_user_id=actor_user_id,
        actor_token_id=actor_token_id,
        resource_type="domain",
        resource_id=created.id,
        action="create",
        result="success",
        detail={"name": created.name, "parent_id": created.parent_id},
    )
    return created


def get_domain(domain_id: str) -> DomainRecord:
    record = get_domain_store().get(domain_id)
    if record is None:
        raise DomainNotFound()
    return record


def update_domain(
    domain_id: str,
    *,
    name: str | None,
    name_set: bool,
    description: str | None,
    description_set: bool,
    parent_id: str | None,
    parent_id_set: bool,
    actor_user_id: str | None,
    actor_token_id: str | None,
) -> DomainRecord:
    before = get_domain(domain_id)

    def apply(current: DomainRecord) -> DomainRecord:
        new_name = current.name
        new_key = current.name_key
        new_desc = current.description
        new_parent = current.parent_id
        if name_set:
            if name is None:
                raise DomainNameInvalid()
            new_name, new_key = enforce_domain_name(name)
        if description_set:
            new_desc = enforce_domain_description(description)
        if parent_id_set:
            new_parent = parent_id
        if (
            new_name == current.name
            and new_key == current.name_key
            and new_desc == current.description
            and new_parent == current.parent_id
        ):
            return current
        return DomainRecord(
            id=current.id,
            name=new_name,
            name_key=new_key,
            description=new_desc,
            parent_id=new_parent,
            sort_order=current.sort_order,
            created_at=current.created_at,
            updated_at=utc_now(),
        )

    updated = get_domain_store().update(domain_id, apply)
    if updated != before:
        persist_audit_event(
            actor_user_id=actor_user_id,
            actor_token_id=actor_token_id,
            resource_type="domain",
            resource_id=updated.id,
            action="update",
            result="success",
            detail={"name": updated.name, "parent_id": updated.parent_id},
        )
    return updated


def delete_domain(
    domain_id: str,
    *,
    actor_user_id: str | None,
    actor_token_id: str | None,
) -> None:
    record = get_domain(domain_id)

    def usage_counts(did: str) -> tuple[int, int]:
        if _usage_port is None:
            return (0, 0)
        return _usage_port.domain_usage(did)

    get_domain_store().delete(domain_id, usage_counts=usage_counts)
    persist_audit_event(
        actor_user_id=actor_user_id,
        actor_token_id=actor_token_id,
        resource_type="domain",
        resource_id=record.id,
        action="delete",
        result="success",
        detail={"name": record.name},
    )


def reorder_domains(
    *,
    parent_id: str | None,
    ordered_ids: list[str],
    actor_user_id: str | None,
    actor_token_id: str | None,
) -> list[DomainRecord]:
    reordered = get_domain_store().reorder(
        parent_id=parent_id, ordered_ids=ordered_ids
    )
    persist_audit_event(
        actor_user_id=actor_user_id,
        actor_token_id=actor_token_id,
        resource_type="domain",
        resource_id=parent_id or "root",
        action="reorder",
        result="success",
        detail={"parent_id": parent_id, "ordered_ids": ordered_ids},
    )
    return reordered


def transfer_domain(
    domain_id: str,
    *,
    target_domain_id: str | None,
    move_subdomains: bool,
    move_entities: bool,
    move_channels: bool,
    delete_source: bool,
    actor_user_id: str | None,
    actor_token_id: str | None,
) -> dict[str, int | bool]:
    def _reassign_entities(
        src: str, tgt: str | None, now: datetime, session: Any
    ) -> int:
        if _transfer_port is None:
            return 0
        return _transfer_port.reassign_entities(src, tgt, now, session)

    def _reassign_channels(
        src: str, tgt: str | None, now: datetime, session: Any
    ) -> int:
        if _transfer_port is None:
            return 0
        return _transfer_port.reassign_channels(src, tgt, now, session)

    def _usage_counts(did: str, session: Any) -> tuple[int, int]:
        if _transfer_port is not None:
            return _transfer_port.domain_usage_on(did, session)
        if _usage_port is not None:
            return _usage_port.domain_usage(did)
        return (0, 0)

    def _on_committed(
        session: Any,
        moved_subdomains: int,
        moved_entities: int,
        moved_channels: int,
        deleted: bool,
    ) -> None:
        persist_audit_event(
            actor_user_id=actor_user_id,
            actor_token_id=actor_token_id,
            resource_type="domain",
            resource_id=domain_id,
            action="transfer",
            result="success",
            detail={
                "target_domain_id": target_domain_id,
                "move_subdomains": move_subdomains,
                "move_entities": move_entities,
                "move_channels": move_channels,
                "delete_source": delete_source,
                "moved_subdomain_count": moved_subdomains,
                "moved_entity_count": moved_entities,
                "moved_channel_count": moved_channels,
                "deleted": deleted,
            },
            session=session,
        )

    moved_subdomains, moved_entities, moved_channels, deleted = (
        get_domain_store().transfer(
            domain_id,
            target_domain_id=target_domain_id,
            move_subdomains=move_subdomains,
            move_entities=move_entities,
            move_channels=move_channels,
            delete_source=delete_source,
            reassign_entities=_reassign_entities,
            reassign_channels=_reassign_channels,
            usage_counts=_usage_counts,
            on_committed=_on_committed,
        )
    )
    return {
        "moved_subdomain_count": moved_subdomains,
        "moved_entity_count": moved_entities,
        "moved_channel_count": moved_channels,
        "deleted": deleted,
    }


def list_domain_tree(
    user: Any,
) -> tuple[list[DomainTreeNode], int, int]:
    records = get_domain_store().list_all()
    if _usage_port is not None:
        counts_by_domain, uncategorized = _usage_port.domain_counts_for_user(user)
    else:
        counts_by_domain, uncategorized = {}, (0, 0)

    by_parent: dict[str | None, list[DomainRecord]] = {}
    for rec in records:
        by_parent.setdefault(rec.parent_id, []).append(rec)

    visit_order: list[tuple[DomainRecord, int, tuple[dict[str, str], ...]]] = []
    stack: list[tuple[DomainRecord, int, tuple[dict[str, str], ...]]] = [
        (root, 1, ()) for root in reversed(by_parent.get(None, []))
    ]
    visited: set[str] = set()
    while stack:
        rec, depth, ancestors = stack.pop()
        if rec.id in visited:
            continue
        visited.add(rec.id)
        path = ancestors + ({"id": rec.id, "name": rec.name},)
        visit_order.append((rec, depth, path))
        for child in reversed(by_parent.get(rec.id, [])):
            stack.append((child, depth + 1, path))

    built_by_id: dict[str, DomainTreeNode] = {}
    for rec, depth, path in reversed(visit_order):
        children = tuple(
            built_by_id[child.id]
            for child in by_parent.get(rec.id, [])
            if child.id in built_by_id
        )
        direct_ent, direct_chn = counts_by_domain.get(rec.id, (0, 0))
        total_ent = direct_ent + sum(c.entity_count for c in children)
        total_chn = direct_chn + sum(c.channel_count for c in children)
        built_by_id[rec.id] = DomainTreeNode(
            record=rec,
            depth=depth,
            path=path,
            direct_entity_count=direct_ent,
            direct_channel_count=direct_chn,
            entity_count=total_ent,
            channel_count=total_chn,
            children=children,
        )

    roots = [
        built_by_id[root.id]
        for root in by_parent.get(None, [])
        if root.id in built_by_id
    ]
    return roots, uncategorized[0], uncategorized[1]


def get_domain_relations(
    domain_id: str,
    *,
    user: Any,
    include_subdomains: bool,
    include_entities: bool,
    include_channels: bool,
    include_isolated: bool,
) -> dict[str, Any]:
    all_records = get_domain_store().list_all()
    by_id = {rec.id: rec for rec in all_records}
    root = by_id.get(domain_id)
    if root is None:
        raise DomainNotFound()

    chain: list[dict[str, str]] = []
    cursor: DomainRecord | None = root
    visited: set[str] = set()
    while cursor is not None and cursor.id not in visited:
        visited.add(cursor.id)
        chain.append({"id": cursor.id, "name": cursor.name})
        cursor = by_id.get(cursor.parent_id) if cursor.parent_id else None
    chain.reverse()

    children_map: dict[str | None, list[DomainRecord]] = {}
    for rec in all_records:
        children_map.setdefault(rec.parent_id, []).append(rec)

    domain_ids: set[str] = {domain_id}
    if include_subdomains:
        stack = list(children_map.get(domain_id, []))
        while stack:
            child = stack.pop()
            if child.id in domain_ids:
                continue
            domain_ids.add(child.id)
            stack.extend(children_map.get(child.id, []))

    entities: list[dict[str, Any]] = []
    channels: list[dict[str, Any]] = []
    edges: list[dict[str, str]] = []
    entity_references: list[dict[str, Any]] = []
    channel_calls: list[dict[str, str]] = []
    isolated_entity_count = 0
    isolated_channel_count = 0

    if _relations_port is not None:
        built = _relations_port.build_relations(
            user,
            domain_ids=frozenset(domain_ids),
            include_entities=include_entities,
            include_channels=include_channels,
            include_isolated=include_isolated,
        )
        entities = built["entities"]
        channels = built["channels"]
        edges = built["edges"]
        entity_references = built["entity_references"]
        channel_calls = built["channel_calls"]
        isolated_entity_count = built["isolated_entity_count"]
        isolated_channel_count = built["isolated_channel_count"]

    for ent in entities:
        did = ent.get("domain_id")
        dom_rec = by_id.get(did) if isinstance(did, str) else None
        ent["domain"] = (
            {"id": dom_rec.id, "name": dom_rec.name}
            if dom_rec is not None
            else None
        )

    for ch in channels:
        did = ch.get("domain_id")
        dom_rec = by_id.get(did) if isinstance(did, str) else None
        ch["domain"] = (
            {"id": dom_rec.id, "name": dom_rec.name}
            if dom_rec is not None
            else None
        )

    return {
        "domain": root,
        "path": chain,
        "entities": entities,
        "channels": channels,
        "edges": edges,
        "entity_references": entity_references,
        "channel_calls": channel_calls,
        "isolated_entity_count": isolated_entity_count,
        "isolated_channel_count": isolated_channel_count,
    }


def get_domain_couplings(
    *,
    user: Any,
    include_entities: bool,
    include_channels: bool,
) -> list[dict[str, Any]]:
    if _relations_port is None:
        return []
    return _relations_port.build_couplings(
        user,
        include_entities=include_entities,
        include_channels=include_channels,
    )
