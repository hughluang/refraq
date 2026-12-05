"""Checkpointed Change Log range for Read Changes and Changes Dataset.

Recording, purge-mark validity, start, bound, and proposal live here.
Open and read/land do not propose. The caller proposes after it succeeds.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from backend.channel.checkpoints import CheckpointPosition
from backend.entity.changes import (
    ChangeLogOff,
    ChangePosition,
    purge_mark,
    recording_enabled,
)
from backend.entity.errors import EntityNotFound
from backend.entity.heads import get_entity_head
from backend.entity.history.service import (
    ChangesDatasetShape,
    IncrementalChunkStream,
    IncrementalDatasetResult,
    IncrementalGroupingUnsafe,
    IncrementalPage,
    IncrementalPosition,
    iter_incremental_dataset_chunks,
    materialize_incremental_dataset,
    read_incremental,
)

if TYPE_CHECKING:
    from backend.channel.nodes.spec import CheckpointView

__all__ = [
    "ChangeRange",
    "ChangeRangeError",
    "iter_change_range_chunks",
    "land_change_range",
    "open_change_range",
    "propose_change_range",
    "read_change_range",
]

_OFF = "Change recording is off for this entity."
_INVALID = "Checkpoint is behind deleted change-log entries."
_UNRESOLVED = "Entity does not resolve"
_UNSAFE = "Net grouping has no clear projected identity."


class ChangeRangeError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class ChangeRange:
    """Start and bound for one node's Change Log stream."""

    node_id: str
    entity_id: str
    after: ChangePosition | None
    bound: int


@contextmanager
def _range_errors() -> Iterator[None]:
    """Known failures become ``ChangeRangeError``. Other exceptions propagate."""
    try:
        yield
    except ChangeLogOff:
        raise ChangeRangeError("CHANNEL_CHANGE_LOG_OFF", _OFF) from None
    except IncrementalGroupingUnsafe:
        raise ChangeRangeError("CHANNEL_CHANGE_LOG_GROUPING_UNSAFE", _UNSAFE) from None
    except EntityNotFound:
        raise ChangeRangeError("CHANNEL_NODE_FAILED", _UNRESOLVED) from None


def open_change_range(
    entity_id: str,
    node_id: str,
    session: CheckpointView,
    *,
    ignore_checkpoints: bool,
) -> ChangeRange:
    """Entity existence, recording, purge-mark validity, start, and bound.

    Does not propose and does not read entries. A missing entity fails here,
    before recording is consulted, so an id with no log row is not "recording off".
    """
    with _range_errors():
        if get_entity_head(entity_id) is None:
            raise EntityNotFound()
        if not recording_enabled(entity_id):
            raise ChangeRangeError("CHANNEL_CHANGE_LOG_OFF", _OFF)
        if not ignore_checkpoints:
            durable = session.durable(node_id, entity_id)
            mark = purge_mark(entity_id)
            if (
                durable is not None
                and mark is not None
                and (durable.xact, durable.seq) < (mark.xact, mark.seq)
            ):
                raise ChangeRangeError("CHANNEL_CHECKPOINT_INVALID", _INVALID)
        after = (
            session.proposed(node_id, entity_id)
            if ignore_checkpoints
            else session.stored(node_id, entity_id)
        )
        bound = session.bound(node_id, entity_id)
        return ChangeRange(
            node_id=node_id,
            entity_id=entity_id,
            after=_change_position(after),
            bound=bound,
        )


def read_change_range(
    opened: ChangeRange,
    *,
    limit: int,
    after: IncrementalPosition | None = None,
    sources: Collection[str] | None = None,
) -> IncrementalPage:
    """Projected page through ``read_incremental``. Does not propose.

    The operation loads the platform System Identity. This function does not
    take a user. ``after`` none resumes at the opened start, including the
    beginning of the stream. A later page passes the previous page's progress.
    """
    cursor = after
    if cursor is None and opened.after is not None:
        cursor = IncrementalPosition(
            commit_seq=opened.after.xact, seq=opened.after.seq
        )
    with _range_errors():
        return read_incremental(
            opened.entity_id,
            after=cursor,
            bound=opened.bound,
            limit=limit,
            sources=sources,
        )


