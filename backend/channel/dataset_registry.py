"""Platform registry of run-scoped dataset tables.

``channel_datasets.job_id`` is a plain column, not a foreign key to
``channel_runs.job_id``. The physical table lives in the entity database, so
deleting a run record cannot drop it. ``ON DELETE CASCADE`` would remove the
only stored relation name before a later purge could drop the table.
``expires_at`` stays null until a terminal job is sealed from ``finished_at``.
"""

from __future__ import annotations

import copy
import logging
import threading
import uuid
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.sql.elements import TextClause

from backend.channel.dataset_storage import LocalFileDatasetStorage, get_dataset_storage
from backend.channel.dataset_storage.types import column_metadata_from_specs
from backend.channel.errors import TemporalTargetIncompatible
from backend.channel.models import (
    CHANNEL_DATASET_ACTIVE_PREDICATE_SQL,
    CHANNEL_DATASET_DROPPED_PREDICATE_SQL,
    ChannelDatasetRow,
)
from backend.channel.parameters import (
    channel_dataset_max_active_count,
    channel_dataset_max_total_gb,
    channel_dataset_retention_days,
    channel_dataset_success_retention_hours,
)
from backend.channel.run_store import get_run_store
from backend.core.config import get_settings
from backend.core.db import session_scope
from backend.core.staging_types import StagingColumnType
from backend.core.time import utc_now
from backend.entity.datasets import (
    any_row_exists,
    append_chunks,
    append_from_dataset,
    column_types,
    drop_relation,
    iter_dataset_chunks,
    list_dataset_relations,
    read_keyset_page,
    stream_query_rows,
)
from backend.jobs.store import TERMINAL, get_job_store

__all__ = [
    "DatasetColumnSpec",
    "DatasetQuotaExceeded",
    "DatasetRecord",
    "DatasetRegistry",
    "MemoryDatasetStore",
    "SqlDatasetStore",
    "dataset_belongs_to_run",
    "get_dataset_store",
    "postgres_relation",
    "reset_dataset_store",
]

logger = logging.getLogger(__name__)

_CAPACITY_STATUSES = frozenset({"loading", "ready"})


def _active_status_sql() -> TextClause:
    """Fresh clause so each statement can inline the partial-index predicate."""
    return text(CHANNEL_DATASET_ACTIVE_PREDICATE_SQL)


def _dropped_status_sql() -> TextClause:
    return text(CHANNEL_DATASET_DROPPED_PREDICATE_SQL)


# pg_total_relation_size is bytes. One gigabyte of the capacity parameter is 2**30 bytes.
_BYTES_PER_GB = 1024**3


@dataclass
class DatasetRecord:
    id: str
    job_id: str
    node_id: str
    seq: int
    relation: str | None
    columns: list[dict[str, Any]]
    row_count: int
    size_bytes: int
    status: str
    created_at: datetime
    expires_at: datetime | None = None
    root_job_id: str | None = None
    storage_kind: str = "pg_unlogged"
    storage_uri: str | None = None

    def __post_init__(self) -> None:
        if self.root_job_id is None:
            self.root_job_id = self.job_id


@dataclass(frozen=True, slots=True)
class DatasetColumnSpec:
    """One loaded column. ``type`` on the registry row is the PostgreSQL type used.

    The second positional argument is a Normalized Type name or a
    ``StagingColumnType``. Keyword ``staging_type`` does the same.
    """

    name: str
    normalized_type: str
    precision: int | None = None
    scale: int | None = None
    with_time_zone: bool = False
    temporal_kind: str | None = None
    nullable: bool | None = None

    def __init__(
        self,
        name: str,
        normalized_type: str | StagingColumnType | None = None,
        precision: int | None = None,
        scale: int | None = None,
        with_time_zone: bool = False,
        temporal_kind: str | None = None,
        nullable: bool | None = None,
        staging_type: StagingColumnType | None = None,
    ) -> None:
        if isinstance(normalized_type, StagingColumnType):
            staging_type = normalized_type
            normalized_type = None
        if staging_type is not None:
            normalized_type = staging_type.normalized_type
            precision = staging_type.precision
            scale = staging_type.scale
            with_time_zone = staging_type.with_time_zone
            temporal_kind = staging_type.temporal_kind
        elif not isinstance(normalized_type, str):
            raise TypeError("normalized_type is required")
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "normalized_type", normalized_type)
        object.__setattr__(self, "precision", precision)
        object.__setattr__(self, "scale", scale)
        object.__setattr__(self, "with_time_zone", with_time_zone)
        object.__setattr__(self, "temporal_kind", temporal_kind)
        object.__setattr__(self, "nullable", nullable)

    @property
    def staging_type(self) -> StagingColumnType:
        return StagingColumnType(
            self.normalized_type,
            precision=self.precision,
            scale=self.scale,
            with_time_zone=self.with_time_zone,
            temporal_kind=self.temporal_kind,
        )


