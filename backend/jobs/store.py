"""Job status machine and store adapters."""

from __future__ import annotations

from backend.core.time import format_instant, utc_now
import logging
import os
import threading
import uuid
from collections.abc import Callable, Iterator, Set as AbstractSet
from contextlib import contextmanager
from copy import copy
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache
from typing import Any, Literal, Sequence

from sqlalchemy import case, func, or_, select, update
from sqlalchemy.orm import Session

from backend.core.config import get_settings
from backend.core.db import session_scope
from backend.jobs.models import JobRow
from backend.jobs.parameters import reaper_lost_detection_sec


JobStatus = Literal["queued", "running", "succeeded", "failed", "cancelled"]
TERMINAL: frozenset[str] = frozenset({"succeeded", "failed", "cancelled"})

logger = logging.getLogger(__name__)

# A terminal observer runs only after a compare-and-swap actually changes status.
# The optional session is the caller's transaction when one was passed in.
TerminalObserver = Callable[["JobRecord", Session | None], None]
_terminal_observers: dict[str, list[TerminalObserver]] = {}
_terminal_observer_lock = threading.Lock()
_admission_terminal_hook: TerminalObserver | None = None


def register_admission_terminal_hook(hook: TerminalObserver) -> None:
    """Internal hook for ``jobs.admission`` to replenish slots after commit."""
    global _admission_terminal_hook
    _admission_terminal_hook = hook


def register_terminal_observer(kind: str, observer: TerminalObserver) -> None:
    """Register ``observer`` for Jobs of ``kind``. Idempotent for the same function."""
    with _terminal_observer_lock:
        bucket = _terminal_observers.setdefault(kind, [])
        if observer not in bucket:
            bucket.append(observer)


def _observers_for(kind: str) -> list[TerminalObserver]:
    with _terminal_observer_lock:
        return list(_terminal_observers.get(kind, ()))


def _dispatch_terminal_observers(
    record: JobRecord,
    session: Session | None,
    *,
    isolate_errors: bool,
) -> None:
    """Notify kind observers. A caller-owned session sees observer errors.

    When this store owns the session, an observer runs inside a savepoint and
    a failure is logged. The terminal status still commits. With no session,
    each observer is isolated the same way.
    """
    observers = _observers_for(record.kind)
    if not observers:
        return
    if isolate_errors and session is not None:
        try:
            with session.begin_nested():
                for observer in observers:
                    observer(record, session)
        except Exception:
            logger.exception(
                "terminal observer failed for %s job %s", record.kind, record.id
            )
        return
    for observer in observers:
        try:
            observer(record, session)
        except Exception:
            if not isolate_errors:
                raise
            logger.exception(
                "terminal observer failed for %s job %s", record.kind, record.id
            )


def _invoke_admission_terminal_hook(
    record: JobRecord, session: Session | None
) -> None:
    """Replenish admission slots when the row is terminal.

    Kind observers run only after this call changes status. This hook also
    runs when a concurrent writer already terminalized the row, because a
    lost compare-and-swap must still wake waiting jobs. Replenish is idempotent.
    """
    if _admission_terminal_hook is None:
        return
    try:
        _admission_terminal_hook(record, session)
    except Exception:
        logger.exception(
            "admission terminal hook failed for %s job %s",
            record.kind,
            record.id,
        )


ERROR_WORKER_LOST = "JOB_WORKER_LOST"
ERROR_RUNNING_TIMEOUT = "JOB_RUNNING_TIMEOUT"
UNKNOWN_WORKER_ID = "celery@unknown"

_UNFINISHED: tuple[str, ...] = ("queued", "running")
_RUNNING_ONLY: tuple[str, ...] = ("running",)


@dataclass
class JobRecord:
    id: str
    kind: str
    status: JobStatus
    input: dict[str, Any]
    result: dict[str, Any] | None
    created_by: str | None
    celery_task_id: str | None
    error_code: str | None
    error_summary: str | None
    summary: str
    trigger_kind: str | None
    trigger_ref: str | None
    log_body: str
    log_updated_at: datetime | None
    scheduled_for: datetime | None
    claimed_by: str | None
    locked_at: datetime | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    running_timeout_sec: int | None = None
    access_stamp: str | None = None
    is_delayed_recovery: bool = False
    dispatched_at: datetime | None = None


class UniqueScheduledForError(Exception):
    def __init__(self, existing_job_id: str) -> None:
        self.existing_job_id = existing_job_id
        super().__init__(existing_job_id)


def _is_unique_violation(exc: BaseException) -> bool:
    orig = getattr(exc, "orig", None)
    return orig is not None and getattr(orig, "pgcode", None) == "23505"


