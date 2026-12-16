"""Drop superseded entity physical tables once both retention rules are met.

The serving version and any version being built are never dropped. A table that
a stem view or a profile view still reads is left in place.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime, timedelta

from backend.admin.audit import persist_audit_event
from backend.admin.user_store import SYSTEM_USER_ID
from backend.core.time import utc_now
from backend.entity.ddl import ENTITY_DATA_SCHEMA
from backend.entity.table_port import EntityTableNameConflict, get_entity_table_port
from backend.entity.lifecycle import PUBLISHED, PUBLISHING, latest_published_of
from backend.entity.locks import try_acquire_entity_table_lock
from backend.entity.parameters import (
    entity_version_retention_count,
    entity_version_retention_days,
)
from backend.entity.records import EntityVersionRecord
from backend.entity.store import get_entity_store
from backend.entity.table_name import physical_table_name

logger = logging.getLogger(__name__)


def versions_past_retention(
    versions: list[EntityVersionRecord],
    *,
    keep_count: int,
    keep_days: int,
    now: datetime,
) -> list[EntityVersionRecord]:
    """Previous published versions that are both too many and too old."""
    protected = {
        item.id for item in versions if item.publish_status == PUBLISHING
    }
    latest = latest_published_of(versions)
    if latest is not None:
        protected.add(latest.id)
    previous = [
        item
        for item in versions
        if item.publish_status == PUBLISHED and item.id not in protected
    ]
    previous.sort(key=lambda item: (item.version, item.id), reverse=True)
    cutoff = now - timedelta(days=keep_days)
    chosen: list[EntityVersionRecord] = []
    for index, item in enumerate(previous):
        if index < keep_count:
            continue
        if item.updated_at >= cutoff:
            continue
        chosen.append(item)
    return chosen


def retire_entity_versions() -> int:
    """Drop tables for versions past retention. Returns how many were dropped."""
    store = get_entity_store()
    port = get_entity_table_port()
    now = utc_now()
    keep_count = entity_version_retention_count()
    keep_days = entity_version_retention_days()
    entities = store.list_entity_candidates(q=None, statuses=None)
    dropped = 0
    for entity in entities:
        versions = store.list_all_versions(entity.id)
        for version in versions_past_retention(
            versions, keep_count=keep_count, keep_days=keep_days, now=now
        ):
            table = physical_table_name(version, entity.table_name)
            if table is None:
                continue
            lock = try_acquire_entity_table_lock(entity.id)
            if lock is None:
                continue
            try:
                current = store.list_all_versions(entity.id)
                if version not in versions_past_retention(
                    current, keep_count=keep_count, keep_days=keep_days, now=now
                ):
                    continue
                port.drop_retired_table(ENTITY_DATA_SCHEMA, table)
                store.save_version(replace(version, materialized_attributes=[], updated_at=now))
            except EntityTableNameConflict:
                logger.info("kept %s because a view still reads it", table)
                continue
            finally:
                lock.release()
            persist_audit_event(
                actor_user_id=SYSTEM_USER_ID,
                actor_token_id=None,
                resource_type="business_entity",
                resource_id=entity.id,
                action="entity.version.retire",
                result="success",
                detail={
                    "version_id": version.id,
                    "version": version.version,
                    "table": table,
                },
            )
            dropped += 1
    return dropped
