"""Arbitrate the original HTTP answer and its independent replay in one commit."""

from __future__ import annotations

import asyncio
import copy
import logging
import threading
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timedelta
from typing import AsyncIterator, Iterator

import anyio
import psycopg
from sqlalchemy import delete, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from backend.channel import inbound_dedup as events
from backend.channel.inbound_dedup import Payload
from backend.channel.models import InboundResponseRow
from backend.core.config import get_settings
from backend.core.runtime import get_runtime_capacity
from backend.core.time import utc_now
from backend.jobs.store import get_job_store

logger = logging.getLogger(__name__)
_memory: dict[str, InboundResponseRow] = {}
_waiters: dict[str, tuple[asyncio.AbstractEventLoop, asyncio.Event]] = {}
_lock = threading.Lock()


def _now(session: Session | None) -> datetime:
    return (
        utc_now() if session is None else session.scalar(select(func.clock_timestamp()))
    )


@contextmanager
def prepare(session: Session | None, job_id: str, seconds: int) -> Iterator[None]:
    row = InboundResponseRow(
        job_id=job_id,
        closed=False,
        payload=None,
        deadline=_now(session) + timedelta(seconds=seconds),
    )
    if session is None:
        _memory[job_id] = row
    else:
        session.add(row)
    try:
        yield
    except BaseException:
        if session is None:
            _memory.pop(job_id, None)
        raise


def _locked(session: Session | None, job_id: str) -> InboundResponseRow | None:
    if session is None:
        return _memory.get(job_id)
    return session.get(InboundResponseRow, job_id, with_for_update=True)


def respond(job_id: str, payload: Payload) -> bool:
    """Only a running original Job can answer. Retries inherit data, never rights."""
    with events.transaction() as session:
        job = get_job_store().get(job_id, session=session, for_update=True)
        if job is None or job.trigger_kind != "inbound" or job.status != "running":
            return False
        row = _locked(session, job_id)
        if row is not None and row.payload is not None:
            return False
        event_id = job.input["request"].get("event_id")
        if event_id and job.trigger_ref:
            key = (job.input["channel_id"], job.trigger_ref, event_id)
            events.remember(session, key, job_id, payload)
        if row is None or row.closed or _now(session) >= row.deadline:
            return False
        row.payload = copy.deepcopy(payload)
        if session is not None:
            session.execute(
                text("SELECT pg_notify('refraq_inbound', :id)"), {"id": job_id}
            )
    if session is None:
        _wake(job_id)
    return True


def _read(job_id: str, close: bool = False) -> tuple[Payload | None, float]:
    with events.transaction() as session:
        row = _locked(session, job_id)
        if row is None:
            return None, 0
        if row.payload is not None:
            return row.payload, 0
        remaining = (row.deadline - _now(session)).total_seconds()
        if close or remaining <= 0:
            row.closed = True
        return None, 0 if row.closed else remaining


def _wake(job_id: str | None = None) -> None:
    with _lock:
        targets = list(_waiters.values()) if job_id is None else [_waiters.get(job_id)]
        for target in targets:
            if target:
                loop, event = target
                if not loop.is_closed():
                    loop.call_soon_threadsafe(event.set)


async def wait(job_id: str) -> Payload | None:
    loop = asyncio.get_running_loop()
    wake = asyncio.Event()
    with _lock:
        _waiters[job_id] = (loop, wake)
    try:
        while True:
            wake.clear()
            payload, remaining = await anyio.to_thread.run_sync(_read, job_id)
            if remaining <= 0:
                return payload
            try:
                await asyncio.wait_for(wake.wait(), remaining)
            except TimeoutError:
                # The database clock and the locked row decide even if a wake was lost.
                payload, _ = await anyio.to_thread.run_sync(_read, job_id, True)
                return payload
    except BaseException:
        with anyio.CancelScope(shield=True):
            try:
                await anyio.to_thread.run_sync(_read, job_id, True)
            except Exception:
                logger.exception("Cannot close inbound wait for %s", job_id)
        raise
    finally:
        with _lock:
            _waiters.pop(job_id, None)


async def _listen(url: str) -> None:
    dsn = (
        make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)
    )
    delay = 1
    while True:
        try:
            async with await psycopg.AsyncConnection.connect(
                dsn,
                autocommit=True,
                connect_timeout=int(get_runtime_capacity().connect_timeout_sec),
            ) as connection:
                await connection.execute("LISTEN refraq_inbound")
                _wake()
                delay = 1
                async for message in connection.notifies():
                    _wake(message.payload)
        except psycopg.Error:
            logger.warning("Inbound notification connection lost; reconnecting")
            await asyncio.sleep(delay)
            delay = min(30, delay * 2)


@asynccontextmanager
async def listening() -> AsyncIterator[None]:
    settings = get_settings()
    if settings.store_backend == "memory":
        yield
        return
    assert settings.database_url
    async with asyncio.TaskGroup() as listeners:
        task = listeners.create_task(_listen(settings.database_url))
        try:
            yield
        finally:
            task.cancel()


def purge_responses(now: datetime) -> None:
    # Keep a short margin for the last read. Replay has its own retention window.
    cutoff = now - timedelta(seconds=120)
    with events.transaction() as session:
        if session is None:
            for key in [k for k, v in _memory.items() if v.deadline <= cutoff]:
                del _memory[key]
        else:
            session.execute(
                delete(InboundResponseRow).where(InboundResponseRow.deadline <= cutoff)
            )
