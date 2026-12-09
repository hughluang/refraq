"""Durable cursors for checkpoint-owning nodes.

A position is ``(commit_seq, seq)``. The stored field ``xact`` holds the commit
sequence assigned when the writing transaction commits. Advance keeps the
greater of the stored position and the one a finished run proposed. A run
proposes while it executes; the cursor moves only when that run is settled as
a complete success.
"""

from __future__ import annotations

import threading
from collections.abc import Collection
from dataclasses import dataclass
from typing import Any, Sequence

from sqlalchemy import delete, func, select, text

from backend.channel.models import ChannelCheckpointRow
from backend.channel.run_store import get_run_store
from backend.core.config import get_settings
from backend.core.db import session_scope
from backend.core.time import utc_now
from backend.entity.changes import capture_bound, commit_seq_ready, legacy_commit_position

__all__ = [
    "CheckpointPosition",
    "CommittedCursor",
    "LocalCheckpoints",
    "RunCheckpoints",
    "advance_from_run",
    "get_checkpoint_store",
    "reset_checkpoint_store",
]


@dataclass(frozen=True, slots=True)
class CheckpointPosition:
    """One cursor. ``xact`` stores ``commit_seq``; ``seq`` is the log sequence."""

    xact: int
    seq: int


@dataclass(frozen=True, slots=True)
class CommittedCursor:
    """One cursor committed by ``state.checkpoint``."""

    node_id: str
    stream: str
    sequence: int


def _later(left: CheckpointPosition, right: CheckpointPosition) -> CheckpointPosition:
    return left if (left.xact, left.seq) >= (right.xact, right.seq) else right


def _ahead(left: CheckpointPosition, right: CheckpointPosition) -> bool:
    return (left.xact, left.seq) > (right.xact, right.seq)


@dataclass(frozen=True, slots=True)
class StoredCheckpoint:
    channel_id: str
    node_id: str
    stream: str
    position: CheckpointPosition
    updated_at: datetime


class MemoryCheckpointStore:
    def __init__(self) -> None:
        self._rows: dict[tuple[str, str, str], CheckpointPosition] = {}
        self._updated: dict[tuple[str, str, str], datetime] = {}
        self._lock = threading.Lock()

    def read(
        self, channel_id: str, node_id: str, stream: str
    ) -> CheckpointPosition | None:
        with self._lock:
            return self._rows.get((channel_id, node_id, stream))

    def advance(
        self,
        channel_id: str,
        node_id: str,
        stream: str,
        position: CheckpointPosition,
    ) -> None:
        key = (channel_id, node_id, stream)
        with self._lock:
            current = self._rows.get(key)
            if current is None or _ahead(position, current):
                self._rows[key] = position
                self._updated[key] = utc_now()

    def latest_advanced_at(self, channel_id: str) -> datetime | None:
        with self._lock:
            stamps = [
                stamp
                for (stored_channel, _node, _stream), stamp in self._updated.items()
                if stored_channel == channel_id
            ]
        if not stamps:
            return None
        return max(stamps)

    def list_for_channels(self, channel_ids: Sequence[str]) -> list[StoredCheckpoint]:
        wanted = set(channel_ids)
        if not wanted:
            return []
        with self._lock:
            return [
                StoredCheckpoint(
                    channel_id=channel_id,
                    node_id=node_id,
                    stream=stream,
                    position=position,
                    updated_at=self._updated.get(
                        (channel_id, node_id, stream), utc_now()
                    ),
                )
                for (channel_id, node_id, stream), position in self._rows.items()
                if channel_id in wanted
            ]

    def delete_for_channel(self, channel_id: str) -> None:
        with self._lock:
            doomed = [key for key in self._rows if key[0] == channel_id]
            for key in doomed:
                del self._rows[key]
                self._updated.pop(key, None)


