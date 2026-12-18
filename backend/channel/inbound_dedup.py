"""Event ownership and replay. Only the owning Job determines liveness."""

from __future__ import annotations

import copy
import threading
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Iterator, Literal

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from backend.channel.models import InboundDedupHitRow, InboundDedupRow
from backend.core.config import get_settings
from backend.core.db import session_scope
from backend.jobs.store import TERMINAL, get_job_store

EventKey = tuple[str, str, str]
Payload = dict[str, Any]
_memory_lock = threading.RLock()
_events: dict[EventKey, InboundDedupRow] = {}
_hits: dict[str, int] = {}


@contextmanager
def transaction() -> Iterator[Session | None]:
    """Share one transaction across admission, or across delivery and replay."""
    if get_settings().store_backend == "memory":
        with _memory_lock:
            yield None
    else:
        with session_scope() as session:
            yield session


def _event(session: Session | None, key: EventKey) -> InboundDedupRow | None:
    if session is None:
        return _events.get(key)
    return session.get(InboundDedupRow, key, with_for_update=True)


def duplicate(
    session: Session | None, key: EventKey, at: datetime
) -> Payload | Literal["in_flight"] | None:
    row = _event(session, key)
    if row is None or row.expires_at <= at:
        return None
    if row.state == "answered":
        if session is None:
            _hits[key[0]] = _hits.get(key[0], 0) + 1
        else:
            session.execute(
                insert(InboundDedupHitRow)
                .values(
                    channel_id=key[0],
                    hit_count=1,
                )
                .on_conflict_do_update(
                    index_elements=["channel_id"],
                    set_={"hit_count": InboundDedupHitRow.hit_count + 1},
                )
            )
        return {
            "status": row.status_code,
            "headers": dict(row.headers),
            "body": copy.deepcopy(row.body),
        }
    if row.job_id is None:
        # Legacy reservations have no provable owner. Respect the original window.
        return "in_flight"
    owner = get_job_store().get(row.job_id, session=session)
    return "in_flight" if owner is not None and owner.status not in TERMINAL else None


@contextmanager
def prepare_owner(
    session: Session | None,
    key: EventKey,
    job_id: str,
    received: datetime,
    expires: datetime,
    immediate: Payload | None,
) -> Iterator[None]:
    row = InboundDedupRow(
        channel_id=key[0],
        path=key[1],
        event_id=key[2],
        job_id=job_id,
        received_at=received,
        expires_at=expires,
        state="in_flight",
        headers={},
        body=None,
        status_code=None,
    )
    if immediate is not None:
        _answer(row, immediate)
    if session is not None:
        session.merge(row)
        yield
        return

    previous = _events.get(key)
    _events[key] = row
    try:
        yield
    except BaseException:
        if previous is None:
            _events.pop(key, None)
        else:
            _events[key] = previous
        raise


def _answer(row: InboundDedupRow, payload: Payload) -> None:
    row.status_code = payload["status"]
    row.headers = dict(payload["headers"])
    row.body = copy.deepcopy(payload["body"])
    row.state = "answered"


def remember(
    session: Session | None, key: EventKey, job_id: str, payload: Payload
) -> None:
    row = _event(session, key)
    if row is not None and row.job_id == job_id and row.state != "answered":
        _answer(row, payload)


def delete_expired(now: datetime) -> int:
    with transaction() as session:
        if session is None:
            expired = [k for k, v in _events.items() if v.expires_at <= now]
            for k in expired:
                del _events[k]
            return len(expired)
        return int(
            session.execute(
                delete(InboundDedupRow).where(InboundDedupRow.expires_at <= now)
            ).rowcount
        )


def hit_count(channel_id: str) -> int:
    with transaction() as session:
        if session is None:
            return _hits.get(channel_id, 0)
        return int(
            session.scalar(
                select(InboundDedupHitRow.hit_count).where(
                    InboundDedupHitRow.channel_id == channel_id
                )
            )
            or 0
        )