class MemoryJobStore:
    def __init__(self) -> None:
        self._by_id: dict[str, JobRecord] = {}
        self._lock = threading.RLock()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Roll back Job inserts and status transitions with a memory domain write."""
        with self._lock:
            before = {key: copy(job) for key, job in self._by_id.items()}
            try:
                yield
            except Exception:
                self._by_id = before
                raise

    def create(
        self, record: JobRecord, *, session: Session | None = None
    ) -> JobRecord:
        del session
        with self._lock:
            if record.scheduled_for is not None and record.trigger_kind == "schedule":
                for existing in self._by_id.values():
                    if (
                        existing.trigger_kind == "schedule"
                        and existing.trigger_ref == record.trigger_ref
                        and existing.scheduled_for == record.scheduled_for
                    ):
                        raise UniqueScheduledForError(existing.id)
            self._by_id[record.id] = record
            return record

    def get(
        self,
        job_id: str,
        *,
        session: Session | None = None,
        for_update: bool = False,
        access_stamps: AbstractSet[str] | None = None,
    ) -> JobRecord | None:
        del session
        with self._lock:
            record = self._by_id.get(job_id)
            if record is None or not stamp_visible(record.access_stamp, access_stamps):
                return None
            return record

    def latest_for_input(
        self,
        kind: str,
        key: str,
        value: str,
        *,
        unfinished: bool = False,
        session: Session | None = None,
    ) -> JobRecord | None:
        with self._lock:
            return max(
                (
                    job
                    for job in self._by_id.values()
                    if job.kind == kind
                    and job.input.get(key) == value
                    and (not unfinished or job.status in _UNFINISHED)
                ),
                key=lambda job: (job.created_at, job.id),
                default=None,
            )

    def get_many(self, job_ids: Sequence[str]) -> dict[str, JobRecord]:
        ids = list(dict.fromkeys(job_ids))
        if not ids:
            return {}
        found: dict[str, JobRecord] = {}
        with self._lock:
            for job_id in ids:
                record = self._by_id.get(job_id)
                if record is not None:
                    found[job_id] = record
        return found

    def delete(self, job_id: str) -> None:
        """Remove one Job row. Callers that still need the run delete that first."""
        with self._lock:
            self._by_id.pop(job_id, None)

    def count_unfinished(
        self, *, kind: str, trigger_kind: str, trigger_ref: str, session: None
    ) -> int:
        with self._lock:
            return sum(
                r.kind == kind
                and r.trigger_kind == trigger_kind
                and r.trigger_ref == trigger_ref
                and r.status in _UNFINISHED
                for r in self._by_id.values()
            )

    def append_log(self, job_id: str, line: str, at: datetime) -> JobRecord | None:
        with self._lock:
            record = self._by_id.get(job_id)
            if record is None:
                return None
            record.log_body = f"{record.log_body}\n{line}" if record.log_body else line
            record.log_updated_at = at
            return record

    def list(
        self,
        *,
        kind: str | None = None,
        status: JobStatus | None = None,
        trigger_kind: str | None = None,
        trigger_ref: str | None = None,
        limit: int | None = None,
        offset: int = 0,
        access_stamps: AbstractSet[str] | None = None,
    ) -> tuple[list[JobRecord], int]:
        with self._lock:
            items = list(self._by_id.values())
            if kind is not None:
                items = [r for r in items if r.kind == kind]
            if status is not None:
                items = [r for r in items if r.status == status]
            if trigger_kind is not None:
                items = [r for r in items if r.trigger_kind == trigger_kind]
            if trigger_ref is not None:
                items = [r for r in items if r.trigger_ref == trigger_ref]
            items = _visible_stamps(items, access_stamps)
            items.sort(key=lambda r: (r.created_at, r.id), reverse=True)
            total = len(items)
            start = max(0, offset)
            if limit is None:
                return items[start:], total
            return items[start : start + max(0, limit)], total

    def list_terminal_since(self, *, kind: str, since: datetime) -> list[JobRecord]:
        """Terminal Jobs of ``kind`` whose ``finished_at`` is at or after ``since``."""
        with self._lock:
            return [
                record
                for record in self._by_id.values()
                if record.kind == kind
                and record.status in TERMINAL
                and record.finished_at is not None
                and record.finished_at >= since
            ]

    def facets(
        self,
        *,
        since: datetime,
        kind: str | None = None,
        access_stamps: AbstractSet[str] | None = None,
    ) -> tuple[int, int, int, int, dict[str, int]]:
        with self._lock:
            items = list(self._by_id.values())
            if kind is not None:
                items = [r for r in items if r.kind == kind]
            items = _visible_stamps(items, access_stamps)
            queued = 0
            running = 0
            succeeded_24h = 0
            failed_24h = 0
            by_kind: dict[str, int] = {}
            for r in items:
                if r.status == "queued":
                    queued += 1
                    by_kind[r.kind] = by_kind.get(r.kind, 0) + 1
                elif r.status == "running":
                    running += 1
                    by_kind[r.kind] = by_kind.get(r.kind, 0) + 1
                elif r.finished_at is not None and r.finished_at >= since:
                    if r.status == "succeeded":
                        succeeded_24h += 1
                        by_kind[r.kind] = by_kind.get(r.kind, 0) + 1
                    elif r.status == "failed":
                        failed_24h += 1
                        by_kind[r.kind] = by_kind.get(r.kind, 0) + 1
            return queued, running, succeeded_24h, failed_24h, by_kind

    def recent_by_trigger_refs(
        self,
        *,
        trigger_kind: str,
        trigger_refs: Sequence[str],
        per_ref: int,
    ) -> dict[str, list[JobRecord]]:
        """Newest-first Jobs per trigger_ref, at most ``per_ref`` each."""
        wanted = set(trigger_refs)
        grouped: dict[str, list[JobRecord]] = {ref: [] for ref in wanted}
        with self._lock:
            items = [
                r
                for r in self._by_id.values()
                if r.trigger_kind == trigger_kind and r.trigger_ref in wanted
            ]
        items.sort(key=lambda r: (r.created_at, r.id), reverse=True)
        for record in items:
            bucket = grouped[record.trigger_ref]  # type: ignore[index]
            if len(bucket) < per_ref:
                bucket.append(record)
        return grouped

    def claim_queued(
        self,
        job_id: str,
        *,
        celery_task_id: str | None = None,
        claimed_by: str | None = None,
    ) -> JobRecord | None:
        """CAS queued→running. Returns the running record only when this caller claimed it."""
        with self._lock:
            record = self._by_id.get(job_id)
            if record is None or record.status != "queued":
                return None
            now = utc_now()
            record.status = "running"
            record.started_at = now
            record.locked_at = now
            if celery_task_id:
                record.celery_task_id = celery_task_id
            if claimed_by:
                record.claimed_by = claimed_by
            self._by_id[job_id] = record
            return record

    def touch_occupancy(self, claimed_by: str) -> int:
        now = utc_now()
        with self._lock:
            touched = 0
            for record in self._by_id.values():
                if record.status == "running" and record.claimed_by == claimed_by:
                    record.locked_at = now
                    touched += 1
            return touched

    def set_celery_task_id(
        self, job_id: str, celery_task_id: str
    ) -> JobRecord | None:
        with self._lock:
            record = self._by_id.get(job_id)
            if record is None:
                return None
            record.celery_task_id = celery_task_id
            return record

    def cas_terminal(
        self,
        job_id: str,
        *,
        to_status: JobStatus,
        from_statuses: Sequence[str],
        error_code: str | None = None,
        error_summary: str | None = None,
        result: dict[str, Any] | None = None,
        session: Session | None = None,
    ) -> JobRecord | None:
        """Atomically terminalize if status is in from_statuses. 0 rows → return current.

        Observers run only when this call changes the status. The admission hook
        also runs when the row is already terminal, so a lost compare-and-swap
        still replenishes waiting jobs. Hooks run after the store lock is
        released. A passed session is forwarded; there is no SQL transaction to
        join on the memory adapter.
        """
        transitioned: JobRecord | None = None
        current: JobRecord | None = None
        with self._lock:
            record = self._by_id.get(job_id)
            if record is None:
                return None
            if record.status not in from_statuses:
                current = record
            else:
                record.status = to_status
                record.finished_at = utc_now()
                if to_status == "failed":
                    record.error_code = error_code
                    record.error_summary = error_summary
                if to_status == "succeeded":
                    record.result = dict(result) if result is not None else None
                self._by_id[job_id] = record
                transitioned = record
        target = transitioned if transitioned is not None else current
        if transitioned is not None:
            _dispatch_terminal_observers(
                transitioned, session, isolate_errors=session is None
            )
        if target is not None and target.status in TERMINAL:
            _invoke_admission_terminal_hook(target, session)
        return target


class SqlJobStore:
    def create(
        self, record: JobRecord, *, session: Session | None = None
    ) -> JobRecord:
        if session is not None:
            return self._create_on(session, record)
        with session_scope() as owned:
            return self._create_on(owned, record)

    def _create_on(self, session: Session, record: JobRecord) -> JobRecord:
        row = JobRow(
            id=record.id,
            kind=record.kind,
            status=record.status,
            input=dict(record.input),
            result=dict(record.result) if record.result is not None else None,
            created_by=record.created_by,
            celery_task_id=record.celery_task_id,
            error_code=record.error_code,
            error_summary=record.error_summary,
            summary=record.summary,
            trigger_kind=record.trigger_kind,
            trigger_ref=record.trigger_ref,
            log_body=record.log_body,
            log_updated_at=record.log_updated_at,
            scheduled_for=record.scheduled_for,
            is_delayed_recovery=record.is_delayed_recovery,
            running_timeout_sec=record.running_timeout_sec,
            claimed_by=record.claimed_by,
            locked_at=record.locked_at,
            created_at=record.created_at,
            started_at=record.started_at,
            finished_at=record.finished_at,
            dispatched_at=record.dispatched_at,
            access_stamp=record.access_stamp,
        )
        try:
            with session.begin_nested():
                session.add(row)
                session.flush()
        except Exception as exc:
            if _is_unique_violation(exc):
                existing_id = ""
                if (
                    record.trigger_kind == "schedule"
                    and record.trigger_ref
                    and record.scheduled_for is not None
                ):
                    found = session.scalar(
                        select(JobRow.id).where(
                            JobRow.trigger_kind == "schedule",
                            JobRow.trigger_ref == record.trigger_ref,
                            JobRow.scheduled_for == record.scheduled_for,
                        )
                    )
                    existing_id = found or ""
                raise UniqueScheduledForError(existing_id) from exc
            raise
        return _row_to_job(row)

    def get(
        self,
        job_id: str,
        *,
        session: Session | None = None,
        for_update: bool = False,
        access_stamps: AbstractSet[str] | None = None,
    ) -> JobRecord | None:
        if session is not None:
            row = session.get(JobRow, job_id, with_for_update=for_update)
            return _job_if_visible(row, access_stamps)
        with session_scope() as owned:
            row = owned.get(JobRow, job_id)
            return _job_if_visible(row, access_stamps)

    def latest_for_input(
        self,
        kind: str,
        key: str,
        value: str,
        *,
        unfinished: bool = False,
        session: Session | None = None,
    ) -> JobRecord | None:
        stmt = select(JobRow).where(
            JobRow.kind == kind, JobRow.input[key].astext == value
        )
        if unfinished:
            stmt = stmt.where(JobRow.status.in_(_UNFINISHED))
        stmt = stmt.order_by(JobRow.created_at.desc(), JobRow.id.desc()).limit(1)
        if session is not None:
            row = session.scalar(stmt)
        else:
            with session_scope() as owned:
                row = owned.scalar(stmt)
                return _row_to_job(row) if row else None
        return _row_to_job(row) if row else None

    def get_many(self, job_ids: Sequence[str]) -> dict[str, JobRecord]:
        ids = list(dict.fromkeys(job_ids))
        if not ids:
            return {}
        with session_scope() as session:
            rows = (
                session.execute(select(JobRow).where(JobRow.id.in_(ids)))
                .scalars()
                .all()
            )
            return {row.id: _row_to_job(row) for row in rows}

    def delete(self, job_id: str) -> None:
        """Remove one Job row. Not an HTTP delete."""
        with session_scope() as session:
            row = session.get(JobRow, job_id)
            if row is not None:
                session.delete(row)

    def append_log(self, job_id: str, line: str, at: datetime) -> JobRecord | None:
        with session_scope() as session:
            row = session.scalar(
                update(JobRow)
                .where(JobRow.id == job_id)
                .values(
                    log_body=case(
                        (JobRow.log_body == "", line),
                        else_=JobRow.log_body + "\n" + line,
                    ),
                    log_updated_at=at,
                )
                .returning(JobRow)
            )
            return None if row is None else _row_to_job(row)

    def count_unfinished(
        self, *, kind: str, trigger_kind: str, trigger_ref: str, session: Session
    ) -> int:
        return int(
            session.scalar(
                select(func.count())
                .select_from(JobRow)
                .where(
                    JobRow.kind == kind,
                    JobRow.trigger_kind == trigger_kind,
                    JobRow.trigger_ref == trigger_ref,
                    JobRow.status.in_(_UNFINISHED),
                )
            )
        )

    def list(
        self,
        *,
        kind: str | None = None,
        status: JobStatus | None = None,
        trigger_kind: str | None = None,
        trigger_ref: str | None = None,
        limit: int | None = None,
        offset: int = 0,
        access_stamps: AbstractSet[str] | None = None,
    ) -> tuple[list[JobRecord], int]:
        with session_scope() as session:
            filters = []
            if kind is not None:
                filters.append(JobRow.kind == kind)
            if status is not None:
                filters.append(JobRow.status == status)
            if trigger_kind is not None:
                filters.append(JobRow.trigger_kind == trigger_kind)
            if trigger_ref is not None:
                filters.append(JobRow.trigger_ref == trigger_ref)
            stamp_clause = opaque_stamp_clause(JobRow.access_stamp, access_stamps)
            if stamp_clause is not None:
                filters.append(stamp_clause)
            count_stmt = select(func.count()).select_from(JobRow)
            if filters:
                count_stmt = count_stmt.where(*filters)
            total = int(session.execute(count_stmt).scalar_one())
            stmt = select(JobRow)
            if filters:
                stmt = stmt.where(*filters)
            stmt = stmt.order_by(JobRow.created_at.desc(), JobRow.id.desc())
            if offset:
                stmt = stmt.offset(offset)
            if limit is not None:
                stmt = stmt.limit(limit)
            rows = session.scalars(stmt).all()
            return [_row_to_job(row) for row in rows], total

    def list_terminal_since(self, *, kind: str, since: datetime) -> list[JobRecord]:
        """Terminal Jobs of ``kind`` finished at or after ``since``.

        The rows omit log and result columns. Callers that need those load the Job.
        """
        with session_scope() as session:
            rows = session.execute(
                select(
                    JobRow.id,
                    JobRow.kind,
                    JobRow.status,
                    JobRow.input,
                    JobRow.trigger_kind,
                    JobRow.error_code,
                    JobRow.created_at,
                    JobRow.started_at,
                    JobRow.finished_at,
                ).where(
                    JobRow.kind == kind,
                    JobRow.status.in_(tuple(TERMINAL)),
                    JobRow.finished_at.is_not(None),
                    JobRow.finished_at >= since,
                )
            ).all()
        jobs: list[JobRecord] = []
        for row in rows:
            jobs.append(
                JobRecord(
                    id=row.id,
                    kind=row.kind,
                    status=row.status,  # type: ignore[arg-type]
                    input=row.input if isinstance(row.input, dict) else {},
                    result=None,
                    created_by=None,
                    celery_task_id=None,
                    error_code=row.error_code,
                    error_summary=None,
                    summary="",
                    trigger_kind=row.trigger_kind,
                    trigger_ref=None,
                    log_body="",
                    log_updated_at=None,
                    scheduled_for=None,
                    claimed_by=None,
                    locked_at=None,
                    created_at=row.created_at,
                    started_at=row.started_at,
                    finished_at=row.finished_at,
                )
            )
        return jobs

    def facets(
        self,
        *,
        since: datetime,
        kind: str | None = None,
        access_stamps: AbstractSet[str] | None = None,
    ) -> tuple[int, int, int, int, dict[str, int]]:
        with session_scope() as session:
            filters = []
            if kind is not None:
                filters.append(JobRow.kind == kind)
            stamp_clause = opaque_stamp_clause(JobRow.access_stamp, access_stamps)
            if stamp_clause is not None:
                filters.append(stamp_clause)

            def _count(extra_clauses: list[Any]) -> int:
                stmt = select(func.count()).select_from(JobRow).where(*filters, *extra_clauses)
                return int(session.execute(stmt).scalar_one())

            queued = _count([JobRow.status == "queued"])
            running = _count([JobRow.status == "running"])
            succeeded_24h = _count(
                [
                    JobRow.status == "succeeded",
                    JobRow.finished_at.is_not(None),
                    JobRow.finished_at >= since,
                ]
            )
            failed_24h = _count(
                [
                    JobRow.status == "failed",
                    JobRow.finished_at.is_not(None),
                    JobRow.finished_at >= since,
                ]
            )
            kind_rows = session.execute(
                select(JobRow.kind, func.count())
                .where(
                    *filters,
                    (
                        JobRow.status.in_(("queued", "running"))
                        | (
                            JobRow.status.in_(("succeeded", "failed"))
                            & JobRow.finished_at.is_not(None)
                            & (JobRow.finished_at >= since)
                        )
                    ),
                )
                .group_by(JobRow.kind)
            ).all()
            by_kind = {str(k): int(c) for k, c in kind_rows}
            return queued, running, succeeded_24h, failed_24h, by_kind

    def recent_by_trigger_refs(
        self,
        *,
        trigger_kind: str,
        trigger_refs: Sequence[str],
        per_ref: int,
    ) -> dict[str, list[JobRecord]]:
        """Newest-first Jobs per trigger_ref, at most ``per_ref`` each (one query)."""
        grouped: dict[str, list[JobRecord]] = {ref: [] for ref in trigger_refs}
        if not grouped:
            return grouped
        rank = (
            func.row_number()
            .over(
                partition_by=JobRow.trigger_ref,
                order_by=(JobRow.created_at.desc(), JobRow.id.desc()),
            )
            .label("rn")
        )
        ranked = (
            select(JobRow.id.label("job_id"), rank)
            .where(
                JobRow.trigger_kind == trigger_kind,
                JobRow.trigger_ref.in_(list(grouped)),
            )
            .subquery()
        )
        stmt = (
            select(JobRow)
            .join(ranked, ranked.c.job_id == JobRow.id)
            .where(ranked.c.rn <= per_ref)
            .order_by(JobRow.created_at.desc(), JobRow.id.desc())
        )
        with session_scope() as session:
            for row in session.scalars(stmt).all():
                grouped[row.trigger_ref].append(_row_to_job(row))  # type: ignore[index]
        return grouped

    def claim_queued(
        self,
        job_id: str,
        *,
        celery_task_id: str | None = None,
        claimed_by: str | None = None,
    ) -> JobRecord | None:
        """CAS queued→running. Returns the running record only when this caller claimed it."""
        with session_scope() as session:
            now = utc_now()
            values: dict[str, Any] = {
                "status": "running",
                "started_at": now,
                "locked_at": now,
            }
            if celery_task_id:
                values["celery_task_id"] = celery_task_id
            if claimed_by:
                values["claimed_by"] = claimed_by
            result = session.execute(
                update(JobRow)
                .where(JobRow.id == job_id, JobRow.status == "queued")
                .values(**values)
            )
            session.flush()
            if result.rowcount == 0:  # type: ignore[attr-defined]
                return None
            row = session.get(JobRow, job_id)
            return _row_to_job(row) if row else None

    def touch_occupancy(self, claimed_by: str) -> int:
        with session_scope() as session:
            now = utc_now()
            result = session.execute(
                update(JobRow)
                .where(JobRow.status == "running", JobRow.claimed_by == claimed_by)
                .values(locked_at=now)
            )
            return int(result.rowcount or 0)  # type: ignore[attr-defined]

    def set_celery_task_id(
        self, job_id: str, celery_task_id: str
    ) -> JobRecord | None:
        with session_scope() as session:
            result = session.execute(
                update(JobRow)
                .where(JobRow.id == job_id)
                .values(celery_task_id=celery_task_id)
            )
            session.flush()
            if result.rowcount == 0:  # type: ignore[attr-defined]
                return None
            row = session.get(JobRow, job_id)
            return _row_to_job(row) if row else None

    def cas_terminal(
        self,
        job_id: str,
        *,
        to_status: JobStatus,
        from_statuses: Sequence[str],
        error_code: str | None = None,
        error_summary: str | None = None,
        result: dict[str, Any] | None = None,
        session: Session | None = None,
    ) -> JobRecord | None:
        if session is not None:
            return self._cas_terminal_on(
                session,
                job_id,
                to_status=to_status,
                from_statuses=from_statuses,
                error_code=error_code,
                error_summary=error_summary,
                result=result,
                isolate_errors=False,
            )
        with session_scope() as owned:
            return self._cas_terminal_on(
                owned,
                job_id,
                to_status=to_status,
                from_statuses=from_statuses,
                error_code=error_code,
                error_summary=error_summary,
                result=result,
                isolate_errors=True,
            )

    def _cas_terminal_on(
        self,
        session: Session,
        job_id: str,
        *,
        to_status: JobStatus,
        from_statuses: Sequence[str],
        error_code: str | None,
        error_summary: str | None,
        result: dict[str, Any] | None,
        isolate_errors: bool,
    ) -> JobRecord | None:
        now = utc_now()
        values: dict[str, Any] = {
            "status": to_status,
            "finished_at": now,
        }
        if to_status == "failed":
            values["error_code"] = error_code
            values["error_summary"] = error_summary
        if to_status == "succeeded":
            values["result"] = dict(result) if result is not None else None
        result_proxy = session.execute(
            update(JobRow)
            .where(JobRow.id == job_id, JobRow.status.in_(list(from_statuses)))
            .values(**values)
        )
        session.flush()
        changed = int(result_proxy.rowcount or 0) > 0
        row = session.get(JobRow, job_id)
        if row is None:
            return None
        # Reload even when this UPDATE matched nothing, so a concurrent
        # terminalization already in the identity map is visible.
        session.refresh(row)
        record = _row_to_job(row)
        if changed and record.status == to_status:
            _dispatch_terminal_observers(
                record, session, isolate_errors=isolate_errors
            )
        if record.status in TERMINAL:
            _invoke_admission_terminal_hook(record, session)
        return record


def _row_to_job(row: object) -> JobRecord:
    assert isinstance(row, JobRow)
    return JobRecord(
        id=row.id,
        kind=row.kind,
        status=row.status,  # type: ignore[arg-type]
        input=dict(row.input),
        result=dict(row.result) if row.result is not None else None,
        created_by=row.created_by,
        celery_task_id=row.celery_task_id,
        error_code=row.error_code,
        error_summary=row.error_summary,
        summary=row.summary or "",
        trigger_kind=row.trigger_kind,
        trigger_ref=row.trigger_ref,
        log_body=row.log_body or "",
        log_updated_at=row.log_updated_at,
        scheduled_for=getattr(row, "scheduled_for", None),
        is_delayed_recovery=row.is_delayed_recovery,
        running_timeout_sec=getattr(row, "running_timeout_sec", None),
        claimed_by=getattr(row, "claimed_by", None),
        locked_at=getattr(row, "locked_at", None),
        created_at=row.created_at,
        started_at=row.started_at,
        finished_at=row.finished_at,
        dispatched_at=getattr(row, "dispatched_at", None),
        access_stamp=row.access_stamp,
    )


_memory_singleton: MemoryJobStore | None = None
_memory_lock = threading.Lock()


@lru_cache
def get_job_store() -> MemoryJobStore | SqlJobStore:
    settings = get_settings()
    if settings.store_backend == "memory":
        global _memory_singleton
        with _memory_lock:
            if _memory_singleton is None:
                _memory_singleton = MemoryJobStore()
            return _memory_singleton
    return SqlJobStore()


def reset_job_store() -> None:
    global _memory_singleton
    with _memory_lock:
        _memory_singleton = None
    get_job_store.cache_clear()


def new_job_id() -> str:
    return f"job_{uuid.uuid4().hex[:12]}"


def format_job_log_line(*, level: str, message: str, at: datetime | None = None) -> str:
    ts = format_instant(at or utc_now())
    return f"{ts} {level.upper()} {message}"


def stamp_visible(stamp: str | None, access_stamps: AbstractSet[str] | None) -> bool:
    """None skips the predicate. A null stamp stays visible. An empty set hides stamps."""
    if access_stamps is None or stamp is None:
        return True
    return stamp in access_stamps


def _job_if_visible(
    row: JobRow | None, access_stamps: AbstractSet[str] | None
) -> JobRecord | None:
    if row is None:
        return None
    record = _row_to_job(row)
    if not stamp_visible(record.access_stamp, access_stamps):
        return None
    return record


def job_ids_with_status(status: str | None):
    """SQL membership query for domain records paired with an existing Job."""
    stmt = select(JobRow.id)
    return stmt if status is None else stmt.where(JobRow.status == status)


def opaque_stamp_clause(column: Any, access_stamps: AbstractSet[str] | None) -> Any:
    """None skips the predicate. An empty set keeps only null stamps."""
    if access_stamps is None:
        return None
    if not access_stamps:
        return column.is_(None)
    return or_(column.is_(None), column.in_(tuple(access_stamps)))


def _visible_stamps(
    records: list[JobRecord], access_stamps: AbstractSet[str] | None
) -> list[JobRecord]:
    return [
        record
        for record in records
        if stamp_visible(record.access_stamp, access_stamps)
    ]


def create_queued_job(
    *,
    kind: str,
    input: dict[str, Any],
    created_by: str | None = None,
    summary: str = "",
    trigger_kind: str | None = None,
    trigger_ref: str | None = None,
    log_body: str = "",
    scheduled_for: datetime | None = None,
    is_delayed_recovery: bool = False,
    running_timeout_sec: int | None = None,
    session: Session | None = None,
    created_at: datetime | None = None,
    access_stamp: str | None = None,
    job_id: str | None = None,
) -> JobRecord:
    now = created_at or utc_now()
    record = JobRecord(
        id=job_id or new_job_id(),
        kind=kind,
        status="queued",
        input=dict(input),
        result=None,
        created_by=created_by,
        celery_task_id=None,
        error_code=None,
        error_summary=None,
        summary=summary,
        trigger_kind=trigger_kind,
        trigger_ref=trigger_ref,
        log_body=log_body,
        log_updated_at=now if log_body else None,
        scheduled_for=scheduled_for,
        is_delayed_recovery=is_delayed_recovery,
        running_timeout_sec=running_timeout_sec,
        claimed_by=None,
        locked_at=None,
        created_at=now,
        started_at=None,
        finished_at=None,
        access_stamp=access_stamp,
    )
    return get_job_store().create(record, session=session)


def append_job_log(
    job_id: str,
    *,
    level: str,
    message: str,
) -> JobRecord | None:
    """Append one line to Job.log_body. Returns None if Job missing."""
    now = utc_now()
    line = format_job_log_line(level=level, message=message, at=now)
    return get_job_store().append_log(job_id, line, now)


def occupancy_worker_id(hostname: str | None) -> str:
    """Non-empty worker identity shared by claim and occupancy renew."""
    text = str(hostname).strip() if hostname else ""
    return text or UNKNOWN_WORKER_ID


def claim_queued(
    job_id: str,
    *,
    celery_task_id: str | None = None,
    claimed_by: str | None = None,
) -> JobRecord | None:
    """CAS queued → running. Returns the running record only when this caller claimed it."""
    return get_job_store().claim_queued(
        job_id, celery_task_id=celery_task_id, claimed_by=claimed_by
    )


CLAIMED_ENV = "REFRAQ_JOB_ALREADY_CLAIMED"


def current_worker_id() -> str:
    """Celery hostname for occupancy, or the unknown-worker sentinel outside a task."""
    from celery import current_task

    request = getattr(current_task, "request", None)
    hostname = getattr(request, "hostname", None) if request is not None else None
    return occupancy_worker_id(hostname if isinstance(hostname, str) else None)


def claim_for_execution(
    job_id: str,
    *,
    celery_task_id: str | None = None,
    claimed_by: str | None = None,
) -> JobRecord | None:
    """Claim, or adopt a claim the supervisor already took in this Job's parent."""
    if os.environ.get(CLAIMED_ENV) == "1":
        record = get_job_store().get(job_id)
        if record is None or record.status != "running":
            return None
        return record
    return claim_queued(
        job_id, celery_task_id=celery_task_id, claimed_by=claimed_by
    )


