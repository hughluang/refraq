"""search_entities. Importing this module registers the tool."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from backend.admin.model_services import embed_texts, get_embedding_runtime
from backend.admin.model_services.errors import (
    ModelServiceClosed,
    ModelServiceControlRevisionMismatch,
    ModelServiceEndpointMissing,
    ModelServiceGenerationMismatch,
    ModelServiceNotInUse,
)
from backend.admin.model_services.records import EmbeddingRuntime
from backend.admin.principal import Principal
from backend.domains.api import read_domain_refs_batch
from backend.entity.access.membership import person_of, readable_entity_ids
from backend.entity.access.scope import ReadScope
from backend.entity.data.discovery import resolve_domain_filter
from backend.entity.embed_jobs.index_state import get_entity_index_store
from backend.entity.errors import (
    EntityIndexNotReady,
    EntityRequestInvalid,
    EntitySearchEmbedFailed,
)
from backend.entity.mcp.arguments import SEARCH_ENTITIES_FIELDS, SearchEntitiesInput
from backend.entity.mcp.server import (
    ToolBinding,
    entity_items,
    register_binding,
    tool_spec,
)
from backend.entity.projection import (
    EntityProjection,
    current_projections,
    rank_projections,
)
from backend.entity.records import BusinessEntityRecord
from backend.entity.store import get_entity_store

_QUERY_TEXT_MAX = 2000
_LIMIT_DEFAULT = 10
_LIMIT_MAX = 50
_PASS_THROUGH = (
    ModelServiceNotInUse,
    ModelServiceClosed,
    ModelServiceEndpointMissing,
    ModelServiceGenerationMismatch,
    ModelServiceControlRevisionMismatch,
)


@dataclass(frozen=True, slots=True)
class _Hit:
    entity: BusinessEntityRecord
    projection: EntityProjection


def _clean_query(raw: str) -> str:
    text_value = raw.strip() if isinstance(raw, str) else ""
    if not text_value:
        raise EntityRequestInvalid("query_text is required")
    if len(text_value) > _QUERY_TEXT_MAX:
        raise EntityRequestInvalid("query_text must be at most 2000 characters")
    return text_value


def _clean_limit(raw: int | None) -> int:
    if raw is None:
        return _LIMIT_DEFAULT
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1 or raw > _LIMIT_MAX:
        raise EntityRequestInvalid("limit must be an integer from 1 through 50")
    return raw


def _require_open_runtime() -> EmbeddingRuntime:
    """Not configured, then closed, then a missing URL. Both fences use this order."""

    runtime = get_embedding_runtime()
    if runtime is None:
        raise ModelServiceNotInUse()
    if runtime.closed:
        raise ModelServiceClosed()
    if not runtime.url:
        raise ModelServiceEndpointMissing()
    return runtime


def _require_searchable() -> tuple[int, int]:
    """Model configured, controls open, and the Entity index is on that generation."""

    runtime = _require_open_runtime()
    index = get_entity_index_store().get()
    if not index.ready or index.generation != runtime.generation:
        raise EntityIndexNotReady()
    return runtime.generation, runtime.control_revision


def _recheck_fence(generation: int, control_revision: int) -> None:
    runtime = _require_open_runtime()
    if runtime.generation != generation:
        raise ModelServiceGenerationMismatch()
    if runtime.control_revision != control_revision:
        raise ModelServiceControlRevisionMismatch()
    index = get_entity_index_store().get()
    if not index.ready or index.generation != generation:
        raise EntityIndexNotReady()


def _authorized_serving(
    user: Any,
    *,
    domain_ids: frozenset[str] | None = None,
    uncategorized: bool = False,
) -> list[BusinessEntityRecord]:
    candidates = get_entity_store().list_entity_candidates(
        q=None,
        statuses=frozenset({"serving"}),
        subject_ids=None,
        domain_ids=domain_ids,
        uncategorized=uncategorized,
        match_description=True,
    )
    if not candidates:
        return []
    visible = readable_entity_ids(
        [entity.id for entity in candidates],
        ReadScope(person=person_of(user), narrow=None),
    )
    return [entity for entity in candidates if entity.id in visible]


def _eligible(entities: list[BusinessEntityRecord], generation: int) -> list[_Hit]:
    if not entities:
        return []
    projections = current_projections([entity.id for entity in entities], generation=generation)
    return [
        _Hit(entity, projections[entity.id])
        for entity in entities
        if entity.id in projections
    ]


def _cosine(left: list[float] | tuple[float, ...], right: list[float] | tuple[float, ...]) -> float | None:
    if not left or not right or len(left) != len(right):
        return None
    dot = 0.0
    left_norm = 0.0
    right_norm = 0.0
    for one, other in zip(left, right, strict=True):
        dot += one * other
        left_norm += one * one
        right_norm += other * other
    if left_norm <= 0.0 or right_norm <= 0.0:
        return None
    score = dot / (math.sqrt(left_norm) * math.sqrt(right_norm))
    if not math.isfinite(score):
        return None
    return score


def _rank(hits: list[_Hit], query: list[float], limit: int) -> list[tuple[_Hit, float]]:
    if not hits:
        return []
    by_id = {hit.entity.id: hit for hit in hits}
    ranked_ids = rank_projections(
        {hit.entity.id: hit.projection for hit in hits},
        query,
        limit=limit,
        table_names={hit.entity.id: hit.entity.table_name for hit in hits},
    )
    return [(by_id[eid], score) for eid, score in ranked_ids]


def _embed_query(text_value: str, generation: int, control_revision: int) -> list[float]:
    try:
        result = embed_texts(
            [text_value],
            expected_generation=generation,
            expected_control_revision=control_revision,
        )
    except _PASS_THROUGH:
        raise
    except Exception:
        raise EntitySearchEmbedFailed() from None
    vectors = result.vectors
    if len(vectors) != 1 or _cosine(vectors[0], vectors[0]) is None:
        raise EntitySearchEmbedFailed()
    return [float(item) for item in vectors[0]]


def _search(
    user: Any,
    query_text: str,
    limit: int,
    *,
    domain_ids: frozenset[str] | None = None,
    uncategorized: bool = False,
) -> dict[str, Any]:
    generation, control_revision = _require_searchable()
    authorized = _authorized_serving(
        user, domain_ids=domain_ids, uncategorized=uncategorized
    )
    hits = _eligible(authorized, generation)
    if not hits:
        return {"items": []}
    query = _embed_query(query_text, generation, control_revision)
    ranked = _rank(hits, query, limit)
    _recheck_fence(generation, control_revision)
    if not ranked:
        return {"items": []}
    visible = readable_entity_ids(
        [hit.entity.id for hit, _score in ranked],
        ReadScope(person=person_of(user), narrow=None),
    )
    fresh = current_projections(
        [hit.entity.id for hit, _score in ranked if hit.entity.id in visible],
        generation=generation,
    )
    kept: list[tuple[_Hit, float]] = []
    for hit, score in ranked:
        current = fresh.get(hit.entity.id)
        if current is None:
            continue
        if (
            current.head_version_id != hit.projection.head_version_id
            or current.content_hash != hit.projection.content_hash
            or current.generation != hit.projection.generation
            or current.processing_contract != hit.projection.processing_contract
        ):
            continue
        kept.append((hit, score))
    domain_refs = read_domain_refs_batch(
        [hit.entity.domain_id for hit, _score in kept if hit.entity.domain_id]
    )
    items = entity_items([hit.entity for hit, _score in kept], domain_refs)
    for item, (_hit, score) in zip(items, kept, strict=True):
        item["score"] = score
    return {"items": items}


def _search_entities(
    principal: Principal, arguments: Mapping[str, Any]
) -> dict[str, Any]:
    domain_ids, is_uncategorized = resolve_domain_filter(
        arguments.get("domain_id"),
        include_subdomains=arguments.get("include_subdomains", True),
        uncategorized=arguments.get("uncategorized", False),
    )
    return _search(
        principal.user,
        _clean_query(arguments["query_text"]),
        _clean_limit(arguments.get("limit")),
        domain_ids=domain_ids,
        uncategorized=is_uncategorized,
    )


register_binding(
    ToolBinding(
        spec=tool_spec("search_entities"),
        schema_model=SearchEntitiesInput,
        fields=SEARCH_ENTITIES_FIELDS,
        handler=_search_entities,
    )
)
