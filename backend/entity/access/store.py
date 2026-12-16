"""Access-policy store. Persistence only."""

from __future__ import annotations

import math
import threading
from datetime import datetime, timedelta
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from typing import Protocol

from sqlalchemy import case, delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.core.config import get_settings
from backend.core.db import session_scope
from backend.core.pagination import apply_offset_page, apply_sql_page
from backend.core.time import utc_now
from backend.entity.access.errors import EntityAccessKeyDup
from backend.entity.access.models import (
    AccessGrantRow,
    AccessProfileRow,
    AccessRestrictionRow,
    EntityAccessHourlyRow,
    EntityAccessLogRow,
    EntityAccessRollupStateRow,
    PolicyRevisionRow,
    PresentationLadderRow,
    ProfileViewBindingRow,
)
from backend.entity.access.records import (
    AccessLogRecord,
    ActorUsageCount,
    BindingRecord,
    GrantRecord,
    LadderRecord,
    LogAggregateFacts,
    LogHourlyBucket,
    LogVerbOutcomeCount,
    MembershipFacts,
    OUTCOME_OK,
    ProfileRecord,
    RestrictionRecord,
    SqlDigestCount,
    WRITE_VERBS,
    infer_surface,
)


_ROLLUP_STATE_KEY = "hourly"
_ROLLUP_GRACE = timedelta(minutes=5)
_ROLLUP_CHUNK = timedelta(hours=24)


def _truncate_hour(ts: datetime) -> datetime:
    return ts.replace(minute=0, second=0, microsecond=0)


def _ceil_hour(ts: datetime) -> datetime:
    floor = _truncate_hour(ts)
    return floor if ts == floor else floor + timedelta(hours=1)


def _stored_surface(surface: str, verb: str) -> str:
    return surface or infer_surface(verb)


def _p95_int(values: list[int]) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil(len(ordered) * 0.95) - 1))
    return ordered[idx]

__all__ = [
    "AccessStore",
    "MemoryAccessStore",
    "SqlAccessStore",
    "get_access_store",
    "reset_access_store",
]

_TX: ContextVar[Session | None] = ContextVar("entity_access_tx", default=None)


class AccessStore(Protocol):
    def transaction(self) -> Iterator[Session | None]: ...

    def revision(self, entity_id: str) -> int: ...

    def set_revision(self, entity_id: str, revision: int) -> None: ...

    def views_revision(self, entity_id: str) -> int: ...

    def set_views_revision(self, entity_id: str, revision: int) -> None: ...

    def ladders(self, entity_id: str) -> list[LadderRecord]: ...

    def save_ladder(self, record: LadderRecord) -> None: ...

    def profiles(self, entity_id: str) -> list[ProfileRecord]: ...

    def profile(self, profile_id: str) -> ProfileRecord | None: ...

    def profile_by_key(self, entity_id: str, key: str) -> ProfileRecord | None: ...

    def insert_profile(self, record: ProfileRecord) -> None: ...

    def update_profile(self, record: ProfileRecord) -> None: ...

    def delete_profile(self, profile_id: str) -> None: ...

    def grants(self, entity_id: str) -> list[GrantRecord]: ...

    def grants_by_entity(
        self, entity_ids: frozenset[str]
    ) -> dict[str, tuple[GrantRecord, ...]]: ...

    def grant(self, grant_id: str) -> GrantRecord | None: ...

    def grants_for_profile(self, profile_id: str) -> list[GrantRecord]: ...

    def insert_grant(self, record: GrantRecord) -> None: ...

    def update_grant(self, record: GrantRecord) -> None: ...

    def delete_grant(self, grant_id: str) -> None: ...

    def restrictions(self, entity_id: str) -> list[RestrictionRecord]: ...

    def membership_facts(
        self, entity_ids: frozenset[str]
    ) -> dict[str, MembershipFacts]: ...

    def restriction(self, restriction_id: str) -> RestrictionRecord | None: ...

    def insert_restriction(self, record: RestrictionRecord) -> None: ...

    def update_restriction(self, record: RestrictionRecord) -> None: ...

    def delete_restriction(self, restriction_id: str) -> None: ...

    def bindings(self, entity_id: str) -> list[BindingRecord]: ...

    def bindings_by_entity(
        self, entity_ids: frozenset[str]
    ) -> dict[str, tuple[BindingRecord, ...]]: ...

    def replace_bindings(self, entity_id: str, records: list[BindingRecord]) -> None: ...

    def append_log(self, record: AccessLogRecord) -> None: ...

    def logs_for_entity(self, entity_id: str) -> list[AccessLogRecord]: ...

    def logs_for_request(self, request_id: str) -> list[AccessLogRecord]: ...

    def delete_logs_before(self, instant: datetime) -> int: ...

    def roll_hourly(self, now: datetime | None = None) -> int: ...

    def pending_view_entity_ids(self, entity_ids: Sequence[str]) -> set[str]: ...

    def aggregate_log_facts(
        self, entity_ids: Sequence[str], since: datetime
    ) -> LogAggregateFacts: ...

    def count_calls_by_entity(
        self, entity_ids: Sequence[str], *, since: datetime
    ) -> dict[str, int]: ...

    def list_logs(
        self,
        *,
        entity_ids: Sequence[str] | None = None,
        entity_id: str | None = None,
        outcome: str | None = None,
        verb: str | None = None,
        request_id: str | None = None,
        user_id: str | None = None,
        pat_id: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[AccessLogRecord], int]: ...

    def get_log(self, log_id: str) -> AccessLogRecord | None: ...


class MemoryAccessStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._revision: dict[str, int] = {}
        self._views_revision: dict[str, int] = {}
        self._ladders: dict[tuple[str, str], LadderRecord] = {}
        self._profiles: dict[str, ProfileRecord] = {}
        self._grants: dict[str, GrantRecord] = {}
        self._restrictions: dict[str, RestrictionRecord] = {}
        self._bindings: dict[tuple[str, str], BindingRecord] = {}
        self._logs: list[AccessLogRecord] = []
        self._hourly: dict[tuple[str, datetime, str, str, str], int] = {}
        self._rolled_through: datetime | None = None

    @contextmanager
    def transaction(self) -> Iterator[Session | None]:
        with self._lock:
            yield None

    def revision(self, entity_id: str) -> int:
        with self._lock:
            return self._revision.get(entity_id, 0)

    def set_revision(self, entity_id: str, revision: int) -> None:
        with self._lock:
            self._revision[entity_id] = revision

    def views_revision(self, entity_id: str) -> int:
        with self._lock:
            return self._views_revision.get(entity_id, 0)

    def set_views_revision(self, entity_id: str, revision: int) -> None:
        with self._lock:
            self._views_revision[entity_id] = revision

    def ladders(self, entity_id: str) -> list[LadderRecord]:
        with self._lock:
            return [
                item for (owner, _attr), item in self._ladders.items() if owner == entity_id
            ]

    def save_ladder(self, record: LadderRecord) -> None:
        with self._lock:
            self._ladders[(record.entity_id, record.attribute_id)] = record

    def profiles(self, entity_id: str) -> list[ProfileRecord]:
        with self._lock:
            return [item for item in self._profiles.values() if item.entity_id == entity_id]

    def profile(self, profile_id: str) -> ProfileRecord | None:
        with self._lock:
            return self._profiles.get(profile_id)

    def profile_by_key(self, entity_id: str, key: str) -> ProfileRecord | None:
        with self._lock:
            for item in self._profiles.values():
                if item.entity_id == entity_id and item.key == key:
                    return item
            return None

    def insert_profile(self, record: ProfileRecord) -> None:
        with self._lock:
            if self.profile_by_key(record.entity_id, record.key) is not None:
                raise EntityAccessKeyDup()
            self._profiles[record.id] = record

    def update_profile(self, record: ProfileRecord) -> None:
        with self._lock:
            self._profiles[record.id] = record

    def delete_profile(self, profile_id: str) -> None:
        with self._lock:
            self._profiles.pop(profile_id, None)

    def grants(self, entity_id: str) -> list[GrantRecord]:
        with self._lock:
            return [item for item in self._grants.values() if item.entity_id == entity_id]

    def grants_by_entity(
        self, entity_ids: frozenset[str]
    ) -> dict[str, tuple[GrantRecord, ...]]:
        if not entity_ids:
            return {}
        with self._lock:
            grouped: dict[str, list[GrantRecord]] = {eid: [] for eid in entity_ids}
            for item in self._grants.values():
                if item.entity_id in grouped:
                    grouped[item.entity_id].append(item)
            return {eid: tuple(items) for eid, items in grouped.items()}

    def grant(self, grant_id: str) -> GrantRecord | None:
        with self._lock:
            return self._grants.get(grant_id)

    def grants_for_profile(self, profile_id: str) -> list[GrantRecord]:
        with self._lock:
            return [item for item in self._grants.values() if item.profile_id == profile_id]

    def insert_grant(self, record: GrantRecord) -> None:
        with self._lock:
            self._grants[record.id] = record

    def update_grant(self, record: GrantRecord) -> None:
        with self._lock:
            self._grants[record.id] = record

    def delete_grant(self, grant_id: str) -> None:
        with self._lock:
            self._grants.pop(grant_id, None)

    def restrictions(self, entity_id: str) -> list[RestrictionRecord]:
        with self._lock:
            return [
                item for item in self._restrictions.values() if item.entity_id == entity_id
            ]

    def membership_facts(
        self, entity_ids: frozenset[str]
    ) -> dict[str, MembershipFacts]:
        if not entity_ids:
            return {}
        with self._lock:
            return _bundle_facts(
                entity_ids,
                [item for item in self._ladders.values() if item.entity_id in entity_ids],
                [item for item in self._profiles.values() if item.entity_id in entity_ids],
                [item for item in self._grants.values() if item.entity_id in entity_ids],
                [
                    item
                    for item in self._restrictions.values()
                    if item.entity_id in entity_ids
                ],
            )

    def restriction(self, restriction_id: str) -> RestrictionRecord | None:
        with self._lock:
            return self._restrictions.get(restriction_id)

    def insert_restriction(self, record: RestrictionRecord) -> None:
        with self._lock:
            self._restrictions[record.id] = record

    def update_restriction(self, record: RestrictionRecord) -> None:
        with self._lock:
            self._restrictions[record.id] = record

    def delete_restriction(self, restriction_id: str) -> None:
        with self._lock:
            self._restrictions.pop(restriction_id, None)

    def bindings(self, entity_id: str) -> list[BindingRecord]:
        with self._lock:
            return [
                item
                for (owner, _key), item in self._bindings.items()
                if owner == entity_id
            ]

    def bindings_by_entity(
        self, entity_ids: frozenset[str]
    ) -> dict[str, tuple[BindingRecord, ...]]:
        if not entity_ids:
            return {}
        with self._lock:
            grouped: dict[str, list[BindingRecord]] = {eid: [] for eid in entity_ids}
            for (owner, _key), item in self._bindings.items():
                if owner in grouped:
                    grouped[owner].append(item)
            return {eid: tuple(items) for eid, items in grouped.items()}

    def replace_bindings(self, entity_id: str, records: list[BindingRecord]) -> None:
        with self._lock:
            for key in [item for item in self._bindings if item[0] == entity_id]:
                del self._bindings[key]
            for record in records:
                self._bindings[(record.entity_id, record.shape_key)] = record

    def append_log(self, record: AccessLogRecord) -> None:
        if not record.surface:
            record.surface = infer_surface(record.verb)
        with self._lock:
            self._logs.append(record)

    def logs_for_entity(self, entity_id: str) -> list[AccessLogRecord]:
        with self._lock:
            return [item for item in self._logs if item.entity_id == entity_id]

    def logs_for_request(self, request_id: str) -> list[AccessLogRecord]:
        with self._lock:
            return [item for item in self._logs if item.request_id == request_id]

    def delete_logs_before(self, instant: datetime) -> int:
        cutoff_hour = _truncate_hour(instant)
        with self._lock:
            kept = [item for item in self._logs if item.created_at >= instant]
            removed = len(self._logs) - len(kept)
            self._logs = kept
            stale_keys = [k for k in self._hourly if k[1] < cutoff_hour]
            for k in stale_keys:
                del self._hourly[k]
            return removed

    def roll_hourly(self, now: datetime | None = None) -> int:
        effective_now = now or utc_now()
        upper = _truncate_hour(effective_now - _ROLLUP_GRACE)
        with self._lock:
            if self._rolled_through is not None:
                start = self._rolled_through
            elif self._logs:
                start = _truncate_hour(min(item.created_at for item in self._logs))
            else:
                return 0
            if start >= upper:
                return 0
            buckets: dict[tuple[str, datetime, str, str, str], int] = {}
            for item in self._logs:
                if start <= item.created_at < upper:
                    key = (
                        item.entity_id,
                        _truncate_hour(item.created_at),
                        _stored_surface(item.surface, item.verb),
                        item.verb,
                        item.outcome_code,
                    )
                    buckets[key] = buckets.get(key, 0) + 1
            self._hourly.update(buckets)
            self._rolled_through = upper
            return len(buckets)

    def pending_view_entity_ids(self, entity_ids: Sequence[str]) -> set[str]:
        wanted = set(entity_ids)
        if not wanted:
            return set()
        with self._lock:
            pending: set[str] = set()
            for eid in wanted:
                if self._revision.get(eid, 0) > self._views_revision.get(eid, 0):
                    pending.add(eid)
            for (eid, _shape), binding in self._bindings.items():
                if eid in wanted and binding.status != "ready":
                    pending.add(eid)
            return pending

    def aggregate_log_facts(
        self, entity_ids: Sequence[str], since: datetime
    ) -> LogAggregateFacts:
        wanted = set(entity_ids)
        if not wanted:
            return LogAggregateFacts(
                counts=(),
                p95_overall_ms=None,
                p95_by_entity_ms={},
                last_write_ok_by_entity={},
                actors=(),
                sql_digests=(),
                hourly=(),
            )
        with self._lock:
            all_matching = [item for item in self._logs if item.entity_id in wanted]
            last_write: dict[str, datetime] = {}
            for item in all_matching:
                if (
                    item.verb in WRITE_VERBS
                    and item.outcome_code == OUTCOME_OK
                    and (
                        (item.row_count or 0) > 0
                        or (item.verb == "channel-write" and (item.unchanged_rows or 0) > 0)
                    )
                ):
                    prev = last_write.get(item.entity_id)
                    if prev is None or item.created_at > prev:
                        last_write[item.entity_id] = item.created_at

            window_logs = [item for item in all_matching if item.created_at >= since]

        counts_map: dict[tuple[str, str, str], list[Any]] = {}
        durations_all: list[int] = []
        durations_by_entity: dict[str, list[int]] = {}
        actors_map: dict[tuple[str, str | None], list[int]] = {}
        sql_map: dict[str, list[Any]] = {}
        hourly_map: dict[tuple[datetime, str], list[int]] = {}

        for item in window_logs:
            ck = (
                item.entity_id,
                item.verb,
                item.outcome_code,
                _stored_surface(item.surface, item.verb),
            )
            ce = counts_map.get(ck)
            rc = int(item.row_count or 0)
            if ce is None:
                counts_map[ck] = [1, rc, item.created_at]
            else:
                ce[0] += 1
                ce[1] += rc
                if item.created_at > ce[2]:
                    ce[2] = item.created_at

            if item.duration_ms is not None:
                durations_all.append(item.duration_ms)
                durations_by_entity.setdefault(item.entity_id, []).append(item.duration_ms)

            is_err = 0 if item.outcome_code == OUTCOME_OK else 1
            ak = (item.user_id, item.pat_id)
            ae = actors_map.get(ak)
            rows_r = rc if item.verb not in WRITE_VERBS else 0
            if ae is None:
                actors_map[ak] = [1, is_err, rows_r]
            else:
                ae[0] += 1
                ae[1] += is_err
                ae[2] += rows_r

            if item.verb == "sql" and item.sql_sha256:
                se = sql_map.get(item.sql_sha256)
                if se is None:
                    sql_map[item.sql_sha256] = [
                        item.statement_summary,
                        1,
                        is_err,
                        int(item.duration_ms or 0),
                        1 if item.duration_ms is not None else 0,
                    ]
                else:
                    if not se[0] and item.statement_summary:
                        se[0] = item.statement_summary
                    se[1] += 1
                    se[2] += is_err
                    if item.duration_ms is not None:
                        se[3] += item.duration_ms
                        se[4] += 1

            hour = item.created_at.replace(minute=0, second=0, microsecond=0)
            hk = (hour, _stored_surface(item.surface, item.verb))
            he = hourly_map.get(hk)
            if he is None:
                hourly_map[hk] = [1, is_err]
            else:
                he[0] += 1
                he[1] += is_err

        counts = tuple(
            LogVerbOutcomeCount(
                entity_id=k[0],
                verb=k[1],
                outcome_code=k[2],
                count=v[0],
                row_sum=v[1],
                last_at=v[2],
                surface=k[3],
            )
            for k, v in counts_map.items()
        )
        p95_by_entity = {
            eid: p for eid, ds in durations_by_entity.items() if (p := _p95_int(ds)) is not None
        }
        actors = tuple(
            ActorUsageCount(
                user_id=k[0],
                pat_id=k[1],
                calls=v[0],
                errors=v[1],
                rows_read=v[2],
            )
            for k, v in sorted(actors_map.items(), key=lambda kv: kv[1][0], reverse=True)
        )
        sql_digests = tuple(
            SqlDigestCount(
                sql_sha256=sha,
                statement_summary=v[0],
                calls=v[1],
                errors=v[2],
                avg_duration_ms=round(v[3] / v[4]) if v[4] > 0 else None,
            )
            for sha, v in sorted(sql_map.items(), key=lambda kv: kv[1][1], reverse=True)
        )
        hourly = tuple(
            LogHourlyBucket(hour=k[0], surface=k[1], calls=v[0], errors=v[1])
            for k, v in sorted(hourly_map.items(), key=lambda kv: (kv[0][0], kv[0][1]))
        )
        return LogAggregateFacts(
            counts=counts,
            p95_overall_ms=_p95_int(durations_all),
            p95_by_entity_ms=p95_by_entity,
            last_write_ok_by_entity=last_write,
            actors=actors,
            sql_digests=sql_digests,
            hourly=hourly,
        )

    def count_calls_by_entity(
        self, entity_ids: Sequence[str], *, since: datetime
    ) -> dict[str, int]:
        wanted = set(entity_ids)
        if not wanted:
            return {}
        since_hour = _ceil_hour(since)
        counts: dict[str, int] = {}
        with self._lock:
            rolled_through = self._rolled_through
            if rolled_through is not None and rolled_through > since_hour:
                for (eid, hour, _surf, _verb, _outcome), calls in self._hourly.items():
                    if eid in wanted and since_hour <= hour < rolled_through:
                        counts[eid] = counts.get(eid, 0) + calls
            tail_since = max(rolled_through, since) if rolled_through is not None else since
            for item in self._logs:
                if item.entity_id in wanted and item.created_at >= tail_since:
                    counts[item.entity_id] = counts.get(item.entity_id, 0) + 1
        return counts

    def list_logs(
        self,
        *,
        entity_ids: Sequence[str] | None = None,
        entity_id: str | None = None,
        outcome: str | None = None,
        verb: str | None = None,
        request_id: str | None = None,
        user_id: str | None = None,
        pat_id: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[AccessLogRecord], int]:
        allowed = set(entity_ids) if entity_ids is not None else None
        with self._lock:
            rows = list(self._logs)
        filtered: list[AccessLogRecord] = []
        for item in rows:
            if allowed is not None and item.entity_id not in allowed:
                continue
            if entity_id and item.entity_id != entity_id:
                continue
            if outcome == "ok" and item.outcome_code != OUTCOME_OK:
                continue
            if outcome == "error" and item.outcome_code == OUTCOME_OK:
                continue
            if outcome and outcome not in ("ok", "error") and item.outcome_code != outcome:
                continue
            if verb and item.verb != verb:
                continue
            if request_id and item.request_id != request_id:
                continue
            if user_id and item.user_id != user_id:
                continue
            if pat_id and item.pat_id != pat_id:
                continue
            if since is not None and item.created_at < since:
                continue
            if until is not None and item.created_at > until:
                continue
            filtered.append(item)
        filtered.sort(key=lambda r: (r.created_at, r.id), reverse=True)
        return apply_offset_page(filtered, limit=limit, offset=offset)

    def get_log(self, log_id: str) -> AccessLogRecord | None:
        with self._lock:
            for item in self._logs:
                if item.id == log_id:
                    return item
            return None