def set_celery_task_id(job_id: str, celery_task_id: str) -> JobRecord | None:
    """Patch only celery_task_id; does not rewrite status / claim fields."""
    return get_job_store().set_celery_task_id(job_id, celery_task_id)


def mark_failed(
    job_id: str,
    *,
    error_code: str,
    error_summary: str,
    from_statuses: Sequence[str] = _UNFINISHED,
    session: Session | None = None,
) -> JobRecord | None:
    """CAS to failed. Default from queued|running; reaper passes running-only."""
    return get_job_store().cas_terminal(
        job_id,
        to_status="failed",
        from_statuses=from_statuses,
        error_code=error_code,
        error_summary=error_summary,
        session=session,
    )


def mark_succeeded(
    job_id: str,
    *,
    result: dict[str, Any] | None = None,
    session: Session | None = None,
) -> JobRecord | None:
    """CAS running → succeeded. 0 rows returns current row (already terminal)."""
    return get_job_store().cas_terminal(
        job_id,
        to_status="succeeded",
        from_statuses=_RUNNING_ONLY,
        result=result,
        session=session,
    )


def mark_cancelled(
    job_id: str, *, session: Session | None = None
) -> JobRecord | None:
    """CAS queued|running → cancelled. 0 rows returns current (already terminal)."""
    return get_job_store().cas_terminal(
        job_id,
        to_status="cancelled",
        from_statuses=_UNFINISHED,
        session=session,
    )


