"""Model Service language unit (published)."""

from backend.admin.model_services.embeddings import (
    EmbeddingSpace,
    EmbeddingVectors,
    embed_texts,
)
from backend.admin.model_services.ports import (
    bind_catalog_embed_jobs,
    bind_entity_embed_jobs,
)
from backend.admin.model_services.records import EmbeddingRuntime
from backend.admin.model_services.service import (
    get_embedding_runtime,
    mark_embedding_ready,
    reconcile_embedding_processing_contract,
)
from backend.admin.model_services.store import reset_model_service_store

__all__ = [
    "EmbeddingRuntime",
    "EmbeddingSpace",
    "EmbeddingVectors",
    "bind_catalog_embed_jobs",
    "bind_entity_embed_jobs",
    "embed_texts",
    "get_embedding_runtime",
    "mark_embedding_ready",
    "reconcile_embedding_processing_contract",
    "reset_model_service_store",
]
