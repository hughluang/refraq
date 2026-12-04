"""Entity Data API read-only catalog discovery (domains and readable entities)."""

from __future__ import annotations

from typing import Any

from backend.admin.user_store import UserRecord
from backend.core.pagination import ENTITY_LIST
from backend.domains.api import (
    DomainRef,
    expand_domain_ids,
    list_domains_depth_first,
    read_domain_refs_batch,
    require_domain_exists,
)
from backend.entity.access.membership import (
    person_of,
    read_shape_names,
    readable_entity_ids,
)
from backend.entity.access.scope import ReadScope
from backend.entity.data.schema import visible_title_attribute
from backend.entity.errors import EntityRequestInvalid
from backend.entity.inbound import serving_inbound_references
from backend.entity.reference_binding import business_key_attr
from backend.entity.store import get_entity_store
from backend.entity.table_name import published_attributes
from backend.tags.api import KIND_ENTITY, SubjectTags, read_assignments_batch

__all__ = [
    "domain_payload",
    "list_readable_domains",
    "list_readable_entities",
    "readable_inbound_references",
    "resolve_domain_filter",
]


def domain_payload(domain_ref: DomainRef | None) -> dict[str, Any] | None:
    if domain_ref is None:
        return None
    return {
        "id": domain_ref.id,
        "name": domain_ref.name,
        "path": [{"id": b.id, "name": b.name} for b in domain_ref.path],
    }


def resolve_domain_filter(
    domain_id: Any,
    *,
    include_subdomains: Any,
    uncategorized: Any,
) -> tuple[frozenset[str] | None, bool]:
    if include_subdomains is not None and not isinstance(include_subdomains, bool):
        raise EntityRequestInvalid("include_subdomains must be a boolean")
    if uncategorized is not None and not isinstance(uncategorized, bool):
        raise EntityRequestInvalid("uncategorized must be a boolean")
    is_uncategorized = bool(uncategorized)
    if domain_id is not None and not isinstance(domain_id, str):
        raise EntityRequestInvalid("domain_id must be a string")
    cleaned_domain_id = domain_id.strip() if isinstance(domain_id, str) else None
    if domain_id is not None and not cleaned_domain_id:
        raise EntityRequestInvalid("domain_id must not be empty")
    if is_uncategorized and cleaned_domain_id is not None:
        raise EntityRequestInvalid("uncategorized cannot be combined with domain_id")
    if is_uncategorized:
        return None, True
    if cleaned_domain_id is not None:
        require_domain_exists(cleaned_domain_id)
        inc_sub = True if include_subdomains is None else include_subdomains
        return expand_domain_ids(cleaned_domain_id, include_subdomains=inc_sub), False
    return None, False


def _resolve_page_bounds(limit_raw: Any, offset_raw: Any) -> tuple[int, int]:
    if limit_raw is None:
        limit = ENTITY_LIST.default_limit
    elif (
        isinstance(limit_raw, bool)
        or not isinstance(limit_raw, int)
        or limit_raw < 1
        or limit_raw > ENTITY_LIST.max_limit
    ):
        raise EntityRequestInvalid(
            f"limit must be an integer between 1 and {ENTITY_LIST.max_limit}"
        )
    else:
        limit = limit_raw

    if offset_raw is None:
        offset = 0
    elif (
        isinstance(offset_raw, bool)
        or not isinstance(offset_raw, int)
        or offset_raw < 0
    ):
        raise EntityRequestInvalid("offset must be an integer >= 0")
    else:
        offset = offset_raw
    return limit, offset


def list_readable_domains(
    body: dict[str, Any], user: UserRecord
) -> dict[str, Any]:
    """List Business Domains depth-first with readable serving Entity counts."""
    unknown = set(body)
    if unknown:
        raise EntityRequestInvalid(
            f"Unknown top-level key(s): {', '.join(sorted(unknown))}"
        )
    candidates = get_entity_store().list_entity_candidates(
        q=None,
        statuses=frozenset({"serving"}),
        subject_ids=None,
        match_description=False,
    )
    direct: dict[str, int] = {}
    uncategorized_count = 0
    if candidates:
        visible = readable_entity_ids(
            [entity.id for entity in candidates],
            ReadScope(person=person_of(user), narrow=None),
        )
        for entity in candidates:
            if entity.id not in visible:
                continue
            if entity.domain_id is None:
                uncategorized_count += 1
            else:
                direct[entity.domain_id] = direct.get(entity.domain_id, 0) + 1
    entries = list_domains_depth_first()
    subtree = {entry.id: direct.get(entry.id, 0) for entry in entries}
    for entry in reversed(entries):
        if entry.parent_id and entry.parent_id in subtree:
            subtree[entry.parent_id] += subtree[entry.id]
    return {
        "items": [
            {
                "id": entry.id,
                "name": entry.name,
                "description": entry.description,
                "parent_id": entry.parent_id,
                "path": [{"id": b.id, "name": b.name} for b in entry.path],
                "direct_entity_count": direct.get(entry.id, 0),
                "entity_count": subtree[entry.id],
            }
            for entry in entries
        ],
        "uncategorized_entity_count": uncategorized_count,
    }


