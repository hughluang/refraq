"""Daily entity row-volume snapshots (Memory and SQL) and 400-day retention."""

from __future__ import annotations

import threading
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Protocol

from sqlalchemy import BigInteger, Boolean, Date, Index, String, delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.config import get_settings
from backend.core.db import Base, session_scope
from backend.core.time import utc_now
from backend.entity.ddl import ENTITY_DATA_SCHEMA
from backend.entity.lifecycle import entity_list_status
from backend.entity.state import derive_entity_state
from backend.entity.store import get_entity_store
from backend.entity.table_port import get_entity_table_port

VOLUME_SNAPSHOT_RETENTION_DAYS = 400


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
    def insert_if_absent(self, record: VolumeSnapshotRecord) -> bool: ...
    def has_day(self, day: date) -> bool: ...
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

    def insert_if_absent(self, record: VolumeSnapshotRecord) -> bool:
        with self._lock:
            key = (record.day, record.entity_id)
            if key in self._rows:
                return False
            self._rows[key] = record
            return True

    def has_day(self, day: date) -> bool:
        with self._lock:
            return any(stored == day for stored, _entity_id in self._rows)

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

    def insert_if_absent(self, record: VolumeSnapshotRecord) -> bool:
        with session_scope() as session:
            stmt = (
                pg_insert(EntityVolumeDailyRow)
                .values(
                    day=record.day,
                    entity_id=record.entity_id,
                    row_estimate=record.row_estimate,
                    exact=record.exact,
                )
                .on_conflict_do_nothing(index_elements=["day", "entity_id"])
            )
            res = session.execute(stmt)
            return bool(res.rowcount)

    def has_day(self, day: date) -> bool:
        with session_scope() as session:
            found = session.scalar(
                select(EntityVolumeDailyRow.entity_id)
                .where(EntityVolumeDailyRow.day == day)
                .limit(1)
            )
            return found is not None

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


def seed_initial_volume_snapshot(entity_id: str, *, now: datetime | None = None) -> bool:
    """Day-0 exact zero. A later snapshot for the same day is left untouched."""
    ts = now or utc_now()
    return get_volume_store().insert_if_absent(
        VolumeSnapshotRecord(
            day=ts.date(),
            entity_id=entity_id,
            row_estimate=0,
            exact=True,
        )
    )


def volume_snapshot_needs_bootstrap(now: datetime) -> bool:
    """True when serving entities exist and today has no snapshot row.

    The day probe is one indexed lookup. Entity rows are read only when today
    is still empty, so Beat's sync does not scan the catalog after the first
    snapshot of the day.
    """
    if get_volume_store().has_day(now.date()):
        return False
    entity_store = get_entity_store()
    for entity in entity_store.list_all_entities():
        if entity.deprecated_at is not None:
            continue
        versions = entity_store.list_all_versions(entity.id)
        if entity_list_status(entity, versions) == "serving":
            return True
    return False


def run_entity_volume_snapshot(now: datetime | None = None) -> dict[str, int]:
    """Capture daily volume for serving heads and purge rows older than 400 days."""
    ts = now or utc_now()
    today = ts.date()
    entity_store = get_entity_store()
    heads: list[tuple[str, str]] = []
    for entity in entity_store.list_all_entities():
        if entity.deprecated_at is not None:
            continue
        versions = entity_store.list_all_versions(entity.id)
        derived = derive_entity_state(entity, versions)
        if derived.list_status != "serving" or derived.head_physical_table is None:
            continue
        heads.append((entity.id, derived.head_physical_table))
    estimates = get_entity_table_port().estimate_table_rows(
        ENTITY_DATA_SCHEMA, [physical for _entity_id, physical in heads]
    )
    records = [
        VolumeSnapshotRecord(
            day=today,
            entity_id=entity_id,
            row_estimate=estimates[physical],
            exact=False,
        )
        for entity_id, physical in heads
        if physical in estimates
    ]
    store = get_volume_store()
    store.upsert_many(records)
    cutoff = today - timedelta(days=VOLUME_SNAPSHOT_RETENTION_DAYS)
    deleted = store.purge_older_than(cutoff)
    return {"snapshotted": len(records), "deleted": deleted}