def iter_change_range_chunks(
    opened: ChangeRange,
    *,
    limit: int,
    columns: Sequence[str] | None = None,
    shape: ChangesDatasetShape = "entries",
    sources: Collection[str] | None = None,
    page_size: int = 10_000,
    before_page: Callable[[], int | None] | None = None,
) -> IncrementalChunkStream:
    """Stream ``opened`` without landing a ``channel_dataset`` table.

    The purge-mark check runs after the scan is consumed. ``progress`` on the
    returned stream is set when ``chunks`` is exhausted.
    """
    cursor = (
        None
        if opened.after is None
        else IncrementalPosition(
            commit_seq=opened.after.xact, seq=opened.after.seq
        )
    )
    mark_before = purge_mark(opened.entity_id)
    inner = iter_incremental_dataset_chunks(
        opened.entity_id,
        after=cursor,
        bound=opened.bound,
        limit=limit,
        columns=columns,
        shape=shape,
        sources=sources,
        page_size=page_size,
        before_page=before_page,
    )
    holder = IncrementalChunkStream(chunks=iter(()))

    def _chunks() -> Iterator[list[tuple[object, ...]]]:
        try:
            with _range_errors():
                yield from inner.chunks
        finally:
            holder.progress = inner.progress
            holder.has_more = inner.has_more
            holder.row_count = inner.row_count
        with _range_errors():
            mark_after = purge_mark(opened.entity_id)
            if _purge_moved_past_start(opened.after, mark_before, mark_after):
                raise ChangeRangeError("CHANNEL_CHECKPOINT_INVALID", _INVALID)

    holder.chunks = _chunks()
    return holder


def land_change_range(
    opened: ChangeRange,
    relation: str,
    *,
    limit: int,
    columns: Sequence[str] | None = None,
    shape: ChangesDatasetShape = "entries",
    sources: Collection[str] | None = None,
    page_size: int = 10_000,
    before_page: Callable[[], int | None] | None = None,
    on_page_size: Callable[[int], None] | None = None,
) -> IncrementalDatasetResult:
    """Materialize ``opened`` into ``relation`` with opening/closing purge checks."""
    cursor = (
        None
        if opened.after is None
        else IncrementalPosition(
            commit_seq=opened.after.xact, seq=opened.after.seq
        )
    )
    mark_before = purge_mark(opened.entity_id)
    with _range_errors():
        result = materialize_incremental_dataset(
            opened.entity_id,
            relation,
            after=cursor,
            bound=opened.bound,
            limit=limit,
            columns=columns,
            shape=shape,
            sources=sources,
            page_size=page_size,
            before_page=before_page,
            on_page_size=on_page_size,
        )
    mark_after = purge_mark(opened.entity_id)
    if _purge_moved_past_start(opened.after, mark_before, mark_after):
        raise ChangeRangeError("CHANNEL_CHECKPOINT_INVALID", _INVALID)
    return result


def propose_change_range(
    session: CheckpointView,
    opened: ChangeRange,
    progress: IncrementalPosition | None,
) -> None:
    """Propose the operation's evaluated position. An empty scan proposes nothing.

    Call only after the caller has succeeded. The position is ``progress``,
    not the last row the caller wrote.
    """
    if progress is None:
        return
    session.propose(
        opened.node_id,
        opened.entity_id,
        CheckpointPosition(xact=progress.commit_seq, seq=progress.seq),
    )


def _purge_moved_past_start(
    start: ChangePosition | None,
    before: ChangePosition | None,
    after: ChangePosition | None,
) -> bool:
    """A purge that commits during the load and passes the start position."""
    if after is None:
        return False
    if before is not None and (after.xact, after.seq) <= (before.xact, before.seq):
        return False
    if start is None:
        return True
    return (start.xact, start.seq) < (after.xact, after.seq)


def _change_position(position: CheckpointPosition | None) -> ChangePosition | None:
    if position is None:
        return None
    return ChangePosition(xact=position.xact, seq=position.seq)