class DatasetQuotaExceeded(Exception):
    """Loading and ready datasets are already at the capacity ceiling."""

    code = "CHANNEL_DATASET_QUOTA_EXCEEDED"

    def __init__(self) -> None:
        super().__init__(self.code)


class MemoryDatasetStore:
    """In-memory registry rows. Copies on save and read."""

    def __init__(self) -> None:
        self._rows: dict[str, DatasetRecord] = {}
        self._lock = threading.Lock()

    def save(self, record: DatasetRecord) -> None:
        with self._lock:
            self._rows[record.id] = copy.deepcopy(record)

    def get(self, dataset_id: str) -> DatasetRecord | None:
        with self._lock:
            record = self._rows.get(dataset_id)
            return None if record is None else copy.deepcopy(record)

    def used_bytes(self) -> int:
        with self._lock:
            return sum(
                row.size_bytes for row in self._rows.values() if row.status in _CAPACITY_STATUSES
            )

    def active_count(self) -> int:
        with self._lock:
            return sum(
                1 for row in self._rows.values() if row.status in _CAPACITY_STATUSES
            )

    def seal_null_expiry(self, root_job_id: str, expires_at: datetime) -> None:
        with self._lock:
            for record in self._rows.values():
                if record.root_job_id == root_job_id and record.expires_at is None:
                    record.expires_at = expires_at

    def unsealed_job_ids(self) -> list[str]:
        with self._lock:
            return list(
                {
                    record.root_job_id
                    for record in self._rows.values()
                    if record.expires_at is None and record.status in _CAPACITY_STATUSES
                }
            )

    def list_unsealed_active(self) -> list[DatasetRecord]:
        with self._lock:
            return [
                copy.deepcopy(record)
                for record in self._rows.values()
                if record.expires_at is None and record.status in _CAPACITY_STATUSES
            ]

    def list_for_jobs(self, job_ids: Sequence[str]) -> list[DatasetRecord]:
        wanted = set(job_ids)
        if not wanted:
            return []
        with self._lock:
            return [
                copy.deepcopy(record)
                for record in self._rows.values()
                if record.job_id in wanted or record.root_job_id in wanted
            ]

    def page_active(self, *, limit: int, offset: int) -> tuple[list[DatasetRecord], int]:
        """Loading and ready rows, largest first. ``total`` is that filtered count."""
        with self._lock:
            rows = [
                copy.deepcopy(record)
                for record in self._rows.values()
                if record.status in _CAPACITY_STATUSES
            ]
        rows.sort(
            key=lambda record: (record.size_bytes, record.created_at, record.id),
            reverse=True,
        )
        return rows[offset : offset + limit], len(rows)

    def list_expired(self, now: datetime) -> list[DatasetRecord]:
        with self._lock:
            return [
                copy.deepcopy(record)
                for record in self._rows.values()
                if record.expires_at is not None
                and record.expires_at <= now
                and record.status in _CAPACITY_STATUSES
            ]

    def active_relations(self) -> set[str]:
        with self._lock:
            return {
                record.relation
                for record in self._rows.values()
                if record.status in _CAPACITY_STATUSES and record.relation is not None
            }

    def active_uris(self) -> set[str]:
        with self._lock:
            return {
                record.storage_uri
                for record in self._rows.values()
                if record.status in _CAPACITY_STATUSES and record.storage_uri is not None
            }

    def delete_dropped_before(self, cutoff: datetime) -> int:
        """Delete ``dropped`` rows created before ``cutoff``. Returns the count."""
        with self._lock:
            stale = [
                dataset_id
                for dataset_id, record in self._rows.items()
                if record.status == "dropped" and record.created_at < cutoff
            ]
            for dataset_id in stale:
                del self._rows[dataset_id]
            return len(stale)