class SqlCheckpointStore:
    def read(
        self, channel_id: str, node_id: str, stream: str
    ) -> CheckpointPosition | None:
        adopt_commit_order()
        with session_scope() as session:
            row = session.scalar(
                select(ChannelCheckpointRow).where(
                    ChannelCheckpointRow.channel_id == channel_id,
                    ChannelCheckpointRow.node_id == node_id,
                    ChannelCheckpointRow.stream == stream,
                )
            )
            if row is None:
                return None
            return CheckpointPosition(
                xact=int(row.position_xact), seq=int(row.position_seq)
            )

    def advance(
        self,
        channel_id: str,
        node_id: str,
        stream: str,
        position: CheckpointPosition,
    ) -> None:
        adopt_commit_order()
        with session_scope() as session:
            session.execute(
                _ADVANCE,
                {
                    "channel_id": channel_id,
                    "node_id": node_id,
                    "stream": stream,
                    "position_xact": position.xact,
                    "position_seq": position.seq,
                    "updated_at": utc_now(),
                },
            )

    def latest_advanced_at(self, channel_id: str) -> datetime | None:
        with session_scope() as session:
            return session.scalar(
                select(func.max(ChannelCheckpointRow.updated_at)).where(
                    ChannelCheckpointRow.channel_id == channel_id
                )
            )

    def list_for_channels(self, channel_ids: Sequence[str]) -> list[StoredCheckpoint]:
        wanted = list(dict.fromkeys(channel_ids))
        if not wanted:
            return []
        adopt_commit_order()
        with session_scope() as session:
            rows = session.scalars(
                select(ChannelCheckpointRow).where(
                    ChannelCheckpointRow.channel_id.in_(wanted)
                )
            ).all()
            return [
                StoredCheckpoint(
                    channel_id=row.channel_id,
                    node_id=row.node_id,
                    stream=row.stream,
                    position=CheckpointPosition(
                        xact=int(row.position_xact), seq=int(row.position_seq)
                    ),
                    updated_at=row.updated_at,
                )
                for row in rows
            ]

    def delete_for_channel(self, channel_id: str) -> None:
        with session_scope() as session:
            session.execute(
                delete(ChannelCheckpointRow).where(
                    ChannelCheckpointRow.channel_id == channel_id
                )
            )


_ADVANCE = text(
    "INSERT INTO channel_checkpoints ("
    "channel_id, node_id, stream, position_xact, position_seq, updated_at"
    ") VALUES ("
    ":channel_id, :node_id, :stream, :position_xact, :position_seq, :updated_at"
    ") ON CONFLICT (channel_id, node_id, stream) DO UPDATE SET "
    "position_xact = CASE "
    "WHEN (EXCLUDED.position_xact, EXCLUDED.position_seq) > "
    "(channel_checkpoints.position_xact, channel_checkpoints.position_seq) "
    "THEN EXCLUDED.position_xact ELSE channel_checkpoints.position_xact END, "
    "position_seq = CASE "
    "WHEN (EXCLUDED.position_xact, EXCLUDED.position_seq) > "
    "(channel_checkpoints.position_xact, channel_checkpoints.position_seq) "
    "THEN EXCLUDED.position_seq ELSE channel_checkpoints.position_seq END, "
    "updated_at = CASE "
    "WHEN (EXCLUDED.position_xact, EXCLUDED.position_seq) > "
    "(channel_checkpoints.position_xact, channel_checkpoints.position_seq) "
    "THEN EXCLUDED.updated_at ELSE channel_checkpoints.updated_at END "
)