def cancel_unfinished_for_schedule(schedule_id: str) -> list[JobRecord]:
    """Immediately cancel queued/running Jobs minted by this schedule."""
    store = get_job_store()
    cancelled: list[JobRecord] = []
    records, _ = store.list(trigger_kind="schedule", trigger_ref=schedule_id)
    for record in records:
        if record.status in TERMINAL:
            continue
        updated = mark_cancelled(record.id)
        if updated is not None and updated.status == "cancelled":
            cancelled.append(updated)
    return cancelled


def touch_occupancy(claimed_by: str) -> int:
    """Renew locked_at for all running Jobs claimed by this worker."""
    return get_job_store().touch_occupancy(claimed_by)


def _fail_worker_lost(
    records: Sequence[JobRecord],
    *,
    error_summary: str,
) -> int:
    """CAS running → failed JOB_WORKER_LOST for the given records."""
    reaped = 0
    for record in records:
        updated = mark_failed(
            record.id,
            error_code=ERROR_WORKER_LOST,
            error_summary=error_summary,
            from_statuses=_RUNNING_ONLY,
        )
        if (
            updated is not None
            and updated.status == "failed"
            and updated.error_code == ERROR_WORKER_LOST
        ):
            reaped += 1
    return reaped


def fail_leftover_occupancy(claimed_by: str) -> int:
    """Mark all running Jobs claimed by this worker as JOB_WORKER_LOST.

    Startup path: previous generation under the same identity is gone.
    No TTL filter — freshness must not keep a zombie alive for renew.
    """
    leftovers = [
        record
        for record in get_job_store().list(status="running")[0]
        if record.claimed_by == claimed_by
    ]
    return _fail_worker_lost(
        leftovers,
        error_summary="Worker lost: previous generation left running occupancy",
    )


