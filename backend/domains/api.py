"""Published Business Domain lookup surface.

Entity and Channel call these operations.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from backend.domains.errors import DomainNotFound
from backend.domains.records import DomainRecord
from backend.domains.store import get_domain_store

__all__ = [
    "DomainBreadcrumb",
    "DomainNotFound",
    "DomainRef",
    "DomainTreeEntry",
    "expand_domain_ids",
    "list_domains_depth_first",
    "read_domain_refs_batch",
    "require_domain_exists",
]


@dataclass(frozen=True, slots=True)
class DomainBreadcrumb:
    id: str
    name: str


@dataclass(frozen=True, slots=True)
class DomainRef:
    id: str
    name: str
    path: tuple[DomainBreadcrumb, ...]


@dataclass(frozen=True, slots=True)
class DomainTreeEntry:
    id: str
    name: str
    description: str | None
    parent_id: str | None
    path: tuple[DomainBreadcrumb, ...]


def require_domain_exists(domain_id: str) -> DomainRecord:
    record = get_domain_store().get(domain_id)
    if record is None:
        raise DomainNotFound()
    return record


def expand_domain_ids(
    domain_id: str, *, include_subdomains: bool = True
) -> frozenset[str]:
    all_records = get_domain_store().list_all()
    by_id = {rec.id: rec for rec in all_records}
    if domain_id not in by_id:
        return frozenset()
    if not include_subdomains:
        return frozenset({domain_id})
    children: dict[str | None, list[str]] = {}
    for rec in all_records:
        children.setdefault(rec.parent_id, []).append(rec.id)
    collected: set[str] = set()
    stack = [domain_id]
    while stack:
        current = stack.pop()
        if current in collected:
            continue
        collected.add(current)
        stack.extend(children.get(current, []))
    return frozenset(collected)


def read_domain_refs_batch(domain_ids: Iterable[str]) -> dict[str, DomainRef]:
    needed = {did for did in domain_ids if did}
    if not needed:
        return {}
    all_records = get_domain_store().list_all()
    by_id = {rec.id: rec for rec in all_records}
    result: dict[str, DomainRef] = {}
    for did in needed:
        node = by_id.get(did)
        if node is None:
            continue
        chain: list[DomainBreadcrumb] = []
        cursor: DomainRecord | None = node
        visited: set[str] = set()
        while cursor is not None and cursor.id not in visited:
            visited.add(cursor.id)
            chain.append(DomainBreadcrumb(id=cursor.id, name=cursor.name))
            cursor = by_id.get(cursor.parent_id) if cursor.parent_id else None
        chain.reverse()
        result[did] = DomainRef(id=node.id, name=node.name, path=tuple(chain))
    return result


def list_domains_depth_first() -> list[DomainTreeEntry]:
    all_records = get_domain_store().list_all()
    if not all_records:
        return []
    children: dict[str | None, list[DomainRecord]] = {}
    for rec in all_records:
        children.setdefault(rec.parent_id, []).append(rec)
    for siblings in children.values():
        siblings.sort(key=lambda r: (r.sort_order, r.name_key, r.id))

    result: list[DomainTreeEntry] = []
    stack: list[tuple[DomainRecord, tuple[DomainBreadcrumb, ...]]] = []
    for root in reversed(children.get(None, [])):
        stack.append((root, (DomainBreadcrumb(id=root.id, name=root.name),)))

    visited: set[str] = set()
    while stack:
        node, path = stack.pop()
        if node.id in visited:
            continue
        visited.add(node.id)
        result.append(
            DomainTreeEntry(
                id=node.id,
                name=node.name,
                description=node.description,
                parent_id=node.parent_id,
                path=path,
            )
        )
        for child in reversed(children.get(node.id, [])):
            stack.append(
                (child, path + (DomainBreadcrumb(id=child.id, name=child.name),))
            )
    return result