class LocalCheckpoints:
    """In-memory session for one run that does not touch the checkpoint store."""

    def __init__(
        self,
        *,
        durable: dict[tuple[str, str], CheckpointPosition] | None = None,
        bound: int = 2**62,
        stop_at_node_id: str | None = None,
    ) -> None:
        self.durable_positions = dict(durable or {})
        self.bound_value = bound
        self.stop_at_node_id = stop_at_node_id
        self.proposals: dict[tuple[str, str], CheckpointPosition] = {}

    def durable(self, node_id: str, stream: str) -> CheckpointPosition | None:
        return self.durable_positions.get((node_id, stream))

    def proposed(self, node_id: str, stream: str) -> CheckpointPosition | None:
        return self.proposals.get((node_id, stream))

    def stored(self, node_id: str, stream: str) -> CheckpointPosition | None:
        return _max_position(
            self.durable(node_id, stream), self.proposed(node_id, stream)
        )

    def bound(self, node_id: str, stream: str) -> int:
        del node_id, stream
        return self.bound_value

    def propose(self, node_id: str, stream: str, position: CheckpointPosition) -> None:
        key = (node_id, stream)
        current = self.proposals.get(key)
        if current is not None and not _ahead(position, current):
            return
        self.proposals[key] = position

    def commit(
        self, node_ids: Collection[str] | None = None
    ) -> tuple[bool, list[CommittedCursor]]:
        if self.stop_at_node_id:
            return False, []
        selected = None if node_ids is None else {str(nid) for nid in node_ids}
        committed: list[CommittedCursor] = []
        for (node_id, stream), position in sorted(self.proposals.items()):
            if selected is not None and node_id not in selected:
                continue
            current = self.durable_positions.get((node_id, stream))
            if current is None or _ahead(position, current):
                self.durable_positions[(node_id, stream)] = position
                committed.append(
                    CommittedCursor(
                        node_id=node_id, stream=stream, sequence=position.seq
                    )
                )
        return True, committed


class RunCheckpoints:
    """One run's bounds and proposals. Proposals are written onto the run row."""

    def __init__(self, channel_id: str, run: Any) -> None:
        self._channel_id = channel_id
        self._run = run
        self._bounds: dict[tuple[str, str], int] = {}
        self._committed: dict[tuple[str, str], CheckpointPosition] = {}
        adopt_commit_order()
        blob = _proposal_blob(run)
        run.checkpoint_proposals = blob
        self.proposals = _load_proposals(blob)

    def durable(self, node_id: str, stream: str) -> CheckpointPosition | None:
        return get_checkpoint_store().read(self._channel_id, node_id, stream)

    def proposed(self, node_id: str, stream: str) -> CheckpointPosition | None:
        return self.proposals.get((node_id, stream))

    def stored(self, node_id: str, stream: str) -> CheckpointPosition | None:
        return _max_position(
            self.durable(node_id, stream), self.proposed(node_id, stream)
        )

    def bound(self, node_id: str, stream: str) -> int:
        key = (node_id, stream)
        if key not in self._bounds:
            self._bounds[key] = capture_bound(stream)
        return self._bounds[key]

    def propose(self, node_id: str, stream: str, position: CheckpointPosition) -> None:
        key = (node_id, stream)
        current = self.proposals.get(key)
        if current is not None and not _ahead(position, current):
            return
        self.proposals[key] = position
        blob = _dump_proposals(self.proposals)
        self._run.checkpoint_proposals = blob
        get_run_store().set_checkpoint_proposals(self._run.job_id, blob)

    def commit(
        self, node_ids: Collection[str] | None = None
    ) -> tuple[bool, list[CommittedCursor]]:
        if self._run.stop_at_node_id:
            return False, []
        selected = None if node_ids is None else {str(nid) for nid in node_ids}
        store = get_checkpoint_store()
        committed: list[CommittedCursor] = []
        for (node_id, stream), position in sorted(self.proposals.items()):
            if selected is not None and node_id not in selected:
                continue
            prev = self._committed.get((node_id, stream))
            if prev is not None and not _ahead(position, prev):
                continue
            store.advance(self._channel_id, node_id, stream, position)
            self._committed[(node_id, stream)] = position
            committed.append(
                CommittedCursor(
                    node_id=node_id, stream=stream, sequence=position.seq
                )
            )
        return True, committed


def advance_from_run(run: Any) -> None:
    """Move cursors to the greater of the stored position and this run's proposals.

    A run that did not complete, or that stopped at one node, proposes nothing
    that is kept. Draft and published runs both advance.
    """
    if getattr(run, "outcome", None) != "completed":
        return
    if getattr(run, "stop_at_node_id", None):
        return
    adopt_commit_order()
    proposals = _load_proposals(_proposal_blob(run))
    store = get_checkpoint_store()
    for (node_id, stream), position in proposals.items():
        store.advance(run.channel_id, node_id, stream, position)


