"""Change-log bounds for a Data Channel checkpoint.

Recording, the purge mark, and the commit-sequence bound live here. Projected
pages are ``entity.history.service.read_incremental``. These reads do not
create or alter relations. An open write already holds the log table, and DDL
here would fail the read.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass

from sqlalchemy import text

from backend.entity.change_log import CHANGE_LOG_SCHEMA, inspect_states, read_effective
from backend.entity.change_order import (
    ChangePosition,
    capture_bounds,
    map_legacy_cursor,
    partial_positions,
    read_purge_mark,
)
from backend.entity.entity_db import get_entity_engine

__all__ = [
    "ChangeLogInspection",
    "ChangeLogOff",
    "ChangePosition",
    "capture_bound",
    "commit_seq_ready",
    "inspect_change_logs",
    "legacy_commit_position",
    "purge_mark",
    "recording_enabled",
]


@dataclass(frozen=True, slots=True)
class ChangeLogInspection:
    """One entity's change log, read in a batch."""

    recording: bool
    purge_mark: ChangePosition | None
    capture_bound: int
    partial: frozenset[ChangePosition] = frozenset()

    def remaining_commits(self, position: ChangePosition | None) -> int:
        """Include a partially consumed commit even when it is the latest."""
        if position is None:
            return self.capture_bound
        return max(0, self.capture_bound - position.commit_seq) + int(
            position in self.partial
        )


class ChangeLogOff(Exception):
    """The entity has no effective change-log row, or recording is off."""


def capture_bound(entity_id: str) -> int:
    """Greatest committed sequence on this entity, or 0 when none is visible."""
    with get_entity_engine().begin() as conn:
        return capture_bounds(conn, [entity_id])[entity_id]


def commit_seq_ready() -> bool:
    """Legacy checkpoints can be adopted once both position sources exist."""
    with get_entity_engine().begin() as conn:
        found = conn.execute(
            text(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = :schema AND table_name = 'entry' "
                "AND column_name = 'commit_seq' "
                "AND to_regclass(:mapping) IS NOT NULL"
            ),
            {"schema": CHANGE_LOG_SCHEMA, "mapping": f"{CHANGE_LOG_SCHEMA}.commit_order"},
        ).first()
    return found is not None


def legacy_commit_position(entity_id: str, xact: int, seq: int) -> ChangePosition:
    """Rewrite one stored transaction-id cursor into commit-sequence order."""
    with get_entity_engine().begin() as conn:
        found = map_legacy_cursor(conn, entity_id, xact, seq)
    return ChangePosition(*found)


def recording_enabled(entity_id: str) -> bool:
    """True only when the effective row exists and recording is on."""
    with get_entity_engine().begin() as conn:
        row = read_effective(conn, entity_id)
    return row is not None and row.recording


def purge_mark(entity_id: str) -> ChangePosition | None:
    """Greatest deleted position, or none when nothing has been purged."""
    with get_entity_engine().begin() as conn:
        found = read_purge_mark(conn, entity_id)
    if found is None:
        return None
    return ChangePosition(*found)


def inspect_change_logs(
    entity_ids: Collection[str],
    *,
    cursors: Collection[tuple[str, ChangePosition]] = (),
) -> dict[str, ChangeLogInspection]:
    """Inspect many logs and check the supplied cursors for unread siblings."""
    ids = [entity_id for entity_id in dict.fromkeys(entity_ids) if entity_id]
    if not ids:
        return {}
    partial: dict[str, set[ChangePosition]] = {}
    with get_entity_engine().begin() as conn:
        conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        raw = inspect_states(conn, ids)
        for entity_id, position in partial_positions(conn, cursors):
            partial.setdefault(entity_id, set()).add(position)
    return {
        entity_id: ChangeLogInspection(
            recording=recording,
            purge_mark=None if purge is None else ChangePosition(*purge),
            capture_bound=bound,
            partial=frozenset(partial.get(entity_id, ())),
        )
        for entity_id, (recording, purge, bound) in raw.items()
    }