class SqlAccessStore:
    @contextmanager
    def transaction(self) -> Iterator[Session | None]:
        if _TX.get() is not None:
            yield _TX.get()
            return
        with session_scope() as session:
            token = _TX.set(session)
            try:
                yield session
            finally:
                _TX.reset(token)

    def _run(self, fn):
        current = _TX.get()
        if current is not None:
            return fn(current)
        with session_scope() as session:
            return fn(session)

    def revision(self, entity_id: str) -> int:
        def read(session: Session) -> int:
            row = session.get(PolicyRevisionRow, entity_id)
            return int(row.revision) if row is not None else 0

        return self._run(read)

    def set_revision(self, entity_id: str, revision: int) -> None:
        def write(session: Session) -> None:
            row = session.get(PolicyRevisionRow, entity_id)
            if row is None:
                session.add(
                    PolicyRevisionRow(
                        entity_id=entity_id, revision=revision, views_revision=0
                    )
                )
            else:
                row.revision = revision

        self._run(write)

    def views_revision(self, entity_id: str) -> int:
        def read(session: Session) -> int:
            row = session.get(PolicyRevisionRow, entity_id)
            return int(row.views_revision) if row is not None else 0

        return self._run(read)

    def set_views_revision(self, entity_id: str, revision: int) -> None:
        def write(session: Session) -> None:
            row = session.get(PolicyRevisionRow, entity_id)
            if row is None:
                session.add(
                    PolicyRevisionRow(
                        entity_id=entity_id, revision=0, views_revision=revision
                    )
                )
            else:
                row.views_revision = revision

        self._run(write)

    def ladders(self, entity_id: str) -> list[LadderRecord]:
        def read(session: Session) -> list[LadderRecord]:
            rows = session.scalars(
                select(PresentationLadderRow).where(
                    PresentationLadderRow.entity_id == entity_id
                )
            ).all()
            return [_ladder(row) for row in rows]

        return self._run(read)

    def save_ladder(self, record: LadderRecord) -> None:
        def write(session: Session) -> None:
            row = session.get(
                PresentationLadderRow, (record.entity_id, record.attribute_id)
            )
            if row is None:
                session.add(
                    PresentationLadderRow(
                        entity_id=record.entity_id,
                        attribute_id=record.attribute_id,
                        levels=list(record.levels),
                        updated_at=record.updated_at,
                    )
                )
            else:
                row.levels = list(record.levels)
                row.updated_at = record.updated_at

        self._run(write)

    def profiles(self, entity_id: str) -> list[ProfileRecord]:
        def read(session: Session) -> list[ProfileRecord]:
            rows = session.scalars(
                select(AccessProfileRow).where(AccessProfileRow.entity_id == entity_id)
            ).all()
            return [_profile(row) for row in rows]

        return self._run(read)

    def profile(self, profile_id: str) -> ProfileRecord | None:
        def read(session: Session) -> ProfileRecord | None:
            row = session.get(AccessProfileRow, profile_id)
            return _profile(row) if row is not None else None

        return self._run(read)

    def profile_by_key(self, entity_id: str, key: str) -> ProfileRecord | None:
        def read(session: Session) -> ProfileRecord | None:
            row = session.scalar(
                select(AccessProfileRow).where(
                    AccessProfileRow.entity_id == entity_id,
                    AccessProfileRow.key == key,
                )
            )
            return _profile(row) if row is not None else None

        return self._run(read)

    def insert_profile(self, record: ProfileRecord) -> None:
        def write(session: Session) -> None:
            session.add(_profile_row(record))

        try:
            self._run(write)
        except IntegrityError as exc:
            raise EntityAccessKeyDup() from exc

    def update_profile(self, record: ProfileRecord) -> None:
        def write(session: Session) -> None:
            row = session.get(AccessProfileRow, record.id)
            if row is None:
                return
            row.name = record.name
            row.description = record.description
            row.columns = list(record.columns)
            row.updated_at = record.updated_at

        self._run(write)

    def delete_profile(self, profile_id: str) -> None:
        def write(session: Session) -> None:
            session.execute(delete(AccessProfileRow).where(AccessProfileRow.id == profile_id))

        self._run(write)

    def grants(self, entity_id: str) -> list[GrantRecord]:
        def read(session: Session) -> list[GrantRecord]:
            rows = session.scalars(
                select(AccessGrantRow).where(AccessGrantRow.entity_id == entity_id)
            ).all()
            return [_grant(row) for row in rows]

        return self._run(read)

    def grants_by_entity(
        self, entity_ids: frozenset[str]
    ) -> dict[str, tuple[GrantRecord, ...]]:
        if not entity_ids:
            return {}

        def read(session: Session) -> dict[str, tuple[GrantRecord, ...]]:
            rows = session.scalars(
                select(AccessGrantRow).where(AccessGrantRow.entity_id.in_(entity_ids))
            ).all()
            grouped: dict[str, list[GrantRecord]] = {eid: [] for eid in entity_ids}
            for row in rows:
                grouped[row.entity_id].append(_grant(row))
            return {eid: tuple(items) for eid, items in grouped.items()}

        return self._run(read)

    def grant(self, grant_id: str) -> GrantRecord | None:
        def read(session: Session) -> GrantRecord | None:
            row = session.get(AccessGrantRow, grant_id)
            return _grant(row) if row is not None else None

        return self._run(read)

    def grants_for_profile(self, profile_id: str) -> list[GrantRecord]:
        def read(session: Session) -> list[GrantRecord]:
            rows = session.scalars(
                select(AccessGrantRow).where(AccessGrantRow.profile_id == profile_id)
            ).all()
            return [_grant(row) for row in rows]

        return self._run(read)

    def insert_grant(self, record: GrantRecord) -> None:
        self._run(lambda session: session.add(_grant_row(record)))

    def update_grant(self, record: GrantRecord) -> None:
        def write(session: Session) -> None:
            row = session.get(AccessGrantRow, record.id)
            if row is None:
                return
            row.profile_id = record.profile_id
            row.row_rule = record.row_rule
            row.actions = list(record.actions)
            row.status = record.status
            row.locked = record.locked
            row.valid_until = record.valid_until
            row.updated_at = record.updated_at

        self._run(write)

    def delete_grant(self, grant_id: str) -> None:
        self._run(
            lambda session: session.execute(
                delete(AccessGrantRow).where(AccessGrantRow.id == grant_id)
            )
        )

    def restrictions(self, entity_id: str) -> list[RestrictionRecord]:
        def read(session: Session) -> list[RestrictionRecord]:
            rows = session.scalars(
                select(AccessRestrictionRow).where(
                    AccessRestrictionRow.entity_id == entity_id
                )
            ).all()
            return [_restriction(row) for row in rows]

        return self._run(read)

    def membership_facts(
        self, entity_ids: frozenset[str]
    ) -> dict[str, MembershipFacts]:
        if not entity_ids:
            return {}

        def read(session: Session) -> dict[str, MembershipFacts]:
            ladders = [
                _ladder(row)
                for row in session.scalars(
                    select(PresentationLadderRow).where(
                        PresentationLadderRow.entity_id.in_(entity_ids)
                    )
                ).all()
            ]
            profiles = [
                _profile(row)
                for row in session.scalars(
                    select(AccessProfileRow).where(
                        AccessProfileRow.entity_id.in_(entity_ids)
                    )
                ).all()
            ]
            grants = [
                _grant(row)
                for row in session.scalars(
                    select(AccessGrantRow).where(AccessGrantRow.entity_id.in_(entity_ids))
                ).all()
            ]
            restrictions = [
                _restriction(row)
                for row in session.scalars(
                    select(AccessRestrictionRow).where(
                        AccessRestrictionRow.entity_id.in_(entity_ids)
                    )
                ).all()
            ]
            return _bundle_facts(entity_ids, ladders, profiles, grants, restrictions)

        return self._run(read)

    def restriction(self, restriction_id: str) -> RestrictionRecord | None:
        def read(session: Session) -> RestrictionRecord | None:
            row = session.get(AccessRestrictionRow, restriction_id)
            return _restriction(row) if row is not None else None

        return self._run(read)

    def insert_restriction(self, record: RestrictionRecord) -> None:
        self._run(lambda session: session.add(_restriction_row(record)))

    def update_restriction(self, record: RestrictionRecord) -> None:
        def write(session: Session) -> None:
            row = session.get(AccessRestrictionRow, record.id)
            if row is None:
                return
            row.applies_to = dict(record.applies_to)
            row.row_rule = record.row_rule
            row.deny_columns = list(record.deny_columns)
            row.ceilings = list(record.ceilings)
            row.actions = list(record.actions)
            row.updated_at = record.updated_at

        self._run(write)

    def delete_restriction(self, restriction_id: str) -> None:
        self._run(
            lambda session: session.execute(
                delete(AccessRestrictionRow).where(
                    AccessRestrictionRow.id == restriction_id
                )
            )
        )

    def bindings(self, entity_id: str) -> list[BindingRecord]:
        def read(session: Session) -> list[BindingRecord]:
            rows = session.scalars(
                select(ProfileViewBindingRow).where(
                    ProfileViewBindingRow.entity_id == entity_id
                )
            ).all()
            return [_binding(row) for row in rows]

        return self._run(read)

    def bindings_by_entity(
        self, entity_ids: frozenset[str]
    ) -> dict[str, tuple[BindingRecord, ...]]:
        if not entity_ids:
            return {}

        def read(session: Session) -> dict[str, tuple[BindingRecord, ...]]:
            rows = session.scalars(
                select(ProfileViewBindingRow).where(
                    ProfileViewBindingRow.entity_id.in_(entity_ids)
                )
            ).all()
            grouped: dict[str, list[BindingRecord]] = {eid: [] for eid in entity_ids}
            for row in rows:
                grouped[row.entity_id].append(_binding(row))
            return {eid: tuple(items) for eid, items in grouped.items()}

        return self._run(read)

    def replace_bindings(self, entity_id: str, records: list[BindingRecord]) -> None:
        def write(session: Session) -> None:
            session.execute(
                delete(ProfileViewBindingRow).where(
                    ProfileViewBindingRow.entity_id == entity_id
                )
            )
            session.add_all(_binding_row(item) for item in records)

        self._run(write)

    def append_log(self, record: AccessLogRecord) -> None:
        self._run(lambda session: session.add(_log_row(record)))

    def logs_for_entity(self, entity_id: str) -> list[AccessLogRecord]:
        def read(session: Session) -> list[AccessLogRecord]:
            rows = session.scalars(
                select(EntityAccessLogRow)
                .where(EntityAccessLogRow.entity_id == entity_id)
                .order_by(EntityAccessLogRow.created_at)
            ).all()
            return [_log(row) for row in rows]

        return self._run(read)

    def logs_for_request(self, request_id: str) -> list[AccessLogRecord]:
        def read(session: Session) -> list[AccessLogRecord]:
            rows = session.scalars(
                select(EntityAccessLogRow)
                .where(EntityAccessLogRow.request_id == request_id)
                .order_by(EntityAccessLogRow.created_at)
            ).all()
            return [_log(row) for row in rows]

        return self._run(read)

    def delete_logs_before(self, instant: datetime) -> int:
        cutoff_hour = _truncate_hour(instant)

        def write(session: Session) -> int:
            result = session.execute(
                delete(EntityAccessLogRow).where(EntityAccessLogRow.created_at < instant)
            )
            session.execute(
                delete(EntityAccessHourlyRow).where(
                    EntityAccessHourlyRow.hour < cutoff_hour
                )
            )
            return int(result.rowcount or 0)

        return self._run(write)

    def roll_hourly(self, now: datetime | None = None) -> int:
        effective_now = now or utc_now()
        upper = _truncate_hour(effective_now - _ROLLUP_GRACE)
        total_buckets = 0

        def step(session: Session) -> tuple[int, bool]:
            state = session.get(EntityAccessRollupStateRow, _ROLLUP_STATE_KEY)
            if state is not None:
                start = state.rolled_through
            else:
                min_ts = session.scalar(select(func.min(EntityAccessLogRow.created_at)))
                if min_ts is None:
                    return 0, False
                start = _truncate_hour(min_ts)
            if start >= upper:
                return 0, False
            chunk_end = min(start + _ROLLUP_CHUNK, upper)
            hour_expr = func.date_trunc("hour", EntityAccessLogRow.created_at).label(
                "hour"
            )
            select_stmt = (
                select(
                    EntityAccessLogRow.entity_id,
                    hour_expr,
                    EntityAccessLogRow.surface,
                    EntityAccessLogRow.verb,
                    EntityAccessLogRow.outcome_code,
                    func.count().label("calls"),
                )
                .where(
                    EntityAccessLogRow.created_at >= start,
                    EntityAccessLogRow.created_at < chunk_end,
                )
                .group_by(
                    EntityAccessLogRow.entity_id,
                    hour_expr,
                    EntityAccessLogRow.surface,
                    EntityAccessLogRow.verb,
                    EntityAccessLogRow.outcome_code,
                )
            )
            stmt = pg_insert(EntityAccessHourlyRow).from_select(
                ["entity_id", "hour", "surface", "verb", "outcome_code", "calls"],
                select_stmt,
            )
            stmt = stmt.on_conflict_do_update(
                index_elements=[
                    "entity_id",
                    "hour",
                    "surface",
                    "verb",
                    "outcome_code",
                ],
                set_={"calls": stmt.excluded.calls},
            )
            res = session.execute(stmt)
            if state is None:
                session.add(
                    EntityAccessRollupStateRow(
                        key=_ROLLUP_STATE_KEY,
                        rolled_through=chunk_end,
                    )
                )
            else:
                state.rolled_through = chunk_end
            return int(res.rowcount or 0), chunk_end < upper

        while True:
            written, more = self._run(step)
            total_buckets += written
            if not more:
                break
        return total_buckets

    def pending_view_entity_ids(self, entity_ids: Sequence[str]) -> set[str]:
        wanted = list(dict.fromkeys(entity_ids))
        if not wanted:
            return set()

        def read(session: Session) -> set[str]:
            pending: set[str] = set()
            rev_rows = session.scalars(
                select(PolicyRevisionRow.entity_id).where(
                    PolicyRevisionRow.entity_id.in_(wanted),
                    PolicyRevisionRow.revision > PolicyRevisionRow.views_revision,
                )
            ).all()
            pending.update(rev_rows)
            bind_rows = session.scalars(
                select(ProfileViewBindingRow.entity_id).where(
                    ProfileViewBindingRow.entity_id.in_(wanted),
                    ProfileViewBindingRow.status != "ready",
                )
            ).all()
            pending.update(bind_rows)
            return pending

        return self._run(read)

    def aggregate_log_facts(
        self, entity_ids: Sequence[str], since: datetime
    ) -> LogAggregateFacts:
        wanted = list(dict.fromkeys(entity_ids))
        if not wanted:
            return LogAggregateFacts(
                counts=(),
                p95_overall_ms=None,
                p95_by_entity_ms={},
                last_write_ok_by_entity={},
                actors=(),
                sql_digests=(),
                hourly=(),
            )

        def read(session: Session) -> LogAggregateFacts:
            count_rows = session.execute(
                select(
                    EntityAccessLogRow.entity_id,
                    EntityAccessLogRow.verb,
                    EntityAccessLogRow.outcome_code,
                    EntityAccessLogRow.surface,
                    func.count().label("cnt"),
                    func.coalesce(func.sum(EntityAccessLogRow.row_count), 0).label("row_sum"),
                    func.max(EntityAccessLogRow.created_at).label("last_at"),
                )
                .where(
                    EntityAccessLogRow.entity_id.in_(wanted),
                    EntityAccessLogRow.created_at >= since,
                )
                .group_by(
                    EntityAccessLogRow.entity_id,
                    EntityAccessLogRow.verb,
                    EntityAccessLogRow.outcome_code,
                    EntityAccessLogRow.surface,
                )
            ).all()
            counts = tuple(
                LogVerbOutcomeCount(
                    entity_id=r.entity_id,
                    verb=r.verb,
                    outcome_code=r.outcome_code,
                    count=int(r.cnt),
                    row_sum=int(r.row_sum or 0),
                    last_at=r.last_at,
                    surface=r.surface,
                )
                for r in count_rows
            )

            p95_overall_raw = session.execute(
                select(
                    func.percentile_disc(0.95)
                    .within_group(EntityAccessLogRow.duration_ms)
                    .label("p95")
                ).where(
                    EntityAccessLogRow.entity_id.in_(wanted),
                    EntityAccessLogRow.created_at >= since,
                    EntityAccessLogRow.duration_ms.is_not(None),
                )
            ).scalar_one_or_none()
            p95_overall = int(p95_overall_raw) if p95_overall_raw is not None else None

            p95_ent_rows = session.execute(
                select(
                    EntityAccessLogRow.entity_id,
                    func.percentile_disc(0.95)
                    .within_group(EntityAccessLogRow.duration_ms)
                    .label("p95"),
                )
                .where(
                    EntityAccessLogRow.entity_id.in_(wanted),
                    EntityAccessLogRow.created_at >= since,
                    EntityAccessLogRow.duration_ms.is_not(None),
                )
                .group_by(EntityAccessLogRow.entity_id)
            ).all()
            p95_by_entity = {
                r.entity_id: int(r.p95)
                for r in p95_ent_rows
                if r.p95 is not None
            }

            last_write_rows = session.execute(
                select(
                    EntityAccessLogRow.entity_id,
                    func.max(EntityAccessLogRow.created_at).label("last_at"),
                )
                .where(
                    EntityAccessLogRow.entity_id.in_(wanted),
                    EntityAccessLogRow.verb.in_(tuple(WRITE_VERBS)),
                    EntityAccessLogRow.outcome_code == OUTCOME_OK,
                    (EntityAccessLogRow.row_count > 0)
                    | (
                        (EntityAccessLogRow.verb == "channel-write")
                        & (EntityAccessLogRow.unchanged_rows > 0)
                    ),
                )
                .group_by(EntityAccessLogRow.entity_id)
            ).all()
            last_write = {
                r.entity_id: r.last_at
                for r in last_write_rows
                if r.last_at is not None
            }

            err_expr = case((EntityAccessLogRow.outcome_code == OUTCOME_OK, 0), else_=1)
            read_rows_expr = case(
                (EntityAccessLogRow.verb.in_(tuple(WRITE_VERBS)), 0),
                else_=func.coalesce(EntityAccessLogRow.row_count, 0),
            )
            actor_rows = session.execute(
                select(
                    EntityAccessLogRow.user_id,
                    EntityAccessLogRow.pat_id,
                    func.count().label("calls"),
                    func.sum(err_expr).label("errors"),
                    func.sum(read_rows_expr).label("rows_read"),
                )
                .where(
                    EntityAccessLogRow.entity_id.in_(wanted),
                    EntityAccessLogRow.created_at >= since,
                )
                .group_by(EntityAccessLogRow.user_id, EntityAccessLogRow.pat_id)
                .order_by(func.count().desc())
                .limit(50)
            ).all()
            actors = tuple(
                ActorUsageCount(
                    user_id=r.user_id,
                    pat_id=r.pat_id,
                    calls=int(r.calls),
                    errors=int(r.errors or 0),
                    rows_read=int(r.rows_read or 0),
                )
                for r in actor_rows
            )

            sql_rows = session.execute(
                select(
                    EntityAccessLogRow.sql_sha256,
                    func.max(EntityAccessLogRow.statement_summary).label("summary"),
                    func.count().label("calls"),
                    func.sum(err_expr).label("errors"),
                    func.avg(EntityAccessLogRow.duration_ms).label("avg_ms"),
                )
                .where(
                    EntityAccessLogRow.entity_id.in_(wanted),
                    EntityAccessLogRow.created_at >= since,
                    EntityAccessLogRow.verb == "sql",
                    EntityAccessLogRow.sql_sha256.is_not(None),
                )
                .group_by(EntityAccessLogRow.sql_sha256)
                .order_by(func.count().desc())
                .limit(20)
            ).all()
            sql_digests = tuple(
                SqlDigestCount(
                    sql_sha256=r.sql_sha256,
                    statement_summary=r.summary,
                    calls=int(r.calls),
                    errors=int(r.errors or 0),
                    avg_duration_ms=round(float(r.avg_ms)) if r.avg_ms is not None else None,
                )
                for r in sql_rows
                if r.sql_sha256 is not None
            )

            hour_col = func.date_trunc("hour", EntityAccessLogRow.created_at).label("hr")
            surf_col = EntityAccessLogRow.surface.label("surf")
            hourly_rows = session.execute(
                select(
                    hour_col,
                    surf_col,
                    func.count().label("calls"),
                    func.sum(err_expr).label("errors"),
                )
                .where(
                    EntityAccessLogRow.entity_id.in_(wanted),
                    EntityAccessLogRow.created_at >= since,
                )
                .group_by(hour_col, surf_col)
                .order_by(hour_col, surf_col)
            ).all()
            hourly = tuple(
                LogHourlyBucket(
                    hour=r.hr,
                    surface=r.surf,
                    calls=int(r.calls),
                    errors=int(r.errors or 0),
                )
                for r in hourly_rows
            )

            return LogAggregateFacts(
                counts=counts,
                p95_overall_ms=p95_overall,
                p95_by_entity_ms=p95_by_entity,
                last_write_ok_by_entity=last_write,
                actors=actors,
                sql_digests=sql_digests,
                hourly=hourly,
            )

        return self._run(read)

    def count_calls_by_entity(
        self, entity_ids: Sequence[str], *, since: datetime
    ) -> dict[str, int]:
        wanted = list(dict.fromkeys(entity_ids))
        if not wanted:
            return {}
        since_hour = _ceil_hour(since)

        def read(session: Session) -> dict[str, int]:
            state = session.get(EntityAccessRollupStateRow, _ROLLUP_STATE_KEY)
            rolled_through = state.rolled_through if state is not None else None
            totals: dict[str, int] = {}
            if rolled_through is not None and rolled_through > since_hour:
                hourly_rows = session.execute(
                    select(
                        EntityAccessHourlyRow.entity_id,
                        func.sum(EntityAccessHourlyRow.calls).label("cnt"),
                    )
                    .where(
                        EntityAccessHourlyRow.hour >= since_hour,
                        EntityAccessHourlyRow.hour < rolled_through,
                        EntityAccessHourlyRow.entity_id.in_(wanted),
                    )
                    .group_by(EntityAccessHourlyRow.entity_id)
                ).all()
                for row in hourly_rows:
                    totals[str(row.entity_id)] = int(row.cnt or 0)
            tail_since = max(rolled_through, since) if rolled_through is not None else since
            tail_rows = session.execute(
                select(
                    EntityAccessLogRow.entity_id,
                    func.count().label("cnt"),
                )
                .where(
                    EntityAccessLogRow.entity_id.in_(wanted),
                    EntityAccessLogRow.created_at >= tail_since,
                )
                .group_by(EntityAccessLogRow.entity_id)
            ).all()
            for row in tail_rows:
                eid = str(row.entity_id)
                totals[eid] = totals.get(eid, 0) + int(row.cnt)
            return totals

        return self._run(read)

    def list_logs(
        self,
        *,
        entity_ids: Sequence[str] | None = None,
        entity_id: str | None = None,
        outcome: str | None = None,
        verb: str | None = None,
        request_id: str | None = None,
        user_id: str | None = None,
        pat_id: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[AccessLogRecord], int]:
        def read(session: Session) -> tuple[list[AccessLogRecord], int]:
            preds = []
            if entity_ids is not None:
                allowed = list(dict.fromkeys(entity_ids))
                if not allowed:
                    return [], 0
                preds.append(EntityAccessLogRow.entity_id.in_(allowed))
            if entity_id:
                preds.append(EntityAccessLogRow.entity_id == entity_id)
            if outcome == "ok":
                preds.append(EntityAccessLogRow.outcome_code == OUTCOME_OK)
            elif outcome == "error":
                preds.append(EntityAccessLogRow.outcome_code != OUTCOME_OK)
            elif outcome:
                preds.append(EntityAccessLogRow.outcome_code == outcome)
            if verb:
                preds.append(EntityAccessLogRow.verb == verb)
            if request_id:
                preds.append(EntityAccessLogRow.request_id == request_id)
            if user_id:
                preds.append(EntityAccessLogRow.user_id == user_id)
            if pat_id:
                preds.append(EntityAccessLogRow.pat_id == pat_id)
            if since is not None:
                preds.append(EntityAccessLogRow.created_at >= since)
            if until is not None:
                preds.append(EntityAccessLogRow.created_at <= until)
            count_stmt = select(func.count()).select_from(EntityAccessLogRow)
            list_stmt = select(EntityAccessLogRow)
            if preds:
                count_stmt = count_stmt.where(*preds)
                list_stmt = list_stmt.where(*preds)
            total = int(session.scalar(count_stmt) or 0)
            stmt = apply_sql_page(
                list_stmt.order_by(
                    EntityAccessLogRow.created_at.desc(),
                    EntityAccessLogRow.id.desc(),
                ),
                limit=limit,
                offset=offset,
            )
            rows = session.scalars(stmt).all()
            return [_log(row) for row in rows], total

        return self._run(read)

    def get_log(self, log_id: str) -> AccessLogRecord | None:
        def read(session: Session) -> AccessLogRecord | None:
            row = session.get(EntityAccessLogRow, log_id)
            return _log(row) if row is not None else None

        return self._run(read)


