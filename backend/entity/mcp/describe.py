"""Entity MCP discovery documents built from the caller's read schema."""

from __future__ import annotations

from typing import Any

from backend.admin.user_store import UserRecord
from backend.core.pagination import PageBounds
from backend.domains.api import DomainRef, read_domain_refs_batch
from backend.entity.access.membership import person_of
from backend.entity.access.scope import ReadScope
from backend.entity.data.discovery import readable_inbound_references
from backend.entity.data.service import schema_for
from backend.entity.errors import EntityRequestInvalid
from backend.entity.store import get_entity_store

_CODE_PAGE = PageBounds(default_limit=50, max_limit=200)


def describe_for(user: UserRecord, table_name: str) -> dict[str, Any]:
    """Un-narrowed read schema, plus references and inbound references."""
    schema = schema_for(table_name, {}, user)
    return _present(schema, user)


def dictionary_codes(
    user: UserRecord,
    table_name: str,
    attribute: str,
    *,
    query_text: str | None,
    limit: int | None,
    offset: int | None,
) -> dict[str, Any]:
    """Offset Page of one visible dictionary attribute's head-snapshot codes."""
    schema = schema_for(table_name, {}, user, truncate_codes=False)
    found = next(
        (item for item in schema["attributes"] if item["name"] == attribute),
        None,
    )
    if found is None:
        raise EntityRequestInvalid(f"Attribute '{attribute}' was not found")
    if found.get("type") != "dictionary":
        raise EntityRequestInvalid(f"Attribute '{attribute}' is not a dictionary")
    codes = [_active_code(item) for item in found.get("codes") or []]
    needle = query_text.casefold() if query_text else ""
    if needle:
        codes = [item for item in codes if _matches(item, needle)]
    lim = _CODE_PAGE.clamp(limit)
    off = max(0, int(offset or 0))
    return {
        "items": codes[off : off + lim],
        "total": len(codes),
        "limit": lim,
        "offset": off,
    }


def _present(schema: dict[str, Any], user: UserRecord) -> dict[str, Any]:
    entity = dict(schema["entity"])
    entity.pop("writable", None)
    entity_record = get_entity_store().get_entity(str(entity["id"]))
    domain_ref: DomainRef | None = None
    if entity_record is not None and entity_record.domain_id is not None:
        domain_ref = read_domain_refs_batch([entity_record.domain_id]).get(
            entity_record.domain_id
        )
    attributes = [_attribute(item) for item in schema["attributes"]]
    limits = dict(schema["limits"])
    limits.pop("row_write_max", None)
    body = dict(schema)
    body["entity"] = entity
    body["domain"] = (
        {
            "id": domain_ref.id,
            "name": domain_ref.name,
            "path": [{"id": b.id, "name": b.name} for b in domain_ref.path],
        }
        if domain_ref is not None
        else None
    )
    body["attributes"] = attributes
    body["limits"] = limits
    body["references"] = _references(attributes)
    body["inbound_references"] = _inbound(str(entity["id"]), user)
    return body


def _attribute(raw: dict[str, Any]) -> dict[str, Any]:
    attr = dict(raw)
    attr.pop("writable", None)
    attr.pop("upsert_key", None)
    if attr.get("type") != "dictionary":
        return attr
    codes = list(attr.get("codes") or [])
    attr["codes_truncated"] = bool(attr.get("codes_truncated"))
    attr["codes"] = [_active_code(item) for item in codes]
    return attr


def _active_code(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "code": item["code"],
        "label": item.get("label"),
        "active": bool(item.get("writable")),
    }


def _references(attributes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for attr in attributes:
        if attr.get("type") != "reference":
            continue
        target = attr.get("target")
        if not isinstance(target, dict):
            found.append({"attribute": attr["name"], "target": None})
            continue
        found.append(
            {
                "attribute": attr["name"],
                "target": {
                    "table_name": target.get("table_name"),
                    "business_key": target.get("business_key"),
                },
            }
        )
    return found


def _inbound(entity_id: str, user: UserRecord) -> list[dict[str, str]]:
    return [
        {"table_name": str(row["table_name"]), "attribute": str(row["attribute"])}
        for row in readable_inbound_references(
            entity_id, ReadScope(person=person_of(user), narrow=None)
        )
    ]


def _matches(item: dict[str, Any], needle: str) -> bool:
    if needle in str(item["code"]).casefold():
        return True
    label = item.get("label")
    return isinstance(label, str) and needle in label.casefold()