def list_readable_entities(
    body: dict[str, Any], user: UserRecord
) -> dict[str, Any]:
    """Page serving Entities the caller can read, with deterministic filtering."""
    allowed = {
        "domain_id",
        "include_subdomains",
        "uncategorized",
        "query_text",
        "limit",
        "offset",
    }
    unknown = set(body) - allowed
    if unknown:
        raise EntityRequestInvalid(
            f"Unknown top-level key(s): {', '.join(sorted(unknown))}"
        )
    query_text = body.get("query_text")
    if query_text is not None and not isinstance(query_text, str):
        raise EntityRequestInvalid("query_text must be a string")
    domain_ids, is_uncategorized = resolve_domain_filter(
        body.get("domain_id"),
        include_subdomains=body.get("include_subdomains"),
        uncategorized=body.get("uncategorized"),
    )
    limit, offset = _resolve_page_bounds(body.get("limit"), body.get("offset"))

    store = get_entity_store()
    candidates = store.list_entity_candidates(
        q=None,
        statuses=frozenset({"serving"}),
        subject_ids=None,
        domain_ids=domain_ids,
        uncategorized=is_uncategorized,
        match_description=True,
    )
    scope = ReadScope(person=person_of(user), narrow=None)
    if candidates:
        visible = readable_entity_ids([entity.id for entity in candidates], scope)
        candidates = [entity for entity in candidates if entity.id in visible]

    assignments: dict[str, SubjectTags] = {}
    needle = query_text.strip().casefold() if isinstance(query_text, str) else ""
    if needle and candidates:
        assignments = read_assignments_batch(
            kind=KIND_ENTITY, subject_ids=[entity.id for entity in candidates]
        )
        candidates = [
            entity
            for entity in candidates
            if needle in entity.table_name.casefold()
            or needle in entity.name.casefold()
            or needle in (entity.description or "").casefold()
            or any(
                needle in tag.name.casefold()
                for tag in (
                    assignments[entity.id].tags if entity.id in assignments else ()
                )
            )
        ]

    candidates.sort(key=lambda entity: entity.table_name)
    total = len(candidates)
    page = candidates[offset : offset + limit]
    if not page:
        return {"items": [], "total": total, "limit": limit, "offset": offset}

    page_ids = [entity.id for entity in page]
    if not assignments:
        assignments = read_assignments_batch(kind=KIND_ENTITY, subject_ids=page_ids)
    domain_refs = read_domain_refs_batch(
        [entity.domain_id for entity in page if entity.domain_id]
    )
    sources = store.membership_sources(frozenset(page_ids))

    items: list[dict[str, Any]] = []
    for entity in page:
        pair = sources.get(entity.id)
        version = pair[1] if pair is not None else None
        bk_name: str | None = None
        title_attr: str | None = None
        if version is not None:
            head_attrs = published_attributes(version)
            shape = read_shape_names(entity.id, scope)
            visible_attrs = [
                attr for attr in head_attrs if shape is None or attr.name in shape
            ]
            bk = business_key_attr(visible_attrs)
            bk_name = bk.name if bk is not None else None
            title_attr = visible_title_attribute(entity.title_attribute, visible_attrs)

        subj_tags = assignments.get(entity.id)
        items.append(
            {
                "entity_id": entity.id,
                "table_name": entity.table_name,
                "name": entity.name,
                "description": entity.description,
                "business_key": bk_name,
                "title_attribute": title_attr,
                "domain": domain_payload(domain_refs.get(entity.domain_id or "")),
                "tags": [
                    {"id": tag.id, "name": tag.name}
                    for tag in (subj_tags.tags if subj_tags is not None else ())
                ],
            }
        )
    return {
        "items": items,
        "total": total,
        "limit": limit,
        "offset": offset,
    }


def readable_inbound_references(
    entity_id: str, scope: ReadScope
) -> list[dict[str, str | None]]:
    """Serving inbound references filtered to entities and columns ``scope`` can read."""
    store = get_entity_store()
    rows = serving_inbound_references(store, entity_id)
    if not rows:
        return []
    visible = readable_entity_ids(
        tuple(row["entity_id"] for row in rows), scope
    )
    if not visible:
        return []
    sources = store.membership_sources(visible)
    shapes: dict[str, set[str] | None] = {}
    attr_displays: dict[tuple[str, str], str | None] = {}
    for ref_id in visible:
        pair = sources.get(ref_id)
        if pair is None or pair[1] is None:
            continue
        for attr in published_attributes(pair[1]):
            attr_displays[(ref_id, attr.name)] = attr.display_name

    kept: list[dict[str, str | None]] = []
    for row in rows:
        referrer = row["entity_id"]
        if referrer not in visible:
            continue
        if referrer not in shapes:
            shapes[referrer] = read_shape_names(referrer, scope)
        names = shapes[referrer]
        if names is not None and row["attribute"] not in names:
            continue
        pair = sources.get(referrer)
        entity_name = pair[0].name if pair is not None else row["table_name"]
        kept.append(
            {
                "entity_id": referrer,
                "table_name": row["table_name"],
                "entity_name": entity_name,
                "attribute": row["attribute"],
                "attribute_display_name": attr_displays.get(
                    (referrer, row["attribute"])
                ),
            }
        )
    return kept
