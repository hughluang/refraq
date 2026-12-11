"""Suggest access patterns that recent queries use but the entity does not declare."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Any

from backend.entity.access.store import get_access_store
from backend.entity.records import AttributeRecord, effective_access_patterns

_PATTERN_FOR_OP = {
    "eq": "exact",
    "in": "exact",
    "ne": "exact",
    "gt": "range",
    "gte": "range",
    "lt": "range",
    "lte": "range",
    "starts_with": "prefix",
    "contains": "contains",
    "ends_with": "contains",
    "ieq": "contains",
}

_OFTEN = 5
_SAMPLE = 500


@dataclass(frozen=True, slots=True)
class IndexAdvice:
    field: str
    op: str
    pattern: str
    calls: int


def advise_indexes(
    entity_id: str, attributes: list[AttributeRecord]
) -> tuple[IndexAdvice, ...]:
    logs, _total = get_access_store().list_logs(
        entity_id=entity_id, verb="query", limit=_SAMPLE
    )
    declared = {
        attr.name: set(effective_access_patterns(attr)) for attr in attributes
    }
    counts: Counter[tuple[str, str, str]] = Counter()
    for log in logs:
        shape = log.query_shape or {}
        for field, op in _leaves(shape.get("filters")):
            pattern = _PATTERN_FOR_OP.get(op)
            if pattern is None or not isinstance(field, str):
                continue
            counts[(field, op, pattern)] += 1
    found: list[IndexAdvice] = []
    for (field, op, pattern), calls in counts.items():
        if calls < _OFTEN:
            continue
        if pattern in declared.get(field, set()):
            continue
        found.append(IndexAdvice(field=field, op=op, pattern=pattern, calls=calls))
    found.sort(key=lambda item: (-item.calls, item.field, item.op))
    return tuple(found)


def _leaves(node: Any) -> list[tuple[Any, Any]]:
    if not isinstance(node, dict):
        return []
    if "field" in node:
        return [(node.get("field"), node.get("op"))]
    out: list[tuple[Any, Any]] = []
    for key in ("all", "any"):
        children = node.get(key)
        if isinstance(children, list):
            for child in children:
                out.extend(_leaves(child))
    if "not" in node:
        out.extend(_leaves(node.get("not")))
    return out
