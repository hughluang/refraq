"""Business Domain use cases, tree aggregation, and panorama port."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, TypedDict
import unicodedata

from backend.admin.audit import persist_audit_event
from backend.core.time import utc_now
from backend.tags.domain_store import get_domain_store
from backend.tags.errors import (
    DomainDescriptionInvalid,
    DomainNameInvalid,
    DomainNotFound,
    TagNameInvalid,
)
from backend.tags.ids import new_domain_id
from backend.tags.names import enforce_tag_name
from backend.tags.records import DomainRecord

__all__ = [
    "DomainPanoramaPayload",
    "DomainPanoramaPort",
    "DomainTreeNode",
    "DomainUsagePort",
    "bind_domain_panorama_port",
    "bind_domain_usage_port",
    "create_domain",
    "delete_domain",
    "get_domain",
    "get_domain_panorama",
    "list_domain_tree",
    "update_domain",
]

_DESC_RAW_MAX = 256
_DESC_MAX = 200


class DomainUsagePort(Protocol):
    def domain_usage(self, domain_id: str) -> tuple[int, int]: ...

    def domain_counts_for_user(
        self, user: Any
    ) -> tuple[dict[str, tuple[int, int]], tuple[int, int]]: ...


class DomainPanoramaPayload(TypedDict):
    entities: list[dict[str, Any]]
    channels: list[dict[str, Any]]
    edges: list[dict[str, str]]
    entity_references: list[dict[str, Any]]
    channel_calls: list[dict[str, str]]


class DomainPanoramaPort(Protocol):
    def build_panorama(
        self,
        user: Any,
        *,
        domain_ids: frozenset[str],
        include_entities: bool,
        include_channels: bool,
    ) -> DomainPanoramaPayload: ...


_usage_port: DomainUsagePort | None = None
_panorama_port: DomainPanoramaPort | None = None


def bind_domain_usage_port(port: DomainUsagePort | None) -> None:
    global _usage_port
    _usage_port = port


def bind_domain_panorama_port(port: DomainPanoramaPort | None) -> None:
    global _panorama_port
    _panorama_port = port


def _enforce_name(raw: str) -> tuple[str, str]:
    try:
        return enforce_tag_name(raw)
    except TagNameInvalid:
        raise DomainNameInvalid() from None


def _enforce_description(raw: str | None) -> str | None:
    if raw is None:
        return None
    if len(raw) > _DESC_RAW_MAX:
        raise DomainDescriptionInvalid()
    trimmed = raw.strip()
    if trimmed == "":
        return None
    if len(trimmed) > _DESC_MAX:
        raise DomainDescriptionInvalid()
    if any(unicodedata.category(ch) == "Cc" for ch in trimmed):
        raise DomainDescriptionInvalid()
    return trimmed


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
    sort_order: int = 0,
    actor_user_id: str | None,
    actor_token_id: str | None,
) -> DomainRecord:
    display, comparison = _enforce_name(name)
    desc = _enforce_description(description)
    now = utc_now()
    record = DomainRecord(
        id=new_domain_id(),
        name=display,
        name_key=comparison,
        description=desc,
        parent_id=parent_id,
        sort_order=sort_order,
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
    sort_order: int | None,
    sort_order_set: bool,
    actor_user_id: str | None,
    actor_token_id: str | None,
) -> DomainRecord:
    before = get_domain(domain_id)

    def apply(current: DomainRecord) -> DomainRecord:
        new_name = current.name
        new_key = current.name_key
        new_desc = current.description
        new_parent = current.parent_id
        new_sort = current.sort_order
        if name_set:
            if name is None:
                raise DomainNameInvalid()
            new_name, new_key = _enforce_name(name)
        if description_set:
            new_desc = _enforce_description(description)
        if parent_id_set:
            new_parent = parent_id
        if sort_order_set and sort_order is not None:
            new_sort = sort_order
        if (
            new_name == current.name
            and new_key == current.name_key
            and new_desc == current.description
            and new_parent == current.parent_id
            and new_sort == current.sort_order
        ):
            return current
        return DomainRecord(
            id=current.id,
            name=new_name,
            name_key=new_key,
            description=new_desc,
            parent_id=new_parent,
            sort_order=new_sort,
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

    def build_node(
        rec: DomainRecord, depth: int, ancestors: tuple[dict[str, str], ...]
    ) -> DomainTreeNode:
        path = ancestors + ({"id": rec.id, "name": rec.name},)
        children = tuple(
            build_node(child, depth + 1, path)
            for child in by_parent.get(rec.id, [])
        )
        direct_ent, direct_chn = counts_by_domain.get(rec.id, (0, 0))
        total_ent = direct_ent + sum(c.entity_count for c in children)
        total_chn = direct_chn + sum(c.channel_count for c in children)
        return DomainTreeNode(
            record=rec,
            depth=depth,
            path=path,
            direct_entity_count=direct_ent,
            direct_channel_count=direct_chn,
            entity_count=total_ent,
            channel_count=total_chn,
            children=children,
        )

    roots = [build_node(root, 1, ()) for root in by_parent.get(None, [])]
    return roots, uncategorized[0], uncategorized[1]


def get_domain_panorama(
    domain_id: str,
    *,
    user: Any,
    include_subdomains: bool,
    include_entities: bool,
    include_channels: bool,
) -> dict[str, Any]:
    all_records = get_domain_store().list_all()
    by_id = {rec.id: rec for rec in all_records}
    root = by_id.get(domain_id)
    if root is None:
        raise DomainNotFound()

    # Build path & subdomains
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
    subdomains: list[DomainRecord] = []
    if include_subdomains:
        def _collect_descendants(parent_id: str) -> None:
            children = sorted(
                children_map.get(parent_id, []),
                key=lambda r: (r.sort_order, r.name, r.id),
            )
            for child in children:
                if child.id in domain_ids:
                    continue
                domain_ids.add(child.id)
                subdomains.append(child)
                _collect_descendants(child.id)

        _collect_descendants(domain_id)

    entities: list[dict[str, Any]] = []
    channels: list[dict[str, Any]] = []
    edges: list[dict[str, str]] = []
    entity_references: list[dict[str, Any]] = []
    channel_calls: list[dict[str, str]] = []
    if _panorama_port is not None:
        built = _panorama_port.build_panorama(
            user,
            domain_ids=frozenset(domain_ids),
            include_entities=include_entities,
            include_channels=include_channels,
        )
        entities = built["entities"]
        channels = built["channels"]
        edges = built["edges"]
        entity_references = built["entity_references"]
        channel_calls = built["channel_calls"]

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
        "subdomains": subdomains,
        "entities": entities,
        "channels": channels,
        "edges": edges,
        "entity_references": entity_references,
        "channel_calls": channel_calls,
    }
