"""Published historical reads for one Business Entity.

``read_history`` is the interactive page. ``read_incremental`` is the
commit-order page the platform System Identity consumes.
``materialize_incremental_dataset`` lands commit-order pages directly into a
``channel_dataset`` table on one entity-database connection, re-evaluating
System Identity policy per page.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Collection, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import text

from backend.admin.subjects import user_group_ids
from backend.admin.user_store import UserRecord, ensure_system_user, get_user_store
from backend.core.time import format_instant, utc_now
from backend.entity.access.compiler import compile_decisions, subject_outcome
from backend.entity.access.errors import EntityAccessCombinationLimit
from backend.entity.access.facts import Person
from backend.entity.access.masks import CLEAR
from backend.entity.access.plan import Head, load_head, load_policy
from backend.entity.access.readiness import _ensure_generated
from backend.entity.access.store import get_access_store
from backend.entity.change_log import (
    ChangeLogEntry,
    read_change_log,
    read_effective,
)
from backend.entity.changes import ChangeLogOff
from backend.entity.data.sql import set_write_timeouts
from backend.entity.datasets import (
    analyze_on,
    copy_rows_on,
    create_net_stage_on,
    create_table_on,
    drop_relation,
    drop_relation_on,
    net_stage_relation,
    relation_size_on,
)
from backend.entity.entity_db import get_entity_engine
from backend.entity.errors import (
    EntityChangeLogQueryUnsupported,
    EntityNotFound,
    EntityNotServing,
)
from backend.entity.history.bounds import _blank, _bound, _occurred_to_bound
from backend.entity.history.cursor import HistoryLookup, resolve_history_lookup
from backend.entity.history.incremental import (
    CHANGES_DATASET_COLUMNS,
    CHANGES_DATASET_NET_COLUMNS,
    DATASET_COLUMN_PG_TYPES,
    ChangesDatasetColumn,
    ChangesDatasetShape,
    IncrementalEvent,
    IncrementalGroupingUnsafe,
    IncrementalPlan,
    VersionMeta,
    compile_incremental_plan,
    execute_net_nosides_page,
    execute_nosides_dataset_page,
    execute_with_sides_page,
    finalize_net_dataset,
    format_dataset_rows,
    normalize_dataset_columns,
    select_net_final_rows,
    upsert_net_events,
)
from backend.entity.history.project import HistorySide, SideWork, project_sides
from backend.entity.reference_binding import frozen_reference_bindings_cover
from backend.entity.service import change_log_tables

__all__ = [
    "CHANGES_DATASET_COLUMNS",
    "CHANGES_DATASET_NET_COLUMNS",
    "ChangesDatasetColumn",
    "ChangesDatasetShape",
    "HistoryEvent",
    "HistoryPage",
    "HistorySide",
    "IncrementalDatasetResult",
    "IncrementalEvent",
    "IncrementalGroupingUnsafe",
    "IncrementalPage",
    "IncrementalPosition",
    "IncrementalChunkStream",
    "clear_cell",
    "iter_incremental_dataset_chunks",
    "materialize_incremental_dataset",
    "normalize_dataset_columns",
    "read_history",
    "read_incremental",
]

_INCREMENTAL_BATCH_SIZE = 10_000
_NOSIDES_BATCH_SIZE = 50_000
_SERVING_HEAD_PREDATES = (
    "Serving head predates reference snapshots; publish a new version"
)


@dataclass(frozen=True, slots=True)
class HistoryEvent:
    """One interactive event, newest sequence first. No physical table name."""

    sequence: int
    operation: str
    occurred_at: str
    source: str | None
    subject: str | None
    version_id: str
    version_number: int
    before: HistorySide
    after: HistorySide


@dataclass(frozen=True, slots=True)
class HistoryPage:
    """Visible events and the last candidate evaluated on this storage page.

    ``continuation`` is that candidate's sequence when another candidate may
    remain. It is absent only when this page did not fill the storage page.
    """

    events: list[HistoryEvent]
    continuation: int | None


@dataclass(frozen=True, slots=True)
class IncrementalPosition:
    """Last stored event fully evaluated. ``commit_seq`` is the resume bound."""

    commit_seq: int
    seq: int


@dataclass(frozen=True, slots=True)
class IncrementalPage:
    """Eligible events, the scan position, and whether stored candidates remain.

    ``progress`` is empty when the scan saw no stored event. ``has_more`` follows
    the stored candidate range, not the visible event count.
    """

    events: list[IncrementalEvent]
    progress: IncrementalPosition | None
    has_more: bool


@dataclass(frozen=True, slots=True)
class IncrementalDatasetResult:
    """Materialized row count, storage size, scan position, and overflow flag."""

    row_count: int
    size_bytes: int
    progress: IncrementalPosition | None
    has_more: bool


def read_history(
    entity_id: str,
    user: UserRecord,
    *,
    before_sequence: int | None = None,
    operation: str | None = None,
    source: str | None = None,
    subject: str | None = None,
    row_identity: str | None = None,
    version_id: str | None = None,
    row_id: str | None = None,
    occurred_from: str | None = None,
    occurred_to: str | None = None,
) -> HistoryPage:
    """One interactive page for an already resolved subject.

    Filters match the change-log list, including a fraction-less ``occurred_to``
    that covers the rest of that second. ``row_identity`` is business-key text.
    ``version_id`` and ``row_id`` together name one row of one logical version.
    A hit is an exact comparison on a visible side after projection. An event
    whose two visible projections are equal is omitted. The continuation is the
    last candidate evaluated on the storage page, including a candidate omitted
    from ``events``.
    """
    lookup = resolve_history_lookup(row_identity, version_id, row_id)
    head = load_head(entity_id)
    revision = get_access_store().revision(entity_id)
    policy, outcome, person = _authorize(user, head=head, revision=revision)
    index = _versions(entity_id)
    if lookup.row_identity is not None and not _key_can_be_clear(index, outcome):
        raise EntityChangeLogQueryUnsupported()
    version_row = _version_row(index, lookup)
    if lookup.row_id is not None and version_row is None:
        return HistoryPage(events=[], continuation=None)
    with get_entity_engine().begin() as conn:
        page = read_change_log(
            conn,
            entity_id,
            [item.table for item in index.values()],
            before_sequence=before_sequence,
            operation=operation,
            source=source,
            subject=_blank(subject),
            key_query=lookup.row_identity,
            version_row=version_row,
            occurred_from=_bound(occurred_from),
            occurred_to=_occurred_to_bound(occurred_to),
        )
        projected = _project(conn, page.items, index, policy, outcome, person)
    events = [
        HistoryEvent(
            sequence=entry.sequence,
            operation=entry.operation,
            occurred_at=format_instant(entry.occurred_at),
            source=entry.source,
            subject=entry.subject,
            version_id=version_id,
            version_number=version_number,
            before=before,
            after=after,
        )
        for entry, version_id, version_number, before, after in projected
        if _eligible(before, after)
        and not _same_projection(before, after)
        and _lookup_hit(
            index[entry.physical_table],
            before,
            after,
            lookup,
            policy,
        )
    ]
    return HistoryPage(events=events, continuation=page.next_before_sequence)


def read_incremental(
    entity_id: str,
    *,
    after: IncrementalPosition | None,
    bound: int,
    limit: int,
    sources: Collection[str] | None = None,
) -> IncrementalPage:
    """Commit-order page as the platform System Identity under one policy snapshot.

    ``limit`` is the candidate count, not a visible-event count. Equal projected
    updates stay. An event with no visible side is omitted and still advances
    ``progress``. Recording off raises ``ChangeLogOff``. Large limits stream in
    bounded internal SQL batches under the single call-start policy.
    """
    if limit < 1:
        raise ValueError("limit must be at least 1")
    user = ensure_system_user(get_user_store())
    head = load_head(entity_id)
    revision = get_access_store().revision(entity_id)
    policy, outcome, person = _authorize(user, head=head, revision=revision)
    index = _versions(entity_id)
    plan = compile_incremental_plan(
        policy=policy,
        outcome=outcome,
        person=person,
        versions=index,
    )
    events: list[IncrementalEvent] = []
    progress: IncrementalPosition | None = None
    has_more = False
    scanned = 0
    cursor_commit = None if after is None else after.commit_seq
    with get_entity_engine().begin() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        effective = read_effective(conn, entity_id)
        if effective is None or not effective.recording:
            raise ChangeLogOff()
        while scanned < limit:
            batch_limit = min(_INCREMENTAL_BATCH_SIZE, limit - scanned)
            summary, raw_events = execute_with_sides_page(
                conn,
                plan,
                entity_id=entity_id,
                after_commit=cursor_commit,
                bound_commit=bound,
                page_limit=batch_limit,
                sources=sources,
            )
            if summary.scanned_count == 0:
                has_more = False
                break
            assert summary.last_commit_seq is not None
            assert summary.last_seq is not None
            events.extend(raw_events)
            progress = IncrementalPosition(
                commit_seq=summary.last_commit_seq,
                seq=summary.last_seq,
            )
            cursor_commit = summary.last_commit_seq
            scanned += summary.scanned_count
            has_more = summary.has_more
            if not summary.has_more:
                break
    return IncrementalPage(events=events, progress=progress, has_more=has_more)


def materialize_incremental_dataset(
    entity_id: str,
    relation: str,
    *,
    after: IncrementalPosition | None,
    bound: int,
    limit: int,
    columns: Sequence[str] | None = None,
    shape: ChangesDatasetShape = "entries",
    sources: Collection[str] | None = None,
    page_size: int = _INCREMENTAL_BATCH_SIZE,
    before_page: Callable[[], int | None] | None = None,
    on_page_size: Callable[[int], None] | None = None,
) -> IncrementalDatasetResult:
    """Materialize bounded incremental Change Log rows into ``relation``.

    Uses short per-page transactions on the entity database and caches compiled
    System Identity plans across pages while ``(access_revision, head_version_id)``
    and active grant expiries remain unchanged.
    """
    if limit < 1:
        raise ValueError("limit must be at least 1")
    if page_size < 1:
        raise ValueError("page_size must be at least 1")
    selected = normalize_dataset_columns(columns, shape=shape)
    pg_columns = [(col, DATASET_COLUMN_PG_TYPES[col]) for col in selected]

    row_count = 0
    scanned = 0
    progress: IncrementalPosition | None = None
    has_more = False
    cursor_commit = None if after is None else after.commit_seq
    user = ensure_system_user(get_user_store())
    cache = _PagePlanCache(entity_id=entity_id, columns=selected, shape=shape)
    stage_relation = net_stage_relation(relation) if shape == "net" else ""
    stage_created = False

    with get_entity_engine().begin() as conn:
        if before_page is not None:
            rem_ms = before_page()
            if rem_ms is not None:
                set_write_timeouts(conn, max(1, int(rem_ms)))
        copy_columns = create_table_on(conn, relation, pg_columns)
        if shape == "net":
            create_net_stage_on(conn, stage_relation)
            stage_created = True

    try:
        while scanned < limit:
            if scanned > 0 and before_page is not None:
                before_page()

            plan = cache.resolve(user)
            effective_page_size = (
                _NOSIDES_BATCH_SIZE
                if not plan.want_sides and page_size == _INCREMENTAL_BATCH_SIZE
                else page_size
            )
            batch_limit = min(effective_page_size, limit - scanned)

            with get_entity_engine().begin() as conn:
                if before_page is not None:
                    rem_ms = before_page()
                    if rem_ms is not None:
                        set_write_timeouts(conn, max(1, int(rem_ms)))
                effective = read_effective(conn, entity_id)
                if effective is None or not effective.recording:
                    raise ChangeLogOff()

                if shape == "net":
                    if not plan.want_sides:
                        summary = execute_net_nosides_page(
                            conn,
                            plan,
                            entity_id=entity_id,
                            net_stage_relation=stage_relation,
                            after_commit=cursor_commit,
                            bound_commit=bound,
                            page_limit=batch_limit,
                            base_ord=scanned,
                            sources=sources,
                        )
                    else:
                        summary, raw_events = execute_with_sides_page(
                            conn,
                            plan,
                            entity_id=entity_id,
                            after_commit=cursor_commit,
                            bound_commit=bound,
                            page_limit=batch_limit,
                            sources=sources,
                        )
                        upsert_net_events(
                            conn, stage_relation, raw_events, base_ord=scanned
                        )
                elif not plan.want_sides:
                    summary, inserted = execute_nosides_dataset_page(
                        conn,
                        plan,
                        entity_id=entity_id,
                        relation=relation,
                        after_commit=cursor_commit,
                        bound_commit=bound,
                        page_limit=batch_limit,
                        base_ord=row_count,
                        sources=sources,
                    )
                    row_count += inserted
                else:
                    summary, raw_events = execute_with_sides_page(
                        conn,
                        plan,
                        entity_id=entity_id,
                        after_commit=cursor_commit,
                        bound_commit=bound,
                        page_limit=batch_limit,
                        sources=sources,
                    )
                    rows = format_dataset_rows(raw_events, selected)
                    if rows:
                        copy_rows_on(
                            conn,
                            relation,
                            copy_columns,
                            rows,
                            start_ord=row_count + 1,
                        )
                        row_count += len(rows)

                page_bytes = relation_size_on(conn, relation)
                if shape == "net":
                    page_bytes += relation_size_on(conn, stage_relation)

            if summary.scanned_count == 0:
                has_more = False
                break

            assert summary.last_commit_seq is not None
            assert summary.last_seq is not None
            progress = IncrementalPosition(
                commit_seq=summary.last_commit_seq,
                seq=summary.last_seq,
            )
            cursor_commit = summary.last_commit_seq
            scanned += summary.scanned_count
            has_more = summary.has_more
            if on_page_size is not None:
                on_page_size(page_bytes)
            if not summary.has_more:
                break

        with get_entity_engine().begin() as conn:
            if before_page is not None:
                rem_ms = before_page()
                if rem_ms is not None:
                    set_write_timeouts(conn, max(1, int(rem_ms)))
            if shape == "net":
                row_count = finalize_net_dataset(
                    conn, stage_relation, relation, selected
                )
                drop_relation_on(conn, stage_relation)
                stage_created = False
            analyze_on(conn, relation)
            size = relation_size_on(conn, relation)
        if shape == "net" and on_page_size is not None:
            on_page_size(size)
    finally:
        if stage_created:
            try:
                drop_relation(stage_relation)
            except Exception:  # noqa: BLE001
                pass

    return IncrementalDatasetResult(
        row_count=row_count,
        size_bytes=size,
        progress=progress,
        has_more=has_more,
    )


@dataclass
class IncrementalChunkStream:
    """Row chunks from one incremental scan, filled when ``chunks`` is exhausted."""

    chunks: Iterator[list[tuple[Any, ...]]]
    progress: IncrementalPosition | None = None
    has_more: bool = False
    row_count: int = 0


def iter_incremental_dataset_chunks(
    entity_id: str,
    *,
    after: IncrementalPosition | None,
    bound: int,
    limit: int,
    columns: Sequence[str] | None = None,
    shape: ChangesDatasetShape = "entries",
    sources: Collection[str] | None = None,
    page_size: int = _INCREMENTAL_BATCH_SIZE,
    before_page: Callable[[], int | None] | None = None,
) -> IncrementalChunkStream:
    """Yield projected change rows without a ``channel_dataset`` table.

    ``entries`` yields each page as it is read. ``net`` folds on one
    connection in a temporary table, then yields the surviving rows.
    ``progress`` and ``has_more`` are set once ``chunks`` is exhausted.
    """
    if limit < 1:
        raise ValueError("limit must be at least 1")
    if page_size < 1:
        raise ValueError("page_size must be at least 1")
    selected = normalize_dataset_columns(columns, shape=shape)
    stream = IncrementalChunkStream(chunks=iter(()))

    def _generate() -> Iterator[list[tuple[Any, ...]]]:
        row_count = 0
        scanned = 0
        progress: IncrementalPosition | None = None
        has_more = False
        cursor_commit = None if after is None else after.commit_seq
        user = ensure_system_user(get_user_store())
        cache = _PagePlanCache(entity_id=entity_id, columns=selected, shape=shape)
        conn = get_entity_engine().connect()
        stage = ""
        try:
            if shape == "net":
                quoted = f'pg_temp."refraq_net_{uuid.uuid4().hex[:12]}"'
                with conn.begin():
                    _create_net_temp(conn, quoted)
                stage = quoted
            while scanned < limit:
                if scanned > 0 and before_page is not None:
                    before_page()
                plan = cache.resolve(user)
                effective_page_size = (
                    _NOSIDES_BATCH_SIZE
                    if not plan.want_sides and page_size == _INCREMENTAL_BATCH_SIZE
                    else page_size
                )
                batch_limit = min(effective_page_size, limit - scanned)
                page_rows: list[tuple[Any, ...]] = []
                with conn.begin():
                    if before_page is not None:
                        rem_ms = before_page()
                        if rem_ms is not None:
                            set_write_timeouts(conn, max(1, int(rem_ms)))
                    effective = read_effective(conn, entity_id)
                    if effective is None or not effective.recording:
                        raise ChangeLogOff()
                    if shape == "net":
                        if not plan.want_sides:
                            summary = execute_net_nosides_page(
                                conn,
                                plan,
                                entity_id=entity_id,
                                net_stage_relation=stage,
                                after_commit=cursor_commit,
                                bound_commit=bound,
                                page_limit=batch_limit,
                                base_ord=scanned,
                                sources=sources,
                            )
                        else:
                            summary, raw_events = execute_with_sides_page(
                                conn,
                                plan,
                                entity_id=entity_id,
                                after_commit=cursor_commit,
                                bound_commit=bound,
                                page_limit=batch_limit,
                                sources=sources,
                            )
                            upsert_net_events(
                                conn, stage, raw_events, base_ord=scanned
                            )
                    elif not plan.want_sides:
                        summary, _inserted = execute_nosides_dataset_page(
                            conn,
                            plan,
                            entity_id=entity_id,
                            relation=None,
                            after_commit=cursor_commit,
                            bound_commit=bound,
                            page_limit=batch_limit,
                            base_ord=row_count,
                            sources=sources,
                            collect_rows=page_rows,
                        )
                    else:
                        summary, raw_events = execute_with_sides_page(
                            conn,
                            plan,
                            entity_id=entity_id,
                            after_commit=cursor_commit,
                            bound_commit=bound,
                            page_limit=batch_limit,
                            sources=sources,
                        )
                        page_rows = format_dataset_rows(raw_events, selected)
                if summary.scanned_count == 0:
                    has_more = False
                    break
                assert summary.last_commit_seq is not None
                assert summary.last_seq is not None
                progress = IncrementalPosition(
                    commit_seq=summary.last_commit_seq,
                    seq=summary.last_seq,
                )
                cursor_commit = summary.last_commit_seq
                scanned += summary.scanned_count
                has_more = summary.has_more
                if shape != "net" and page_rows:
                    row_count += len(page_rows)
                    yield page_rows
                if not summary.has_more:
                    break
            if shape == "net":
                with conn.begin():
                    if before_page is not None:
                        rem_ms = before_page()
                        if rem_ms is not None:
                            set_write_timeouts(conn, max(1, int(rem_ms)))
                    final_rows = select_net_final_rows(conn, stage, selected)
                row_count = len(final_rows)
                step = max(1, page_size)
                for start in range(0, row_count, step):
                    yield final_rows[start : start + step]
            stream.row_count = row_count
            stream.progress = progress
            stream.has_more = has_more
        finally:
            if stage:
                try:
                    with conn.begin():
                        conn.exec_driver_sql(f"DROP TABLE IF EXISTS {stage}")
                except Exception:
                    conn.invalidate()
            conn.close()

    stream.chunks = _generate()
    return stream


def _create_net_temp(conn: Any, quoted: str) -> None:
    conn.exec_driver_sql(
        f"CREATE TEMP TABLE {quoted} ("
        "physical_table text NOT NULL, "
        "identity_kind text NOT NULL, "
        "identity_key text NOT NULL, "
        "first_ord bigint NOT NULL, "
        "first_op text NOT NULL, "
        "first_seq bigint NOT NULL, "
        "first_before jsonb, "
        "last_op text NOT NULL, "
        "last_seq bigint NOT NULL, "
        "occurred_at text NOT NULL, "
        "source text, "
        "subject text, "
        "version_id text NOT NULL, "
        "version_number bigint NOT NULL, "
        "row_id bigint, "
        "business_key jsonb, "
        "last_after jsonb, "
        "PRIMARY KEY (physical_table, identity_kind, identity_key)"
        ") ON COMMIT PRESERVE ROWS"
    )


@dataclass(slots=True)
class _PagePlanCache:
    entity_id: str
    columns: tuple[ChangesDatasetColumn, ...]
    shape: ChangesDatasetShape
    revision: int | None = None
    head_version_id: str | None = None
    earliest_valid_until: datetime | None = None
    plan: IncrementalPlan | None = None

    def resolve(self, user: UserRecord) -> IncrementalPlan:
        revision = get_access_store().revision(self.entity_id)
        head = load_head(self.entity_id)
        now = utc_now()
        if (
            self.plan is not None
            and self.revision == revision
            and self.head_version_id == head.version_id
            and (
                self.earliest_valid_until is None
                or now < self.earliest_valid_until
            )
        ):
            return self.plan
        policy, outcome, person = _authorize(user, head=head, revision=revision)
        index = _versions(self.entity_id)
        plan = compile_incremental_plan(
            policy=policy,
            outcome=outcome,
            person=person,
            versions=index,
            columns=self.columns,
            shape=self.shape,
        )
        valid_untils = [
            grant.valid_until
            for grant in policy.grants
            if grant.id in plan.active_ids and grant.valid_until is not None
        ]
        self.revision = revision
        self.head_version_id = head.version_id
        self.earliest_valid_until = min(valid_untils) if valid_untils else None
        self.plan = plan
        return plan


def _authorize(
    user: UserRecord,
    *,
    head: Head,
    revision: int,
) -> tuple[Any, Any, Person]:
    person = Person(
        user_id=user.id,
        role_id=user.role_id,
        group_ids=user_group_ids(user.id),
    )
    policy = load_policy(head, revision, people=(person,))
    compiled = compile_decisions(policy)
    if (
        compiled.shapes
        and frozen_reference_bindings_cover(
            list(policy.source_attributes), policy.reference_snapshots
        )
        is None
    ):
        raise EntityNotServing(_SERVING_HEAD_PREDATES)
    outcome = subject_outcome(
        compiled, policy, person, action="read", narrow=None
    )
    if outcome.over_limit:
        raise EntityAccessCombinationLimit(
            "access configuration over limit for this subject"
        )
    if outcome.hidden or not outcome.grant_ids or outcome.shape is None:
        raise EntityNotFound()
    _ensure_generated(head, outcome, revision, user_id=user.id)
    return policy, outcome, person


def _versions(entity_id: str) -> dict[str, VersionMeta]:
    found: dict[str, VersionMeta] = {}
    for table in change_log_tables(entity_id):
        assert table.version_id is not None
        assert table.version_number is not None
        found[table.physical_table] = VersionMeta(
            version_id=table.version_id,
            version_number=table.version_number,
            table=table,
        )
    return found


def _project(
    conn: Any,
    entries: list[ChangeLogEntry],
    index: dict[str, VersionMeta],
    policy: Any,
    outcome: Any,
    person: Person,
) -> list[tuple[ChangeLogEntry, str, int, HistorySide, HistorySide]]:
    works: list[SideWork] = []
    located: list[tuple[ChangeLogEntry, VersionMeta]] = []
    for entry in entries:
        version = index[entry.physical_table]
        located.append((entry, version))
        snapshots = version.table.reference_snapshots
        attributes = version.table.attributes
        works.append(
            SideWork(
                image=entry.before,
                attributes=attributes,
                reference_snapshots=snapshots,
            )
        )
        works.append(
            SideWork(
                image=entry.after,
                attributes=attributes,
                reference_snapshots=snapshots,
            )
        )
    projected = project_sides(conn, works, policy, outcome, person)
    return [
        (
            entry,
            version.version_id,
            version.version_number,
            projected[2 * offset],
            projected[2 * offset + 1],
        )
        for offset, (entry, version) in enumerate(located)
    ]


def _projected_key_name(version: VersionMeta, policy: Any) -> str | None:
    """Current attribute name of the key that version declares.

    None means the version declares no Business Key. A declared key that has
    left the head still returns the stored name, so a consumer does not treat
    the version as unkeyed.
    """
    historical = version.table.business_key
    if not historical:
        return None
    attr = next(
        (item for item in version.table.attributes if item.name == historical),
        None,
    )
    attribute_id = None if attr is None else attr.attribute_id
    if attribute_id:
        for fact in policy.attributes:
            if fact.attribute_id == attribute_id:
                return str(fact.name)
    return historical


def _eligible(before: HistorySide, after: HistorySide) -> bool:
    return before.state == "visible" or after.state == "visible"


def _same_projection(before: HistorySide, after: HistorySide) -> bool:
    return (
        before.state == "visible"
        and after.state == "visible"
        and before.values == after.values
    )


def _key_can_be_clear(index: dict[str, VersionMeta], outcome: Any) -> bool:
    """True when some version's Business Key can be a clear cell.

    Always masked, always withheld, and absent from the caller's shape are
    not clear. A row-varying mask still counts when one grant mode is clear.
    """
    for version in index.values():
        attribute_id = _business_key_id(version)
        if attribute_id is None:
            continue
        for column in outcome.columns:
            if column.attr.attribute_id != attribute_id:
                continue
            if any(mode == CLEAR for _grant_id, mode in column.grant_modes):
                return True
    return False


def _business_key_id(version: VersionMeta) -> str | None:
    name = version.table.business_key
    if not name:
        return None
    for attr in version.table.attributes:
        if attr.name == name and attr.attribute_id:
            return attr.attribute_id
    return None


def _version_row(
    index: dict[str, VersionMeta], lookup: HistoryLookup
) -> tuple[str, str] | None:
    if lookup.row_id is None:
        return None
    for version in index.values():
        if version.version_id == lookup.version_id:
            return (version.table.physical_table, str(lookup.row_id))
    return None


def _lookup_hit(
    version: VersionMeta,
    before: HistorySide,
    after: HistorySide,
    lookup: HistoryLookup,
    policy: Any,
) -> bool:
    if lookup.row_identity is None and lookup.row_id is None:
        return True
    if lookup.row_identity is not None:
        name = _projected_key_name(version, policy)
        return _key_hit(before, name, lookup.row_identity) or _key_hit(
            after, name, lookup.row_identity
        )
    return _row_hit(before, lookup.row_id) or _row_hit(after, lookup.row_id)


def _key_hit(side: HistorySide, name: str | None, query: str) -> bool:
    if name is None:
        return False
    value = clear_cell(side, name)
    if isinstance(value, bool) or value is None:
        return False
    if isinstance(value, str):
        return value == query
    if isinstance(value, int):
        return str(value) == query
    return False


def _row_hit(side: HistorySide, row_id: int | None) -> bool:
    value = clear_cell(side, "row_id")
    return isinstance(value, int) and not isinstance(value, bool) and value == row_id


def clear_cell(side: HistorySide, name: str) -> Any:
    """A visible cell that is present, not masked, and not withheld.

    ``None`` means the cell is not a clear value. A stored null is also
    ``None``.
    """
    if side.state != "visible" or side.values is None:
        return None
    if name in side.masked:
        return None
    if name not in side.values:
        return None
    withheld = side.values.get("__withheld")
    if isinstance(withheld, list) and name in {str(item) for item in withheld}:
        return None
    return side.values[name]
