"""Daily entity row-volume snapshots (Memory and SQL) and 400-day retention."""

from __future__ import annotations

import threading
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Protocol

from sqlalchemy import BigInteger, Boolean, Date, Index, String, delete, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.config import get_settings
from backend.core.db import Base, session_scope
from backend.core.time import utc_now
from backend.entity.entity_db import get_entity_reader_engine
from backend.entity.lifecycle import entity_list_status
from backend.entity.store import get_entity_store

VOLUME_SNAPSHOT_RETENTION_DAYS = 400
VOLUME_SNAPSHOT_SCHEDULE_KEY = "system:entity-volume-snapshot"
VOLUME_SNAPSHOT_TASK_NAME = "backend.worker.tasks.snapshot_entity_volumes"


class EntityVolumeDailyRow(Base):
    __tablename__ = "entity_volume_daily"
    __table_args__ = (
        Index("ix_entity_volume_daily_entity_day", "entity_id", "day"),
    )

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    entity_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    row_estimate: Mapped[int] = mapped_column(BigInteger, nullable=False)
    exact: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


@dataclass(frozen=True, slots=True)
class VolumeSnapshotRecord:
    day: date
    entity_id: str
    row_estimate: int
    exact: bool = False


class VolumeStore(Protocol):
    def upsert_many(self, records: Sequence[VolumeSnapshotRecord]) -> None: ...
    def list_for_entities(
        self, entity_ids: Sequence[str], *, since_day: date
    ) -> list[VolumeSnapshotRecord]: ...
    def purge_older_than(self, cutoff_day: date) -> int: ...


class MemoryVolumeStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._rows: dict[tuple[date, str], VolumeSnapshotRecord] = {}

    def upsert_many(self, records: Sequence[VolumeSnapshotRecord]) -> None:
        with self._lock:
            for rec in records:
                self._rows[(rec.day, rec.entity_id)] = rec

    def list_for_entities(
        self, entity_ids: Sequence[str], *, since_day: date
    ) -> list[VolumeSnapshotRecord]:
        wanted = set(entity_ids)
        if not wanted:
            return []
        with self._lock:
            rows = [
                rec
                for (day, eid), rec in self._rows.items()
                if eid in wanted and day >= since_day
            ]
        rows.sort(key=lambda r: (r.entity_id, r.day))
        return rows

    def purge_older_than(self, cutoff_day: date) -> int:
        with self._lock:
            stale = [k for k in self._rows if k[0] < cutoff_day]
            for k in stale:
                del self._rows[k]
            return len(stale)


class SqlVolumeStore:
    def upsert_many(self, records: Sequence[VolumeSnapshotRecord]) -> None:
        if not records:
            return
        with session_scope() as session:
            for rec in records:
                stmt = (
                    pg_insert(EntityVolumeDailyRow)
                    .values(
                        day=rec.day,
                        entity_id=rec.entity_id,
                        row_estimate=rec.row_estimate,
                        exact=rec.exact,
                    )
                    .on_conflict_do_update(
                        index_elements=["day", "entity_id"],
                        set_={
                            "row_estimate": rec.row_estimate,
                            "exact": rec.exact,
                        },
                    )
                )
                session.execute(stmt)

    def list_for_entities(
        self, entity_ids: Sequence[str], *, since_day: date
    ) -> list[VolumeSnapshotRecord]:
        wanted = list(dict.fromkeys(entity_ids))
        if not wanted:
            return []
        with session_scope() as session:
            rows = session.scalars(
                select(EntityVolumeDailyRow)
                .where(
                    EntityVolumeDailyRow.entity_id.in_(wanted),
                    EntityVolumeDailyRow.day >= since_day,
                )
                .order_by(EntityVolumeDailyRow.entity_id, EntityVolumeDailyRow.day)
            ).all()
            return [
                VolumeSnapshotRecord(
                    day=r.day,
                    entity_id=r.entity_id,
                    row_estimate=int(r.row_estimate),
                    exact=bool(r.exact),
                )
                for r in rows
            ]

    def purge_older_than(self, cutoff_day: date) -> int:
        with session_scope() as session:
            res = session.execute(
                delete(EntityVolumeDailyRow).where(
                    EntityVolumeDailyRow.day < cutoff_day
                )
            )
            return int(res.rowcount or 0)


_store_lock = threading.Lock()
_store: VolumeStore | None = None


def get_volume_store() -> VolumeStore:
    global _store
    with _store_lock:
        if _store is None:
            if get_settings().store_backend == "memory":
                _store = MemoryVolumeStore()
            else:
                _store = SqlVolumeStore()
    return _store


def reset_volume_store() -> None:
    global _store
    with _store_lock:
        _store = None


def _read_sql_table_estimates() -> dict[str, int]:
    if get_settings().store_backend == "memory":
        return {}
    out: dict[str, int] = {}
    with get_entity_reader_engine().connect() as conn:
        rows = conn.execute(
            text(
                "SELECT c.relname, c.reltuples::bigint AS est "
                "FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'entity_data' AND c.relkind = 'r'"
            )
        ).fetchall()
        for relname, est in rows:
            out[str(relname)] = max(0, int(est or 0))
    return out


def run_entity_volume_snapshot(
    now: datetime | None = None,
    *,
    counts_by_entity: dict[str, int] | None = None,
) -> dict[str, int]:
    """Capture daily volume snapshot for serving entities and purge >400d rows."""
    ts = now or utc_now()
    today = ts.date()
    entity_store = get_entity_store()
    entities = [
        e for e in entity_store.list_all_entities() if e.deprecated_at is None
    ]
    table_estimates = (
        {} if counts_by_entity is not None else _read_sql_table_estimates()
    )

    records: list[VolumeSnapshotRecord] = []
    for ent in entities:
        versions = entity_store.list_all_versions(ent.id)
        if entity_list_status(ent, versions) != "serving":
            continue
        if counts_by_entity is not None and ent.id in counts_by_entity:
            est = max(0, int(counts_by_entity[ent.id]))
            exact = True
        else:
            est = table_estimates.get(ent.table_name, 0)
            exact = False
        records.append(
            VolumeSnapshotRecord(
                day=today,
                entity_id=ent.id,
                row_estimate=est,
                exact=exact,
            )
        )

    store = get_volume_store()
    store.upsert_many(records)
    cutoff = today - timedelta(days=VOLUME_SNAPSHOT_RETENTION_DAYS)
    deleted = store.purge_older_than(cutoff)
    return {"snapshotted": len(records), "deleted": deleted}
