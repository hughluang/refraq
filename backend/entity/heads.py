"""Published read port: a Business Entity's current head shape.

Data Channel validates write and read nodes against this shape. It does not
import Entity stores or version records.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from backend.entity.attribute_type import resolve
from backend.entity.state import derive_entity_state
from backend.entity.store import EntityReferenceAttr, get_entity_store
from backend.entity.table_name import published_attributes

__all__ = [
    "EntityHeadShape",
    "EntityReferenceAttr",
    "HeadAttribute",
    "get_entity_head",
    "list_current_reference_attrs",
]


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