def reap_stale_occupancy() -> int:
    """Mark running Jobs with stale occupancy as JOB_WORKER_LOST (Beat observer)."""
    lost_sec = reaper_lost_detection_sec()
    cutoff = utc_now() - timedelta(seconds=lost_sec)
    stale = [
        record
        for record in get_job_store().list(status="running")[0]
        if (record.locked_at or record.started_at or record.created_at) <= cutoff
    ]
    return _fail_worker_lost(
        stale,
        error_summary="Worker lost: occupancy declaration stale",
    )


def reap_running_timeouts() -> int:
    """Mark running Jobs past their minted Running Time Limit as JOB_RUNNING_TIMEOUT."""
    now = utc_now()
    store = get_job_store()
    reaped = 0
    for record in store.list(status="running")[0]:
        timeout = record.running_timeout_sec
        if timeout is None:
            continue
        started = record.started_at or record.created_at
        if started > now - timedelta(seconds=timeout):
            continue
        updated = mark_failed(
            record.id,
            error_code=ERROR_RUNNING_TIMEOUT,
            error_summary="Job exceeded running time limit",
            from_statuses=_RUNNING_ONLY,
        )
        if (
            updated is not None
            and updated.status == "failed"
            and updated.error_code == ERROR_RUNNING_TIMEOUT
        ):
            reaped += 1
    return reaped


def reap_stuck_running_jobs() -> int:
    """System reaper: occupancy lost then running timeout. Does not re-enqueue."""
    return reap_stale_occupancy() + reap_running_timeouts()