def _max_position(
    left: CheckpointPosition | None, right: CheckpointPosition | None
) -> CheckpointPosition | None:
    if left is None:
        return right
    if right is None:
        return left
    return _later(left, right)


def _proposal_blob(run: Any) -> Any:
    """Proposals stored for this run. A persistent run is read from the row."""
    if get_settings().store_backend != "persistent":
        return getattr(run, "checkpoint_proposals", None)
    with session_scope() as session:
        return session.execute(
            text(
                "SELECT checkpoint_proposals FROM channel_runs WHERE job_id = :job_id"
            ),
            {"job_id": run.job_id},
        ).scalar()


_adopted = False
_adopt_guard = threading.Lock()


def adopt_commit_order() -> bool:
    """Rewrite stored transaction ids into commit sequences once.

    Returns true only when this call performs the rewrite. A memory store and a
    database that has not yet added the epoch row are left unchanged.
    """
    global _adopted
    if _adopted or get_settings().store_backend != "persistent":
        return False
    with _adopt_guard:
        return _adopt_once()


def _adopt_once() -> bool:
    global _adopted
    with session_scope() as session:
        if (
            session.execute(
                text("SELECT to_regclass('public.change_log_cursor_epoch')")
            ).scalar()
            is None
        ):
            return False
        adopted = session.execute(
            text("SELECT adopted FROM change_log_cursor_epoch WHERE id = 1 FOR UPDATE")
        ).scalar()
        if adopted:
            _adopted = True
            return False
        rows = session.execute(
            text(
                "SELECT channel_id, node_id, stream, position_xact, position_seq "
                "FROM channel_checkpoints"
            )
        ).all()
        mapped: list[tuple[Any, CheckpointPosition]] = []
        if rows:
            if not commit_seq_ready():
                return False

            for row in rows:
                mapped.append(
                    (
                        row,
                        legacy_commit_position(
                            str(row.stream),
                            int(row.position_xact),
                            int(row.position_seq),
                        ),
                    )
                )
        for row, position in mapped:
            session.execute(
                text(
                    "UPDATE channel_checkpoints "
                    "SET position_xact = :commit_seq, position_seq = :seq "
                    "WHERE channel_id = :channel_id AND node_id = :node_id "
                    "AND stream = :stream"
                ),
                {
                    "commit_seq": position.xact,
                    "seq": position.seq,
                    "channel_id": row.channel_id,
                    "node_id": row.node_id,
                    "stream": row.stream,
                },
            )
        session.execute(
            text(
                "UPDATE channel_runs SET checkpoint_proposals = NULL "
                "WHERE checkpoint_proposals IS NOT NULL"
            )
        )
        session.execute(
            text("UPDATE change_log_cursor_epoch SET adopted = true WHERE id = 1")
        )
    _adopted = True
    return True


def _load_proposals(blob: Any) -> dict[tuple[str, str], CheckpointPosition]:
    """Read proposals written by ``_dump_proposals``. ``None`` is an empty set."""
    if blob is None:
        return {}
    loaded: dict[tuple[str, str], CheckpointPosition] = {}
    for node_id, streams in blob.items():
        for stream, raw in streams.items():
            position = CheckpointPosition(xact=int(raw["xact"]), seq=int(raw["seq"]))
            loaded[(str(node_id), str(stream))] = position
    return loaded


def _dump_proposals(
    proposals: dict[tuple[str, str], CheckpointPosition],
) -> dict[str, dict[str, dict[str, Any]]]:
    blob: dict[str, dict[str, dict[str, Any]]] = {}
    for (node_id, stream), position in proposals.items():
        raw = {"xact": position.xact, "seq": position.seq}
        blob.setdefault(node_id, {})[stream] = raw
    return blob


_memory: MemoryCheckpointStore | None = None
_lock = threading.Lock()


def get_checkpoint_store() -> MemoryCheckpointStore | SqlCheckpointStore:
    settings = get_settings()
    if settings.store_backend == "memory":
        global _memory
        with _lock:
            if _memory is None:
                _memory = MemoryCheckpointStore()
            return _memory
    return SqlCheckpointStore()


def reset_checkpoint_store() -> None:
    global _memory
    with _lock:
        _memory = None