class SqlDatasetStore:
    """Platform-database registry rows."""

    def save(self, record: DatasetRecord) -> None:
        with session_scope() as session:
            row = session.get(ChannelDatasetRow, record.id)
            if row is None:
                session.add(_to_row(record))
                return
            _apply(row, record)

    def get(self, dataset_id: str) -> DatasetRecord | None:
        with session_scope() as session:
            row = session.get(ChannelDatasetRow, dataset_id)
            return None if row is None else _from_row(row)

    def used_bytes(self) -> int:
        with session_scope() as session:
            value = session.scalar(
                select(func.coalesce(func.sum(ChannelDatasetRow.size_bytes), 0)).where(
                    _active_status_sql()
                )
            )
            return int(value)

    def active_count(self) -> int:
        with session_scope() as session:
            value = session.scalar(
                select(func.count())
                .select_from(ChannelDatasetRow)
                .where(_active_status_sql())
            )
            return int(value or 0)

    def seal_null_expiry(self, root_job_id: str, expires_at: datetime) -> None:
        with session_scope() as session:
            session.execute(
                update(ChannelDatasetRow)
                .where(
                    ChannelDatasetRow.root_job_id == root_job_id,
                    ChannelDatasetRow.expires_at.is_(None),
                )
                .values(expires_at=expires_at)
            )

    def unsealed_job_ids(self) -> list[str]:
        with session_scope() as session:
            rows = session.scalars(
                select(ChannelDatasetRow.root_job_id)
                .where(
                    _active_status_sql(),
                    ChannelDatasetRow.expires_at.is_(None),
                )
                .distinct()
            ).all()
            return [str(job_id) for job_id in rows]

    def list_unsealed_active(self) -> list[DatasetRecord]:
        with session_scope() as session:
            rows = session.scalars(
                select(ChannelDatasetRow).where(
                    _active_status_sql(),
                    ChannelDatasetRow.expires_at.is_(None),
                )
            ).all()
            return [_from_row(row) for row in rows]

    def list_for_jobs(self, job_ids: Sequence[str]) -> list[DatasetRecord]:
        if not job_ids:
            return []
        wanted = tuple(job_ids)
        with session_scope() as session:
            rows = session.scalars(
                select(ChannelDatasetRow).where(
                    ChannelDatasetRow.job_id.in_(wanted)
                    | ChannelDatasetRow.root_job_id.in_(wanted)
                )
            ).all()
            return [_from_row(row) for row in rows]

    def page_active(self, *, limit: int, offset: int) -> tuple[list[DatasetRecord], int]:
        """Loading and ready rows, largest first. ``total`` is a count, not a full load."""
        with session_scope() as session:
            total = session.scalar(
                select(func.count())
                .select_from(ChannelDatasetRow)
                .where(_active_status_sql())
            )
            rows = session.scalars(
                select(ChannelDatasetRow)
                .where(_active_status_sql())
                .order_by(
                    ChannelDatasetRow.size_bytes.desc(),
                    ChannelDatasetRow.created_at.desc(),
                    ChannelDatasetRow.id.desc(),
                )
                .limit(limit)
                .offset(offset)
            ).all()
            return [_from_row(row) for row in rows], int(total or 0)

    def list_expired(self, now: datetime) -> list[DatasetRecord]:
        with session_scope() as session:
            rows = session.scalars(
                select(ChannelDatasetRow).where(
                    _active_status_sql(),
                    ChannelDatasetRow.expires_at.is_not(None),
                    ChannelDatasetRow.expires_at <= now,
                )
            ).all()
            return [_from_row(row) for row in rows]

    def active_relations(self) -> set[str]:
        with session_scope() as session:
            rows = session.scalars(
                select(ChannelDatasetRow.relation).where(
                    _active_status_sql(),
                    ChannelDatasetRow.relation.is_not(None),
                )
            ).all()
            return {str(relation) for relation in rows if relation is not None}

    def active_uris(self) -> set[str]:
        with session_scope() as session:
            rows = session.scalars(
                select(ChannelDatasetRow.storage_uri).where(
                    _active_status_sql(),
                    ChannelDatasetRow.storage_uri.is_not(None),
                )
            ).all()
            return {str(uri) for uri in rows if uri is not None}

    def delete_dropped_before(self, cutoff: datetime) -> int:
        """Delete ``dropped`` rows created before ``cutoff``. Returns the count."""
        with session_scope() as session:
            result = session.execute(
                delete(ChannelDatasetRow).where(
                    _dropped_status_sql(),
                    ChannelDatasetRow.created_at < cutoff,
                )
            )
            return int(result.rowcount or 0)


def _to_row(record: DatasetRecord) -> ChannelDatasetRow:
    return ChannelDatasetRow(
        id=record.id,
        job_id=record.job_id,
        root_job_id=record.root_job_id,
        node_id=record.node_id,
        seq=record.seq,
        relation=record.relation,
        storage_kind=record.storage_kind,
        storage_uri=record.storage_uri,
        columns=copy.deepcopy(record.columns),
        row_count=record.row_count,
        size_bytes=record.size_bytes,
        status=record.status,
        created_at=record.created_at,
        expires_at=record.expires_at,
    )


def _apply(row: ChannelDatasetRow, record: DatasetRecord) -> None:
    row.job_id = record.job_id
    row.root_job_id = record.root_job_id
    row.node_id = record.node_id
    row.seq = record.seq
    row.relation = record.relation
    row.storage_kind = record.storage_kind
    row.storage_uri = record.storage_uri
    row.columns = copy.deepcopy(record.columns)
    row.row_count = record.row_count
    row.size_bytes = record.size_bytes
    row.status = record.status
    row.created_at = record.created_at
    row.expires_at = record.expires_at


def _from_row(row: ChannelDatasetRow) -> DatasetRecord:
    return DatasetRecord(
        id=row.id,
        job_id=row.job_id,
        root_job_id=row.root_job_id,
        node_id=row.node_id,
        seq=row.seq,
        relation=row.relation,
        storage_kind=row.storage_kind,
        storage_uri=row.storage_uri,
        columns=[dict(column) for column in row.columns],
        row_count=int(row.row_count),
        size_bytes=int(row.size_bytes),
        status=row.status,
        created_at=row.created_at,
        expires_at=row.expires_at,
    )