def _bundle_facts(
    entity_ids: frozenset[str],
    ladders: list[LadderRecord],
    profiles: list[ProfileRecord],
    grants: list[GrantRecord],
    restrictions: list[RestrictionRecord],
) -> dict[str, MembershipFacts]:
    ladders_by: dict[str, list[LadderRecord]] = {entity_id: [] for entity_id in entity_ids}
    profiles_by: dict[str, list[ProfileRecord]] = {
        entity_id: [] for entity_id in entity_ids
    }
    grants_by: dict[str, list[GrantRecord]] = {entity_id: [] for entity_id in entity_ids}
    restrictions_by: dict[str, list[RestrictionRecord]] = {
        entity_id: [] for entity_id in entity_ids
    }
    for item in ladders:
        ladders_by[item.entity_id].append(item)
    for item in profiles:
        profiles_by[item.entity_id].append(item)
    for item in grants:
        grants_by[item.entity_id].append(item)
    for item in restrictions:
        restrictions_by[item.entity_id].append(item)
    return {
        entity_id: MembershipFacts(
            ladders=tuple(ladders_by[entity_id]),
            profiles=tuple(profiles_by[entity_id]),
            grants=tuple(grants_by[entity_id]),
            restrictions=tuple(restrictions_by[entity_id]),
        )
        for entity_id in entity_ids
    }


