"""Assemble Entity Data API schema responses (metadata only)."""

from __future__ import annotations

from typing import Any

from backend.entity.attribute_type import resolve
from backend.entity.data.capabilities import (
    FILTER_DEPTH_MAX,
    FILTER_IN_VALUES_MAX,
    FILTER_LEAVES_MAX,
    PAGE_LIMIT_DEFAULT,
    ROW_WRITE_LIMIT,
    upsert_key_for,
)
from backend.entity.data.head import HeadTarget
from backend.entity.data.values import reference_snapshot, reference_value_attr
from backend.entity.dictionaries.store import get_dictionary_store
from backend.entity.records import AttributeRecord, attribute_to_dict
from backend.entity.reference_binding import business_key_attr
from backend.entity.store import EntityStore, get_entity_store
from backend.entity.validate import TITLE_ATTRIBUTE_TYPES

__all__ = ["CODE_CAP", "build_schema", "dictionary_codes_for_attribute", "visible_title_attribute"]

CODE_CAP = 50


def visible_title_attribute(
    entity_title: str | None,
    attributes: tuple[AttributeRecord, ...] | list[AttributeRecord],
) -> str | None:
    if not entity_title:
        return None
    for attr in attributes:
        if attr.name == entity_title and attr.type in TITLE_ATTRIBUTE_TYPES:
            return entity_title
    return None


def build_schema(
    target: HeadTarget,
    *,
    page_limit_max: int,
    visible_entity_ids: frozenset[str] | None = None,
    visible_target_titles: dict[str, str | None] | None = None,
    truncate_codes: bool = True,
) -> dict[str, Any]:
    """Assemble the schema document.

    ``visible_entity_ids`` is the caller's effective read set. A reference
    whose target is outside that set is ``target: null``. ``None`` leaves
    every resolved target named (callers that do not apply this cut).
    """
    store = get_entity_store()
    attributes = [
        _attribute_out(
            store,
            attr,
            target,
            visible_entity_ids,
            visible_target_titles,
            truncate_codes=truncate_codes,
        )
        for attr in target.attributes
    ]
    key = business_key_attr(target.attributes)
    return {
        "entity": {
            "id": target.entity.id,
            "table_name": target.entity.table_name,
            "name": target.entity.name,
            "description": target.entity.description,
            "writable": target.writable,
        },
        "head": {
            "version_id": target.head.id,
            "version": target.head.version,
        },
        "row_id": {
            "type": "integer",
            "operators": list(resolve("integer").operators),
        },
        "business_key": key.name if key is not None else None,
        "title_attribute": visible_title_attribute(
            target.entity.title_attribute, target.attributes
        ),
        "attributes": attributes,
        "limits": {
            "page_limit_default": PAGE_LIMIT_DEFAULT,
            "page_limit_max": page_limit_max,
            "filter_leaves_max": FILTER_LEAVES_MAX,
            "filter_depth_max": FILTER_DEPTH_MAX,
            "filter_in_values_max": FILTER_IN_VALUES_MAX,
            "row_write_max": ROW_WRITE_LIMIT,
        },
    }


def _attribute_out(
    store: EntityStore,
    attr: AttributeRecord,
    target: HeadTarget,
    visible_entity_ids: frozenset[str] | None,
    visible_target_titles: dict[str, str | None] | None,
    *,
    truncate_codes: bool = True,
) -> dict[str, Any]:
    payload = attribute_to_dict(attr)
    from backend.entity.records import effective_access_patterns

    payload["access_patterns"] = list(effective_access_patterns(attr))
    spec = resolve(attr.type)
    payload["operators"] = _operators(attr, target)
    payload["upsert_key"] = upsert_key_for(attr)
    if "target" in spec.reads:
        payload["target"] = _reference_target(
            store, attr, target, visible_entity_ids, visible_target_titles
        )
    if "dictionary" in spec.reads:
        all_codes = dictionary_codes_for_attribute(attr, target)
        payload["dictionary"] = _dictionary_link(attr)
        payload["codes_truncated"] = len(all_codes) > CODE_CAP
        payload["codes"] = all_codes[:CODE_CAP] if truncate_codes else all_codes
    return payload


def _operators(attr: AttributeRecord, target: HeadTarget) -> list[str]:
    if attr.type == "reference":
        return list(resolve(reference_value_attr(attr, target).type).operators)
    return list(resolve(attr.type).operators)


def _reference_target(
    store: EntityStore,
    attr: AttributeRecord,
    head: HeadTarget,
    visible_entity_ids: frozenset[str] | None,
    visible_target_titles: dict[str, str | None] | None,
) -> dict[str, str | None] | None:
    entity_id = attr.target_entity_id
    if not entity_id:
        return None
    entity = store.get_entity(entity_id)
    if entity is None:
        return None
    if visible_entity_ids is not None and entity.id not in visible_entity_ids:
        return None
    snap = reference_snapshot(attr, head)
    title_attr = (
        visible_target_titles.get(entity.id)
        if visible_target_titles is not None
        else entity.title_attribute
    )
    return {
        "entity_id": entity.id,
        "name": entity.name,
        "table_name": entity.table_name,
        "business_key": snap["attribute"],
        "title_attribute": title_attr,
    }


def _dictionary_link(attr: AttributeRecord) -> dict[str, Any] | None:
    found = get_dictionary_store().get(attr.dictionary_id or "")
    if found is None:
        return None
    return {
        "id": found.id,
        "name": found.name,
        "display_name": found.display_name,
        "deprecated": found.deprecated_at is not None,
    }


def dictionary_codes_for_attribute(
    attr: AttributeRecord, target: HeadTarget
) -> list[dict[str, Any]]:
    snapshot = target.head.dictionary_snapshots.get(attr.name)
    if not isinstance(snapshot, dict):
        return []
    snap_codes = [str(code) for code in (snapshot.get("codes") or [])]
    active: set[str] = set()
    labels: dict[str, str | None] = {}
    found = get_dictionary_store().get(attr.dictionary_id or "")
    if found is not None:
        for entry in found.entries:
            labels[entry.code] = entry.label
            if entry.active:
                active.add(entry.code)
    return [
        {
            "code": code,
            "label": labels.get(code),
            "writable": code in active,
        }
        for code in snap_codes
    ]