def _limit_bytes() -> int:
    return channel_dataset_max_total_gb() * _BYTES_PER_GB


class DatasetRegistry:
    """Create dataset tables and keep the registry row in step with them."""

    def __init__(
        self,
        store: MemoryDatasetStore | SqlDatasetStore,
        storage: LocalFileDatasetStorage | None = None,
    ) -> None:
        self._store = store
        self._storage = storage if storage is not None else get_dataset_storage()

    def create_from_query(
        self,
        *,
        job_id: str,
        node_id: str,
        seq: int,
        query: str,
        prepare: Callable[[Any], None] | None = None,
        params: Sequence[Any] | None = None,
        timeout_sec: int | None = None,
    ) -> DatasetRecord:
        record = self._begin(
            job_id=job_id, node_id=node_id, seq=seq, storage_kind="parquet"
        )
        assert record.storage_uri is not None
        storage = self._storage

        def on_chunk(size: int) -> None:
            record.size_bytes = size
            self._store.save(record)
            if self._store.used_bytes() >= _limit_bytes():
                raise DatasetQuotaExceeded()

        close_fn: Callable[[], None] | None = None
        try:
            timeout_ms = (
                None if timeout_sec is None else max(1, int(timeout_sec)) * 1000
            )
            raw_columns, chunks, close_fn = stream_query_rows(
                query, prepare=prepare, params=params, timeout_ms=timeout_ms
            )
            columns = [_declared_format_column(col) for col in raw_columns]
            row_count, size = storage.write_chunks(
                record.storage_uri,
                columns,
                chunks,
                on_chunk_size=on_chunk,
            )
        except Exception:
            self._drop_failed(record)
            raise
        finally:
            if close_fn is not None:
                close_fn()
        return self._ready(record, columns=columns, row_count=row_count, size=size)

    def create_from_chunks(
        self,
        *,
        job_id: str,
        node_id: str,
        seq: int,
        columns: Sequence[DatasetColumnSpec],
        chunks: Iterable[Sequence[Sequence[Any]]],
    ) -> DatasetRecord:
        _reject_temporal_target(columns)
        record = self._begin(
            job_id=job_id, node_id=node_id, seq=seq, storage_kind="parquet"
        )
        assert record.storage_uri is not None
        stored_columns = column_metadata_from_specs(columns)

        def on_chunk(size: int) -> None:
            record.size_bytes = size
            self._store.save(record)
            if self._store.used_bytes() >= _limit_bytes():
                raise DatasetQuotaExceeded()

        try:
            row_count, size = self._storage.write_chunks(
                record.storage_uri,
                stored_columns,
                _reject_temporal_values(columns, chunks),
                on_chunk_size=on_chunk,
            )
        except Exception:
            self._drop_failed(record)
            raise
        return self._ready(record, columns=stored_columns, row_count=row_count, size=size)

    def is_lost(self, dataset_id: str) -> bool:
        record = self._require(dataset_id)
        if record.row_count <= 0:
            return False
        relation = postgres_relation(record)
        if relation is not None:
            return not any_row_exists(relation)
        if not record.storage_uri:
            return True
        return not self._storage.any_row_exists(record.storage_uri)

    def resolve_available(
        self,
        dataset_id: str,
        *,
        run_id: str,
        check_lost: bool = True,
        dropped_is_expired: bool = False,
        ownership_first: bool = True,
    ) -> tuple[DatasetRecord | None, str | None]:
        """Return a ready dataset for ``run_id``, or ``(None, reason)``.

        The default order is ownership, then expiry, then status, then a lost
        payload. ``ownership_first`` false checks status, then expiry, then
        ownership, which is how a sub-channel input reports the same row.
        ``dropped_is_expired`` reports a dropped row as expired. Batch Read
        does that. Other readers report it as not found.
        """
        record = self._store.get(dataset_id)
        if not ownership_first:
            if record is None or record.status != "ready":
                return None, "not_found"
            if record.expires_at is not None and record.expires_at <= utc_now():
                return None, "expired"
            if not dataset_belongs_to_run(record, run_id):
                return None, "foreign_run"
            if check_lost and self.is_lost(dataset_id):
                return None, "lost"
            return record, None
        if record is None:
            return None, "not_found"
        if not dataset_belongs_to_run(record, run_id):
            return None, "foreign_run"
        if dropped_is_expired and record.status == "dropped":
            return None, "expired"
        if record.expires_at is not None and record.expires_at <= utc_now():
            return None, "expired"
        if record.status != "ready":
            return None, "not_found"
        if check_lost and self.is_lost(dataset_id):
            return None, "lost"
        return record, None

    def read_page(
        self, record: DatasetRecord, *, after_ord: int, limit: int
    ) -> list[dict[str, Any]]:
        """Read a keyset page from a legacy table or an external file."""
        relation = postgres_relation(record)
        if relation is not None:
            return read_keyset_page(relation, after_ord=after_ord, limit=limit)
        if not record.storage_uri:
            return []
        return self._storage.read_page(
            record.storage_uri,
            record.columns,
            after_ord=after_ord,
            limit=limit,
        )

    def iter_chunks(
        self,
        record: DatasetRecord,
        *,
        chunk_size: int,
        timeout_ms: int | None = None,
    ) -> Iterator[list[tuple[int, dict[str, Any]]]]:
        """Stream chunks in ``_ord`` order from a legacy table or an external file."""
        relation = postgres_relation(record)
        if relation is not None:
            yield from iter_dataset_chunks(
                relation, chunk_size=chunk_size, timeout_ms=timeout_ms
            )
            return
        if not record.storage_uri:
            return
        yield from self._storage.iter_chunks(
            record.storage_uri,
            record.columns,
            chunk_size=chunk_size,
        )

    def get_or_create_empty_buffer(
        self,
        *,
        job_id: str,
        buffer_name: str,
        node_id: str,
        seq: int,
    ) -> DatasetRecord:
        existing_id = _get_buffer_id(job_id, buffer_name)
        if existing_id is not None:
            record = self._store.get(existing_id)
            if record is not None and record.status == "ready":
                return record
        record = self._begin(
            job_id=job_id, node_id=node_id, seq=seq, storage_kind="arrow_ipc"
        )
        ready = self._ready(record, columns=[], row_count=0, size=0)
        _set_buffer_id(job_id, buffer_name, ready.id)
        return ready

    def append_buffer_dataset(
        self,
        *,
        job_id: str,
        buffer_name: str,
        node_id: str,
        seq: int,
        source_id: str,
    ) -> DatasetRecord:
        source = self._require(source_id)
        if source.row_count <= 0:
            return self.get_or_create_empty_buffer(
                job_id=job_id,
                buffer_name=buffer_name,
                node_id=node_id,
                seq=seq,
            )
        target = self.get_or_create_empty_buffer(
            job_id=job_id,
            buffer_name=buffer_name,
            node_id=node_id,
            seq=seq,
        )
        self._ensure_capacity(creating=False)
        prior_size = target.size_bytes

        def on_size(size: int) -> None:
            target.size_bytes = size
            self._store.save(target)
            if self._store.used_bytes() >= _limit_bytes():
                raise DatasetQuotaExceeded()

        target_relation = postgres_relation(target)
        source_relation = postgres_relation(source)
        if target_relation is not None and source_relation is not None:
            try:
                row_count, size = append_from_dataset(
                    target_relation,
                    source_relation,
                    on_size=on_size,
                )
            except Exception:
                target.size_bytes = prior_size
                self._store.save(target)
                raise
            columns = target.columns if target.columns else list(source.columns)
            return self._ready(target, columns=columns, row_count=row_count, size=size)

        if target.columns and [
            (col["name"], col.get("normalized_type")) for col in target.columns
        ] != [
            (col["name"], col.get("normalized_type")) for col in source.columns
        ]:
            raise ValueError("Buffer column schema does not match appended dataset")
        columns = target.columns if target.columns else list(source.columns)
        col_names = [col["name"] for col in columns]
        assert target.storage_uri is not None

        def _source_chunks() -> Iterator[list[tuple[Any, ...]]]:
            for page in self.iter_chunks(source, chunk_size=5000):
                yield [
                    tuple(row_dict.get(name) for name in col_names)
                    for _ord, row_dict in page
                ]

        try:
            row_count, size = self._storage.append_chunks(
                target.storage_uri,
                columns,
                _source_chunks(),
                start_ord=target.row_count + 1,
                on_chunk_size=on_size,
            )
        except Exception:
            target.size_bytes = prior_size
            self._store.save(target)
            raise
        return self._ready(target, columns=columns, row_count=row_count, size=size)

    def append_buffer_chunks(
        self,
        *,
        job_id: str,
        buffer_name: str,
        node_id: str,
        seq: int,
        columns: Sequence[DatasetColumnSpec],
        chunks: Iterable[Sequence[Sequence[Any]]],
    ) -> DatasetRecord:
        _reject_temporal_target(columns)
        target = self.get_or_create_empty_buffer(
            job_id=job_id,
            buffer_name=buffer_name,
            node_id=node_id,
            seq=seq,
        )
        self._ensure_capacity(creating=False)
        prior_size = target.size_bytes

        def on_chunk(size: int) -> None:
            target.size_bytes = size
            self._store.save(target)
            if self._store.used_bytes() >= _limit_bytes():
                raise DatasetQuotaExceeded()

        target_relation = postgres_relation(target)
        if target_relation is not None:
            try:
                row_count, size = append_chunks(
                    target_relation,
                    [_pg_column(column) for column in columns],
                    _reject_temporal_values(columns, chunks),
                    on_chunk_size=on_chunk,
                )
                stored_columns = (
                    target.columns
                    if target.columns
                    else _with_normalized_types(column_types(target_relation), columns)
                )
            except Exception:
                target.size_bytes = prior_size
                self._store.save(target)
                raise
            return self._ready(target, columns=stored_columns, row_count=row_count, size=size)

        incoming_meta = column_metadata_from_specs(columns)
        if target.columns and [
            (col["name"], col.get("normalized_type")) for col in target.columns
        ] != [
            (col["name"], col.get("normalized_type")) for col in incoming_meta
        ]:
            raise ValueError("Buffer column schema does not match appended rows")
        stored_columns = target.columns if target.columns else incoming_meta
        assert target.storage_uri is not None
        try:
            row_count, size = self._storage.append_chunks(
                target.storage_uri,
                stored_columns,
                _reject_temporal_values(columns, chunks),
                start_ord=target.row_count + 1,
                on_chunk_size=on_chunk,
            )
        except Exception:
            target.size_bytes = prior_size
            self._store.save(target)
            raise
        return self._ready(target, columns=stored_columns, row_count=row_count, size=size)

    def _begin(
        self,
        *,
        job_id: str,
        node_id: str,
        seq: int,
        storage_kind: str = "parquet",
    ) -> DatasetRecord:
        self._ensure_capacity(creating=True)
        dataset_id = "d" + uuid.uuid4().hex
        run = get_run_store().get_run(job_id)
        root_job_id = run.root_job_id if run is not None else job_id
        now = utc_now()
        if storage_kind == "arrow_ipc":
            storage_uri = self._storage.buffer_uri(
                created_at=now,
                root_job_id=root_job_id,
                dataset_id=dataset_id,
            )
        else:
            storage_uri = self._storage.parquet_uri(
                created_at=now,
                root_job_id=root_job_id,
                dataset_id=dataset_id,
            )
        record = DatasetRecord(
            id=dataset_id,
            job_id=job_id,
            root_job_id=root_job_id,
            node_id=node_id,
            seq=seq,
            relation=None,
            storage_kind=storage_kind,
            storage_uri=storage_uri,
            columns=[],
            row_count=0,
            size_bytes=0,
            status="loading",
            created_at=now,
            expires_at=None,
        )
        self._store.save(record)
        return record

    def _delete_payload(self, record: DatasetRecord) -> None:
        relation = postgres_relation(record)
        if relation is not None:
            drop_relation(relation)
            return
        if record.storage_uri:
            self._storage.delete(record.storage_uri)

    def _drop_failed(self, record: DatasetRecord) -> None:
        self._delete_payload(record)
        record.status = "dropped"
        self._store.save(record)

    def _mark_dropped(self, record: DatasetRecord) -> None:
        """Mark the row dropped, then delete the payload.

        The registry row moves first so a failed delete can be retried from
        the dropped row instead of leaving a ready claim on a missing file.
        """
        record.status = "dropped"
        self._store.save(record)
        try:
            self._delete_payload(record)
        except Exception:
            logger.exception("dataset drop failed id=%s", record.id)

    def _ready(
        self,
        record: DatasetRecord,
        *,
        columns: list[dict[str, Any]],
        row_count: int,
        size: int,
    ) -> DatasetRecord:
        record.columns = columns
        record.row_count = row_count
        record.size_bytes = size
        record.status = "ready"
        self._store.save(record)
        return record

    def _ensure_capacity(self, *, creating: bool = True) -> None:
        if self._store.used_bytes() >= _limit_bytes():
            raise DatasetQuotaExceeded()
        if creating and self._store.active_count() >= channel_dataset_max_active_count():
            raise DatasetQuotaExceeded()

    def _require(self, dataset_id: str) -> DatasetRecord:
        record = self._store.get(dataset_id)
        if record is None:
            raise KeyError(dataset_id)
        return record

    def seal_expiry(self, job_id: str) -> None:
        """Write ``expires_at`` once, anchored on the root job's ``finished_at``.

        A succeeded run whose target is not ``draft`` uses success retention hours.
        Zero hours is due at ``finished_at``. Every other terminal run, including
        every draft, uses retention days. An existing timestamp is left alone.
        A non-terminal job, or a child sub-run whose root is separate, is left null.
        """
        run = get_run_store().get_run(job_id)
        if run is not None and run.root_job_id != job_id:
            return
        job = get_job_store().get(job_id)
        if job is None or job.status not in TERMINAL or job.finished_at is None:
            return
        target = run.target if run is not None else None
        expires_at = _expiry_for_job(job.status, target, job.finished_at)
        self._store.seal_null_expiry(job_id, expires_at)
        self._compact_arrow_ipc(job_id)
        _evict_buffer_ids(self._touched_job_ids([job_id]))

    def _compact_arrow_ipc(self, root_job_id: str) -> None:
        """Compact finished Arrow IPC buffers under ``root_job_id`` into Parquet.

        The registry row is updated before the old buffer file is deleted.
        """
        for record in self._store.list_for_jobs([root_job_id]):
            if record.status != "ready" or record.storage_kind != "arrow_ipc":
                continue
            if record.row_count <= 0 or not record.storage_uri:
                continue
            old_uri = record.storage_uri
            try:
                new_uri, new_size = self._storage.compact(old_uri)
            except Exception:
                logger.exception("arrow_ipc compaction failed id=%s", record.id)
                continue
            record.storage_kind = "parquet"
            record.storage_uri = new_uri
            record.size_bytes = new_size
            try:
                self._store.save(record)
            except Exception:
                logger.exception(
                    "arrow_ipc compaction registry save failed id=%s", record.id
                )
                continue
            try:
                self._storage.delete(old_uri)
            except Exception:
                logger.warning(
                    "arrow ipc delete after compact failed id=%s",
                    record.id,
                    exc_info=True,
                )

    def seal_unsealed_terminal(self) -> None:
        """Seal any still-null active row whose job is terminal or deleted."""
        for job_id in self._store.unsealed_job_ids():
            self.seal_expiry(job_id)
        jobs = get_job_store()
        runs = get_run_store()
        for record in self._store.list_unsealed_active():
            if record.root_job_id and jobs.get(record.root_job_id) is not None:
                continue
            child_job = jobs.get(record.job_id)
            if child_job is not None:
                if child_job.status in TERMINAL and child_job.finished_at is not None:
                    child_run = runs.get_run(record.job_id)
                    target = child_run.target if child_run is not None else None
                    record.expires_at = _expiry_for_job(
                        child_job.status, target, child_job.finished_at
                    )
                    self._store.save(record)
                continue
            record.expires_at = record.created_at + timedelta(
                days=channel_dataset_retention_days()
            )
            self._store.save(record)

    def drop_expired(self, now: datetime) -> None:
        """Drop payloads whose ``expires_at`` is due.

        A ``loading`` row stays while its job exists and is not terminal.
        """
        jobs = get_job_store()
        for record in self._store.list_expired(now):
            if record.status == "loading":
                job = jobs.get(record.job_id)
                if job is not None and job.status not in TERMINAL:
                    continue
            self._mark_dropped(record)

    def drop_orphans(self, *, now: datetime | None = None) -> None:
        """Drop ``ds_*`` tables and files with no loading or ready registry row."""
        protected_relations = self._store.active_relations()
        for relation in list_dataset_relations():
            if relation in protected_relations:
                continue
            try:
                drop_relation(relation)
            except Exception:
                logger.exception("orphan dataset drop failed relation=%s", relation)
        moment = utc_now() if now is None else now
        grace_before = moment - timedelta(hours=1)
        protected_uris = self._store.active_uris()
        for uri in self._storage.list_orphan_uris(protected_uris, grace_before=grace_before):
            try:
                self._storage.delete(uri)
            except Exception:
                logger.exception("orphan dataset file delete failed uri=%s", uri)

    def drop_for_due_runs(self, cutoff: datetime) -> None:
        """Drop payloads for runs the retention purge is about to delete."""
        due = set(get_run_store().job_ids_due(cutoff))
        if not due:
            return
        for record in self._store.list_for_jobs(tuple(due)):
            if record.status not in _CAPACITY_STATUSES:
                continue
            self._mark_dropped(record)

    def drop_for_jobs(self, job_ids: Sequence[str]) -> None:
        """Drop payloads for runs the keeper is about to delete.

        A child sub-run does not drop datasets while its root run still owns the
        call tree. When a root run is discarded, datasets of already-deleted child
        runs under that root go with it, while datasets of kept child runs remain
        to be sealed at root completion.
        """
        runs = get_run_store()
        roots: list[str] = []
        for job_id in job_ids:
            run = runs.get_run(job_id)
            if run is not None and run.root_job_id != job_id:
                continue
            roots.append(job_id)
        if not roots:
            return
        root_set = set(roots)
        for record in self._store.list_for_jobs(roots):
            if record.status not in _CAPACITY_STATUSES:
                continue
            if record.job_id in root_set or runs.get_run(record.job_id) is None:
                self._mark_dropped(record)
        _evict_buffer_ids(self._touched_job_ids(roots))

    def purge_for_run_retention(
        self,
        *,
        now: datetime,
        cutoff: datetime,
        delete_runs: Callable[[datetime], int],
    ) -> int:
        """Seal, drop due payloads, delete run rows, then drop leftovers.

        ``delete_runs`` removes terminal run records older than ``cutoff`` and
        returns how many it deleted. Dataset rows marked dropped are removed
        after that, using the same cutoff.
        """
        self.seal_unsealed_terminal()
        self.drop_expired(now)
        self.drop_for_due_runs(cutoff)
        deleted = delete_runs(cutoff)
        self.drop_orphans(now=now)
        self._store.delete_dropped_before(cutoff)
        return int(deleted)

    def _touched_job_ids(self, job_ids: Sequence[str]) -> set[str]:
        found = set(job_ids)
        for record in self._store.list_for_jobs(tuple(job_ids)):
            found.add(record.job_id)
            if record.root_job_id:
                found.add(record.root_job_id)
        return found


