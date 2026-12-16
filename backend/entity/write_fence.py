"""Coordinate row writers and table publication in the entity database."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.engine import Connection

from backend.entity.data.head import HeadTarget, resolve_head
from backend.entity.errors import EntityPublishing


def _key(entity_id: str) -> str:
    return f"refraq.entity.publish:{entity_id}"


def acquire_publish_fence(conn: Connection, entity_id: str) -> None:
    """Drain writers before the publisher takes its table snapshot."""
    conn.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": _key(entity_id)},
    )


def acquire_write_fence(conn: Connection, target: HeadTarget) -> None:
    """Hold the head stable until commit, including across a lock wait."""
    conn.execute(
        text("SELECT pg_advisory_xact_lock_shared(hashtextextended(:key, 0))"),
        {"key": _key(target.entity.id)},
    )
    # Resolution before checkout may have preceded a complete publish.
    current = resolve_head(target.entity.table_name, for_write=True)
    if (
        current.entity.id != target.entity.id
        or current.head.id != target.head.id
        or current.physical_table != target.physical_table
    ):
        raise EntityPublishing("The serving version changed. Retry the write.")
