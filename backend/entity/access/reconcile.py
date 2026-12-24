"""Enqueue profile-view rebuilds for Entities with outdated or incomplete bindings."""

from __future__ import annotations

import logging

from backend.entity.access.alignment import ViewInventory
from backend.entity.access.jobs import enqueue_view_job
from backend.entity.records import BusinessEntityRecord
from backend.entity.store import get_entity_store

__all__ = ["enqueue_stale_view_jobs"]

logger = logging.getLogger(__name__)


def enqueue_stale_view_jobs() -> int:
    """Startup reconciliation. One Entity failing never stops the others."""
    queued = 0
    failed = 0
    store = get_entity_store()
    entities = [
        item for item in store.list_all_entities() if item.deprecated_at is None
    ]
    inventory = ViewInventory(
        entities, store.versions_for([item.id for item in entities])
    )
    for entity in entities:
        try:
            queued += _reconcile_one(entity, inventory)
        except Exception:  # noqa: BLE001
            failed += 1
            logger.exception(
                "entity access view reconciliation failed for %s", entity.id
            )
    if failed:
        logger.error("entity access view reconciliation skipped %d entities", failed)
    return queued


def _reconcile_one(entity: BusinessEntityRecord, inventory: ViewInventory) -> int:
    if not inventory.pending(entity):
        return 0
    enqueue_view_job(
        entity.id,
        policy_revision=inventory.progress[entity.id].revision,
        trigger_kind="system",
        trigger_ref=None,
        created_by=None,
        label=entity.table_name,
    )
    return 1