def _ladder(row: PresentationLadderRow) -> LadderRecord:
    return LadderRecord(
        entity_id=row.entity_id,
        attribute_id=row.attribute_id,
        levels=list(row.levels),
        updated_at=row.updated_at,
    )


def _profile(row: AccessProfileRow) -> ProfileRecord:
    return ProfileRecord(
        id=row.id,
        entity_id=row.entity_id,
        key=row.key,
        name=row.name,
        description=row.description,
        columns=list(row.columns),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _profile_row(record: ProfileRecord) -> AccessProfileRow:
    return AccessProfileRow(
        id=record.id,
        entity_id=record.entity_id,
        key=record.key,
        name=record.name,
        description=record.description,
        columns=list(record.columns),
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _grant(row: AccessGrantRow) -> GrantRecord:
    return GrantRecord(
        id=row.id,
        entity_id=row.entity_id,
        subject_type=row.subject_type,
        subject_id=row.subject_id,
        profile_id=row.profile_id,
        row_rule=row.row_rule,
        actions=list(row.actions),
        status=row.status,
        locked=bool(row.locked),
        valid_until=row.valid_until,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _grant_row(record: GrantRecord) -> AccessGrantRow:
    return AccessGrantRow(
        id=record.id,
        entity_id=record.entity_id,
        subject_type=record.subject_type,
        subject_id=record.subject_id,
        profile_id=record.profile_id,
        row_rule=record.row_rule,
        actions=list(record.actions),
        status=record.status,
        locked=record.locked,
        valid_until=record.valid_until,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _restriction(row: AccessRestrictionRow) -> RestrictionRecord:
    return RestrictionRecord(
        id=row.id,
        entity_id=row.entity_id,
        applies_to=dict(row.applies_to),
        row_rule=row.row_rule,
        deny_columns=list(row.deny_columns),
        ceilings=list(row.ceilings),
        actions=list(row.actions),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _restriction_row(record: RestrictionRecord) -> AccessRestrictionRow:
    return AccessRestrictionRow(
        id=record.id,
        entity_id=record.entity_id,
        applies_to=dict(record.applies_to),
        row_rule=record.row_rule,
        deny_columns=list(record.deny_columns),
        ceilings=list(record.ceilings),
        actions=list(record.actions),
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _binding(row: ProfileViewBindingRow) -> BindingRecord:
    return BindingRecord(
        entity_id=row.entity_id,
        head_version_id=row.head_version_id,
        policy_revision=row.policy_revision,
        combo_key=row.combo_key,
        shape_key=row.shape_key,
        action=row.action,
        view_name=row.view_name,
        columns=list(row.columns),
        ddl_sha256=row.ddl_sha256,
        status=row.status,
        sql=row.sql,
    )


def _binding_row(record: BindingRecord) -> ProfileViewBindingRow:
    return ProfileViewBindingRow(
        entity_id=record.entity_id,
        shape_key=record.shape_key,
        head_version_id=record.head_version_id,
        policy_revision=record.policy_revision,
        combo_key=record.combo_key,
        action=record.action,
        view_name=record.view_name,
        columns=list(record.columns),
        ddl_sha256=record.ddl_sha256,
        status=record.status,
        sql=record.sql,
    )


def _log(row: EntityAccessLogRow) -> AccessLogRecord:
    return AccessLogRecord(
        id=row.id,
        created_at=row.created_at,
        user_id=row.user_id,
        pat_id=row.pat_id,
        request_id=row.request_id,
        entity_id=row.entity_id,
        verb=row.verb,
        effective_grant_ids=list(row.effective_grant_ids),
        narrowing=row.narrowing,
        view_name=row.view_name,
        policy_revision=row.policy_revision,
        row_count=row.row_count,
        unchanged_rows=row.unchanged_rows,
        outcome_code=row.outcome_code,
        preview_subject_user_id=row.preview_subject_user_id,
        duration_ms=row.duration_ms,
        sql_sha256=row.sql_sha256,
        statement_summary=row.statement_summary,
        surface=row.surface or infer_surface(row.verb),
        query_shape=row.query_shape,
    )


def _log_row(record: AccessLogRecord) -> EntityAccessLogRow:
    return EntityAccessLogRow(
        id=record.id,
        created_at=record.created_at,
        user_id=record.user_id,
        pat_id=record.pat_id,
        request_id=record.request_id,
        entity_id=record.entity_id,
        verb=record.verb,
        effective_grant_ids=list(record.effective_grant_ids),
        narrowing=record.narrowing,
        view_name=record.view_name,
        policy_revision=record.policy_revision,
        row_count=record.row_count,
        unchanged_rows=record.unchanged_rows,
        outcome_code=record.outcome_code,
        preview_subject_user_id=record.preview_subject_user_id,
        duration_ms=record.duration_ms,
        sql_sha256=record.sql_sha256,
        statement_summary=record.statement_summary,
        surface=_stored_surface(record.surface, record.verb),
        query_shape=record.query_shape,
    )


_memory_singleton: MemoryAccessStore | None = None
_memory_lock = threading.Lock()


@lru_cache
def get_access_store() -> MemoryAccessStore | SqlAccessStore:
    settings = get_settings()
    if settings.store_backend == "memory":
        global _memory_singleton
        with _memory_lock:
            if _memory_singleton is None:
                _memory_singleton = MemoryAccessStore()
            return _memory_singleton
    return SqlAccessStore()


def reset_access_store() -> None:
    global _memory_singleton
    with _memory_lock:
        _memory_singleton = None
    get_access_store.cache_clear()
