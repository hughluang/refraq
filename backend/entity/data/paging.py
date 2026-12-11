"""Offset and keyset paging helpers for Entity Data API query."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from backend.entity.attribute_type import resolve
from backend.entity.data.capabilities import PAGE_LIMIT_DEFAULT
from backend.entity.data.head import HeadTarget
from backend.entity.ddl import ROW_ID_COLUMN, ident
from backend.entity.errors import EntityRequestInvalid, EntityRowInvalid

__all__ = [
    "RowSort",
    "resolve_limit",
    "resolve_offset_query",
    "resolve_keyset_query",
    "resolve_sort",
]


@dataclass(frozen=True, slots=True)
class RowSort:
    field: str = ROW_ID_COLUMN
    descending: bool = False

    def order_sql(self) -> str:
        direction = "DESC" if self.descending else "ASC"
        column = f"{ident(self.field)} {direction}"
        if self.field == ROW_ID_COLUMN:
            return column
        return f"{column} NULLS LAST, {ident(ROW_ID_COLUMN)} ASC"


def resolve_sort(body: dict[str, Any], target: HeadTarget) -> RowSort:
    if "sort" not in body:
        return RowSort()
    raw = body["sort"]
    if not isinstance(raw, dict) or raw.keys() != {"field", "direction"}:
        raise EntityRequestInvalid("sort must be an object with field and direction")
    field = raw["field"]
    direction = raw["direction"]
    if not isinstance(field, str) or not field:
        raise EntityRequestInvalid("sort field must be a non-empty string")
    if direction not in ("asc", "desc"):
        raise EntityRequestInvalid("sort direction must be asc or desc")
    if field != ROW_ID_COLUMN:
        attr = next((attr for attr in target.attributes if attr.name == field), None)
        if attr is None:
            raise EntityRowInvalid(f"Unknown sort field '{field}'")
        if not resolve(attr.type).sortable:
            raise EntityRowInvalid(f"Sorting is not supported for field '{field}'")
    return RowSort(field, descending=direction == "desc")


def resolve_limit(raw: Any, *, maximum: int) -> int:
    if raw is None:
        return PAGE_LIMIT_DEFAULT
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        raise EntityRequestInvalid("limit must be an integer >= 1")
    if raw > maximum:
        raise EntityRequestInvalid(f"limit must be <= {maximum}")
    return raw


def resolve_offset_query(
    body: dict[str, Any], *, maximum: int
) -> tuple[int, int, str]:
    """Return ``(limit, offset, total_mode)``. ``include_total`` is ignored."""
    limit = resolve_limit(body.get("limit"), maximum=maximum)
    offset_raw = body.get("offset", 0)
    if offset_raw is None:
        offset_raw = 0
    if isinstance(offset_raw, bool) or not isinstance(offset_raw, int) or offset_raw < 0:
        raise EntityRequestInvalid("offset must be an integer >= 0")
    mode = body.get("total_mode", "none")
    if mode is None:
        mode = "none"
    if mode not in ("none", "estimated", "exact"):
        raise EntityRequestInvalid("total_mode must be none, estimated, or exact")
    return limit, offset_raw, str(mode)


def resolve_keyset_query(
    body: dict[str, Any], *, maximum: int
) -> tuple[int, int | None]:
    limit = resolve_limit(body.get("limit"), maximum=maximum)
    after = body.get("after_row_id")
    if after is not None:
        if isinstance(after, bool) or not isinstance(after, int) or after < 1:
            raise EntityRequestInvalid(
                "after_row_id must be null or an integer >= 1"
            )
    return limit, after
