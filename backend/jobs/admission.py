"""Platform Job admission: concurrency budgeting, interactive reserve, and handoff."""

from __future__ import annotations

import hashlib
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import NamedTuple

from sqlalchemy import event, select, text
from sqlalchemy.orm import Session

from backend.core.config import get_settings
from backend.core.db import session_scope
from backend.core.time import ensure_aware_utc, utc_now
from backend.jobs.models import JobRow
from backend.jobs.store import (
    JobRecord,
    _row_to_job,
    get_job_store,
    register_admission_terminal_hook,
)

__all__ = [
    "AdmissionTicket",
    "admit_job",
    "is_admission_managed",
    "register_admission_kind",
    "sweep_admitted_jobs",
]

logger = logging.getLogger(__name__)

HANDOFF_GRACE_SECONDS = 30


class AdmissionTicket(NamedTuple):
    """Pure classification of one queued/running Job for admission control."""

    budget_key: str | None
    priority: int = 10
    is_bulk: bool = False
    max_slots: int = 0
    interactive_reserve: int = 0


ClassifierFn = Callable[[JobRecord], AdmissionTicket]
DeliverFn = Callable[[str], object]


@dataclass(frozen=True, slots=True)
class _KindRegistration:
    classify: ClassifierFn
    deliver: DeliverFn
    replenish_on_terminal: bool


_registry_lock = threading.Lock()
_registry: dict[str, _KindRegistration] = {}
_memory_admission_lock = threading.Lock()


def register_admission_kind(
    kind: str,
    *,
    classify: ClassifierFn,
    deliver: DeliverFn,
    replenish_on_terminal: bool = True,
) -> None:
    """Register admission classification and post-commit delivery for a Job kind."""
    with _registry_lock:
        _registry[kind] = _KindRegistration(classify, deliver, replenish_on_terminal)


def is_admission_managed(kind: str) -> bool:
    """Return True when ``kind`` has registered admission control."""
    with _registry_lock:
        return kind in _registry


def _get_registration(kind: str) -> _KindRegistration | None:
    with _registry_lock:
        return _registry.get(kind)


def _advisory_lock_key(name: str) -> int:
    digest = hashlib.blake2b(name.encode(), digest_size=8).digest()
    return int.from_bytes(digest, "big", signed=True)


def _acquire_xact_lock(session: Session, name: str) -> None:
    bind = session.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        session.execute(
            text("SELECT pg_advisory_xact_lock(:key)"),
            {"key": _advisory_lock_key(name)},
        )


def _clamped_reserve(max_slots: int, interactive_reserve: int) -> int:
    if max_slots <= 1:
        return 0
    return max(0, min(max_slots - 1, interactive_reserve))


def _can_admit(ticket: AdmissionTicket, occupied: int) -> bool:
    if ticket.max_slots <= 0:
        return True
    reserve = _clamped_reserve(ticket.max_slots, ticket.interactive_reserve)
    limit = ticket.max_slots - reserve if ticket.is_bulk else ticket.max_slots
    return occupied < limit


def _deliver_batch(deliver: DeliverFn, job_ids: list[str]) -> None:
    for jid in job_ids:
        try:
            deliver(jid)
        except Exception:
            logger.exception("admission delivery failed for job %s", jid)


def admit_job(job_id: str) -> bool:
    """Attempt to admit a queued Job for broker delivery.

    Returns True when the Job was handed off (or is exempt), False when it
    remains parked ``queued`` due to concurrency limits or non-queued state.
    """
    store = get_job_store()
    record = store.get(job_id)
    if record is None or record.status != "queued":
        return False
    reg = _get_registration(record.kind)
    if reg is None:
        return False
    ticket = reg.classify(record)
    if ticket.budget_key is None:
        return True

    if get_settings().store_backend == "memory":
        return _admit_memory(job_id, reg)
    return _admit_sql(job_id, record.kind, reg, ticket)


def _admit_memory(
    job_id: str,
    reg: _KindRegistration,
) -> bool:
    store = get_job_store()
    deliver_now = False
    with _memory_admission_lock:
        record = store.get(job_id)
        if record is None or record.status != "queued" or record.dispatched_at is not None:
            return False
        ticket = reg.classify(record)
        now = utc_now()
        if ticket.max_slots <= 0:
            record.dispatched_at = now
            deliver_now = True
        else:
            occupied = 0
            for item in store.list(kind=record.kind)[0]:
                if item.status not in ("queued", "running"):
                    continue
                item_ticket = reg.classify(item)
                if item_ticket.budget_key != ticket.budget_key:
                    continue
                if item.status == "running" or (
                    item.status == "queued" and item.dispatched_at is not None
                ):
                    occupied += 1
            if _can_admit(ticket, occupied):
                record.dispatched_at = now
                deliver_now = True
    if deliver_now:
        reg.deliver(job_id)
        return True
    return False


def _admit_sql(
    job_id: str,
    kind: str,
    reg: _KindRegistration,
    initial_ticket: AdmissionTicket,
) -> bool:
    assert initial_ticket.budget_key is not None
    lock_name = f"job_admission:{kind}:{initial_ticket.budget_key}"
    deliver_now = False
    with session_scope() as session:
        _acquire_xact_lock(session, lock_name)
        row = session.get(JobRow, job_id)
        if row is None or row.status != "queued" or row.dispatched_at is not None:
            return False
        record = _row_to_job(row)
        ticket = reg.classify(record)
        now = utc_now()
        if ticket.max_slots <= 0:
            row.dispatched_at = now
            session.flush()
            deliver_now = True
        else:
            active_rows = session.scalars(
                select(JobRow).where(
                    JobRow.kind == kind,
                    JobRow.status.in_(("queued", "running")),
                )
            ).all()
            occupied = 0
            for active in active_rows:
                active_ticket = reg.classify(_row_to_job(active))
                if active_ticket.budget_key != ticket.budget_key:
                    continue
                if active.status == "running" or (
                    active.status == "queued" and active.dispatched_at is not None
                ):
                    occupied += 1
            if _can_admit(ticket, occupied):
                row.dispatched_at = now
                session.flush()
                deliver_now = True
    if deliver_now:
        reg.deliver(job_id)
        return True
    return False