def _declared_format_column(column: dict[str, str]) -> dict[str, Any]:
    staging = StagingColumnType.from_postgres_format_type(column["type"])
    return {
        **column,
        "normalized_type": staging.normalized_type,
        "temporal_kind": staging.temporal_kind,
        "precision": staging.precision if staging.temporal_kind else None,
        "nullable": None,
    }


def _reject_temporal_values(
    columns: Sequence[DatasetColumnSpec],
    chunks: Iterable[Sequence[Sequence[Any]]],
) -> Iterator[Sequence[Sequence[Any]]]:
    checked = [
        (index, spec)
        for index, spec in enumerate(columns)
        if spec.temporal_kind is not None
        and not isinstance(spec.precision, bool)
        and isinstance(spec.precision, int)
    ]
    if not checked:
        yield from chunks
        return
    for chunk in chunks:
        for row in chunk:
            if isinstance(row, (str, bytes)) or not isinstance(row, Sequence):
                continue
            row_len = len(row)
            for index, spec in checked:
                if index >= row_len:
                    continue
                conflict = spec.staging_type.value_conflict(row[index])
                if conflict is None:
                    continue
                raise TemporalTargetIncompatible(
                    declaration=conflict["declaration"],
                    value=conflict["value"],
                    target_limit=conflict["target_limit"],
                )
        yield chunk


