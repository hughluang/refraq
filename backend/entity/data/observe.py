"""Query shape recorded on the entity access log. Values are never stored."""

from __future__ import annotations

from typing import Any


def build_query_shape(
    *,
    filters: Any,
    sort: Any,
    limit: int,
    offset: int,
    total_mode: str,
    lane: str,
    estimate_cost: float | None,
    estimate_rows: int | None,
    estimate_error: bool = False,
) -> dict[str, Any]:
    shape: dict[str, Any] = {
        "filters": shape_filter(filters),
        "sort": sort if isinstance(sort, dict) else None,
        "limit": limit,
        "offset": offset,
        "total_mode": total_mode,
        "lane": lane,
        "estimate_cost": estimate_cost,
        "estimate_rows": estimate_rows,
    }
    if estimate_error:
        shape["estimate_error"] = True
    return shape


def shape_filter(node: Any) -> Any:
    if not isinstance(node, dict):
        return None
    if "field" in node:
        return {"field": node.get("field"), "op": node.get("op")}
    if "all" in node and isinstance(node["all"], list):
        return {"all": [shape_filter(item) for item in node["all"]]}
    if "any" in node and isinstance(node["any"], list):
        return {"any": [shape_filter(item) for item in node["any"]]}
    if "not" in node:
        return {"not": shape_filter(node["not"])}
    return None
