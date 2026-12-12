"""Published read port: a Business Entity's current head shape.

Data Channel validates write and read nodes against this shape. It does not
import Entity stores or version records.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from backend.entity.attribute_type import resolve
from backend.entity.state import derive_entity_state
from backend.entity.store import EntityReferenceAttr, get_entity_store
from backend.entity.table_name import (
    compose_physical_table_name,
    physical_table_name,
    published_attributes,
)

__all__ = [
    "EntityHeadShape",
    "EntityReferenceAttr",
    "HeadAttribute",
    "get_entity_head",
    "list_current_reference_attrs",
    "resolve_entity_ids_by_table_names",
    "resolve_relation_names_by_entity_ids",
]

_PHYSICAL_RELATION = re.compile(r"^.+__v[0-9]+__([0-9a-f]{16})$")
_PHYSICAL_PARTS = re.compile(r"^(.+)__v([0-9]+)__([0-9a-f]{16})$")


@dataclass(frozen=True, slots=True)
class HeadAttribute:
    name: str
    unique: bool
    business_key: bool
    value_type: str
    operators: tuple[str, ...] = ()
    sortable: bool = True


@dataclass(frozen=True, slots=True)
class EntityHeadShape:
    attributes: tuple[HeadAttribute, ...]


def get_entity_head(entity_id: str) -> EntityHeadShape | None:
    """Return the latest published head, or None when the entity has no head."""
    store = get_entity_store()
    entity = store.get_entity(entity_id)
    if entity is None:
        return None
    version = derive_entity_state(entity, store.list_all_versions(entity_id)).metadata_head
    if version is None:
        return None
    attributes = []
    for attr in published_attributes(version):
        value_type = attr.type
        if attr.type == "reference":
            snap = version.reference_snapshots.get(attr.name)
            if isinstance(snap, dict) and isinstance(snap.get("type"), str):
                value_type = snap["type"]
        spec = resolve(value_type)
        attributes.append(
            HeadAttribute(
                name=attr.name,
                unique=bool(attr.unique),
                business_key=bool(attr.business_key),
                value_type=value_type,
                operators=spec.operators,
                sortable=spec.sortable,
            )
        )
    return EntityHeadShape(attributes=tuple(attributes))


def resolve_entity_ids_by_table_names(names: Sequence[str]) -> dict[str, str]:
    """Map stem and physical version relation names to entity ids.

    Unknown names are omitted. A physical name counts only when it is the name
    ``compose_physical_table_name`` would give that version.
    """
    unique = list(
        dict.fromkeys(name for name in names if isinstance(name, str) and name)
    )
    if not unique:
        return {}
    stems = [name for name in unique if _PHYSICAL_RELATION.fullmatch(name) is None]
    store = get_entity_store()
    found = dict(store.get_entity_ids_by_table_names(stems)) if stems else {}
    physical_candidates: list[tuple[str, int, str]] = []
    for name in unique:
        matched = _PHYSICAL_PARTS.fullmatch(name)
        if matched is not None:
            physical_candidates.append(
                (name, int(matched.group(2)), matched.group(3))
            )
    if not physical_candidates:
        return found
    versions = store.get_versions([vid for _, _, vid in physical_candidates])
    entity_ids = [
        version.entity_id
        for _, version_number, vid in physical_candidates
        if (version := versions.get(vid)) is not None
        and version.version == version_number
    ]
    entities = store.get_entities(entity_ids)
    for name, version_number, vid in physical_candidates:
        version = versions.get(vid)
        if version is None or version.version != version_number:
            continue
        entity = entities.get(version.entity_id)
        if entity is None:
            continue
        composed, _comment = compose_physical_table_name(
            entity.table_name, version.version, version.id
        )
        if composed == name:
            found[name] = entity.id
    return found


def resolve_relation_names_by_entity_ids(
    entity_ids: Sequence[str],
) -> dict[str, tuple[str, ...]]:
    """Return each entity's stem and materialized physical table names."""
    ids = list(dict.fromkeys(entity_ids))
    if not ids:
        return {}
    store = get_entity_store()
    entities = store.get_entities(ids)
    existing_ids = [entity_id for entity_id in ids if entity_id in entities]
    if not existing_ids:
        return {}
    versions_by = store.versions_for(existing_ids)
    found: dict[str, tuple[str, ...]] = {}
    for entity_id in existing_ids:
        entity = entities[entity_id]
        names = [entity.table_name]
        for version in versions_by.get(entity_id, ()):
            physical = physical_table_name(version, entity.table_name)
            if physical is not None:
                names.append(physical)
        found[entity_id] = tuple(dict.fromkeys(names))
    return found


def list_current_reference_attrs(
    *,
    entity_ids: Sequence[str] | None = None,
    target_entity_ids: Sequence[str] | None = None,
) -> list[EntityReferenceAttr]:
    """Return current-version reference attributes for the given entities or targets."""
    return get_entity_store().list_current_reference_attrs(
        entity_ids=entity_ids,
        target_entity_ids=target_entity_ids,
    )