def _reject_temporal_target(columns: Sequence[DatasetColumnSpec]) -> None:
    for column in columns:
        conflict = column.staging_type.target_conflict()
        if conflict is not None:
            raise TemporalTargetIncompatible(
                declaration=conflict["declaration"],
                value=conflict["value"],
                target_limit=conflict["target_limit"],
            )


def _pg_column(column: DatasetColumnSpec) -> tuple[str, str]:
    return column.name, column.staging_type.postgres_type()


def postgres_relation(record: DatasetRecord) -> str | None:
    """Physical PostgreSQL relation when the payload still lives in the database."""
    if record.storage_kind == "pg_unlogged" and record.relation:
        return record.relation
    return None


def dataset_belongs_to_run(record: DatasetRecord, run_id: str) -> bool:
    """True when ``record`` belongs to ``run_id`` or shares its call-tree root."""
    if record.job_id == run_id:
        return True
    run = get_run_store().get_run(run_id)
    if run is None:
        return False
    return record.root_job_id == run.root_job_id


def _expiry_for_job(status: str, target: str | None, finished_at: datetime) -> datetime:
    if status == "succeeded" and target != "draft":
        return finished_at + timedelta(hours=channel_dataset_success_retention_hours())
    return finished_at + timedelta(days=channel_dataset_retention_days())