def sweep_admitted_jobs() -> int:
    """Promote parked jobs into free slots and redeliver stale handoffs."""
    with _registry_lock:
        kinds = list(_registry.items())
    total = 0
    for kind, reg in kinds:
        total += _replenish_kind(kind, reg)
    return total


def _replenish_kind(kind: str, reg: _KindRegistration) -> int:
    if get_settings().store_backend == "memory":
        return _replenish_memory(kind, reg)
    return _replenish_sql(kind, reg)


def _replenish_memory(kind: str, reg: _KindRegistration) -> int:
    store = get_job_store()
    to_deliver: list[str] = []
    now = utc_now()
    stale_cutoff = now - timedelta(seconds=HANDOFF_GRACE_SECONDS)
    with _memory_admission_lock:
        active = [
            item
            for item in store.list(kind=kind)[0]
            if item.status in ("queued", "running")
        ]
        by_budget: dict[str, list[tuple[JobRecord, AdmissionTicket]]] = {}
        for item in active:
            ticket = reg.classify(item)
            if ticket.budget_key is None:
                continue
            by_budget.setdefault(ticket.budget_key, []).append((item, ticket))

        for items in by_budget.values():
            occupied = 0
            parked: list[tuple[JobRecord, AdmissionTicket]] = []
            for item, ticket in items:
                if item.status == "running":
                    occupied += 1
                elif item.status == "queued" and item.dispatched_at is not None:
                    occupied += 1
                    if ensure_aware_utc(item.dispatched_at) < stale_cutoff:
                        item.dispatched_at = now
                        to_deliver.append(item.id)
                elif item.status == "queued":
                    parked.append((item, ticket))
            parked.sort(key=lambda pair: (pair[1].priority, pair[0].created_at, pair[0].id))
            for item, ticket in parked:
                if _can_admit(ticket, occupied):
                    item.dispatched_at = now
                    occupied += 1
                    to_deliver.append(item.id)
    if to_deliver:
        _deliver_batch(reg.deliver, to_deliver)
    return len(to_deliver)


def _replenish_sql(kind: str, reg: _KindRegistration) -> int:
    to_deliver: list[str] = []
    now = utc_now()
    stale_cutoff = now - timedelta(seconds=HANDOFF_GRACE_SECONDS)
    with session_scope() as session:
        # Collect budget keys first, then lock each deterministically.
        active_rows = session.scalars(
            select(JobRow).where(
                JobRow.kind == kind,
                JobRow.status.in_(("queued", "running")),
            )
        ).all()
        budget_keys = sorted(
            {
                t.budget_key
                for row in active_rows
                if (t := reg.classify(_row_to_job(row))).budget_key is not None
            }
        )
        for bkey in budget_keys:
            _acquire_xact_lock(session, f"job_admission:{kind}:{bkey}")
        if budget_keys:
            # Discard pre-lock ORM state. Admission may have just claimed delivery.
            active_rows = session.scalars(
                select(JobRow).execution_options(populate_existing=True).where(
                    JobRow.kind == kind,
                    JobRow.status.in_(("queued", "running")),
                )
            ).all()

        by_budget: dict[str, list[tuple[JobRow, AdmissionTicket]]] = {}
        for row in active_rows:
            ticket = reg.classify(_row_to_job(row))
            if ticket.budget_key not in budget_keys:
                continue
            by_budget.setdefault(ticket.budget_key, []).append((row, ticket))

        for items in by_budget.values():
            occupied = 0
            parked: list[tuple[JobRow, AdmissionTicket]] = []
            for row, ticket in items:
                if row.status == "running":
                    occupied += 1
                elif row.status == "queued" and row.dispatched_at is not None:
                    occupied += 1
                    if ensure_aware_utc(row.dispatched_at) < stale_cutoff:
                        row.dispatched_at = now
                        to_deliver.append(row.id)
                elif row.status == "queued":
                    parked.append((row, ticket))
            parked.sort(key=lambda pair: (pair[1].priority, pair[0].created_at, pair[0].id))
            for row, ticket in parked:
                if _can_admit(ticket, occupied):
                    row.dispatched_at = now
                    occupied += 1
                    to_deliver.append(row.id)
        if to_deliver:
            session.flush()

    if to_deliver:
        _deliver_batch(reg.deliver, to_deliver)
    return len(to_deliver)


def _on_job_terminal(record: JobRecord, session: Session | None) -> None:
    reg = _get_registration(record.kind)
    if reg is None or not reg.replenish_on_terminal:
        return
    ticket = reg.classify(record)
    if ticket.budget_key is None:
        return

    def _wake(_sess: Session | None = None) -> None:
        try:
            _replenish_kind(record.kind, reg)
        except Exception:
            logger.exception("post-terminal admission replenish failed for %s", record.kind)

    if session is None:
        _wake()
        return
    event.listen(session, "after_commit", _wake, once=True)


register_admission_terminal_hook(_on_job_terminal)