_memory_datasets: MemoryDatasetStore | None = None
_dataset_lock = threading.Lock()
_buffer_ids: dict[tuple[str, str], str] = {}
_buffer_lock = threading.Lock()


def _get_buffer_id(job_id: str, name: str) -> str | None:
    with _buffer_lock:
        return _buffer_ids.get((job_id, name))


def _set_buffer_id(job_id: str, name: str, dataset_id: str) -> None:
    with _buffer_lock:
        _buffer_ids[(job_id, name)] = dataset_id


def _evict_buffer_ids(job_ids: Iterable[str]) -> None:
    wanted = set(job_ids)
    if not wanted:
        return
    with _buffer_lock:
        stale = [key for key in _buffer_ids if key[0] in wanted]
        for key in stale:
            del _buffer_ids[key]


def get_dataset_store() -> MemoryDatasetStore | SqlDatasetStore:
    settings = get_settings()
    if settings.store_backend == "memory":
        global _memory_datasets
        with _dataset_lock:
            if _memory_datasets is None:
                _memory_datasets = MemoryDatasetStore()
            return _memory_datasets
    return SqlDatasetStore()


def reset_dataset_store() -> None:
    global _memory_datasets
    with _dataset_lock:
        _memory_datasets = None
    with _buffer_lock:
        _buffer_ids.clear()


def _with_normalized_types(
    columns: list[dict[str, str]], specs: Sequence[DatasetColumnSpec]
) -> list[dict[str, Any]]:
    by_name = {spec.name: spec for spec in specs}
    stored: list[dict[str, Any]] = []
    for column in columns:
        spec = by_name[column["name"]]
        stored.append(
            {
                **column,
                "normalized_type": spec.normalized_type,
                "temporal_kind": spec.temporal_kind,
                "precision": spec.precision if spec.temporal_kind else None,
                "nullable": spec.nullable,
            }
        )
    return stored
