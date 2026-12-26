"""Atomic query submission, Job admission and file reservations."""

from __future__ import annotations

import errno
import hashlib
import logging
import re
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from backend.admin.principal import Principal
from backend.core.config import get_settings
from backend.core.db import session_scope
from backend.core.errors import AppError
from backend.core.request_id import get_request_id
from backend.core.secrets import encrypt_secret
from backend.core.time import utc_now
from backend.entity.errors import EntityRequestInvalid
from backend.entity.jobs import dispatch_entity_job
from backend.entity.kinds import KIND_LARGE_QUERY
from backend.entity.large_queries.models import LargeQuery
from backend.entity.parameters import (
    large_query_retention,
    large_query_storage_bytes,
    large_query_timeout_sec,
)
from backend.jobs.admission import AdmissionTicket, admit_job, register_admission_kind
from backend.jobs.store import (
    TERMINAL,
    JobRecord,
    create_queued_job,
    get_job_store,
    mark_succeeded,
)

logger = logging.getLogger(__name__)
QUERY_ID = re.compile(r"eq_[0-9a-f]{32}")
_memory_lock = threading.RLock()


class QueryUnavailable(AppError):
    code = "ENTITY_LARGE_QUERY_NOT_FOUND"
    http_status = 404

    def _default_message(self) -> str:
        return "Query or result is unavailable"


class QueryCapacity(AppError):
    code = "ENTITY_LARGE_QUERY_LIMIT_EXCEEDED"
    http_status = 429


def _deliver(job_id: str) -> None:
    job = get_job_store().get(job_id)
    if job and job.status == "queued":
        dispatch_entity_job(job)


register_admission_kind(
    KIND_LARGE_QUERY,
    classify=lambda _: AdmissionTicket(
        budget_key=KIND_LARGE_QUERY, max_slots=get_settings().entity_large_query_slots
    ),
    deliver=_deliver,
)


@lru_cache(maxsize=1)
def _memory_engine(store):
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    LargeQuery.__table__.create(engine)
    return engine


@contextmanager
def transaction(*, serialize: bool = False) -> Iterator[Session]:
    if get_settings().store_backend == "memory":
        with (
            _memory_lock,
            Session(_memory_engine(get_job_store()), expire_on_commit=False) as session,
        ):
            with session.begin():
                yield session
        return
    with session_scope() as session:
        session.expire_on_commit = False
        if serialize:
            session.execute(
                text("SELECT pg_advisory_xact_lock(hashtext('entity_large_queries'))")
            )
        yield session


def lookup(query_id: str) -> LargeQuery:
    if not QUERY_ID.fullmatch(query_id):
        raise QueryUnavailable()
    with transaction() as session:
        row = session.get(LargeQuery, query_id)
        if row is None:
            raise QueryUnavailable()
        return row


def owned_by(row: LargeQuery, principal: Principal) -> bool:
    return (
        row.user_id == principal.user_id
        and row.client_id == principal.client_id
        and (row.client_id is not None or row.token_id == principal.actor_token_id)
    )


def enqueue(
    principal: Principal,
    sql: str,
    entities: list[str],
    access_hash: str,
    request_key: str | None,
) -> tuple[LargeQuery, JobRecord]:
    if not principal.actor_token_id:
        raise QueryUnavailable()
    if request_key is not None and (not request_key.strip() or len(request_key) > 128):
        raise EntityRequestInvalid("request_key must contain 1 to 128 characters")
    digest = hashlib.sha256(sql.encode()).hexdigest()
    request_hash = (
        hashlib.sha256(request_key.encode()).hexdigest() if request_key else None
    )
    timeout = large_query_timeout_sec()
    jobs = get_job_store()
    with transaction(serialize=True) as session:
        user_rows = select(LargeQuery).where(LargeQuery.user_id == principal.user_id)
        if request_hash:
            existing = session.scalar(
                user_rows.where(LargeQuery.request_hash == request_hash)
            )
            if existing:
                if not owned_by(existing, principal) or existing.sql_hash != digest:
                    raise EntityRequestInvalid("request_key already used")
                previous = jobs.get(existing.job_id, session=session)
                if not previous:
                    raise QueryUnavailable()
                return existing, previous
        active = 0
        for item in session.scalars(user_rows.where(LargeQuery.expires_at.is_(None))):
            current = jobs.get(item.job_id, session=session)
            if current and current.status not in TERMINAL:
                active += 1
        if active >= get_settings().entity_large_query_user_slots:
            raise QueryCapacity("User already has an active large query")
        query_id = "eq_" + uuid.uuid4().hex
        ciphertext = encrypt_secret(sql)
        job = create_queued_job(
            kind=KIND_LARGE_QUERY,
            input={"query_id": query_id},
            created_by=principal.user_id,
            trigger_kind="user",
            trigger_ref=principal.user_id,
            summary="Large Entity SQL query",
            running_timeout_sec=timeout,
            session=session,
        )
        row = LargeQuery(
            id=query_id,
            job_id=job.id,
            user_id=principal.user_id,
            token_id=principal.actor_token_id,
            client_id=principal.client_id,
            request_id=get_request_id(),
            request_hash=request_hash,
            sql_hash=digest,
            encrypted_sql=ciphertext,
            entities=entities,
            access_hash=access_hash,
            created_at=job.created_at,
        )
        session.add(row)
    try:
        admit_job(job.id)
    except Exception:
        logger.warning("Query delivery pending admission sweep job=%s", job.id)
    return row, job


def reserve(query_id: str) -> int:
    """Reserve a hard upper bound before writing. Concurrent writers cannot overbook."""
    total, maximum = large_query_storage_bytes()
    with transaction(serialize=True) as session:
        row = session.get(LargeQuery, query_id, with_for_update=True)
        if not row or row.expires_at or row.reserved_bytes:
            raise QueryUnavailable()
        used = session.scalar(select(func.sum(LargeQuery.reserved_bytes))) or 0
        available = min(maximum, total - used)
        if available <= 0:
            raise QueryCapacity("Entity result storage is full")
        row.reserved_bytes = available
        return available


def publish(query_id: str, manifest: dict[str, Any]) -> None:
    lifetime = large_query_retention()
    with transaction() as session:
        row = session.get(LargeQuery, query_id, with_for_update=True)
        if not row or row.expires_at or manifest["size_bytes"] > row.reserved_bytes:
            raise QueryUnavailable()
        job = mark_succeeded(row.job_id, session=session)
        if not job or job.status != "succeeded":
            raise QueryUnavailable()
        row.reserved_bytes = manifest["size_bytes"]
        row.manifest = manifest
        row.encrypted_sql = None
        row.expires_at = utc_now() + lifetime


def result_path(row: LargeQuery) -> Path:
    if not QUERY_ID.fullmatch(row.id):
        raise QueryUnavailable()
    return (
        get_settings().entity_results_dir
        / row.created_at.date().isoformat()
        / row.id
        / "result.parquet"
    )


def purge_results() -> int:
    """Reclaim incomplete writes, including children killed before their finally block."""
    now = utc_now()
    with transaction() as session:
        candidates = session.execute(
            select(LargeQuery.id, LargeQuery.job_id).where(
                LargeQuery.expires_at.is_(None)
                | ((LargeQuery.expires_at <= now) & (LargeQuery.reserved_bytes > 0))
                | (LargeQuery.expires_at <= now - timedelta(days=1))
            )
        ).all()
    jobs = get_job_store().get_many([job_id for _, job_id in candidates])
    removed = 0
    for query_id, job_id in candidates:
        job = jobs.get(job_id)
        if job and job.status not in TERMINAL:
            continue
        with transaction() as session:
            row = session.get(LargeQuery, query_id, with_for_update=True)
            if not row or (row.expires_at and row.expires_at > now):
                continue
            path = result_path(row)
            try:
                path.unlink(missing_ok=True)
                path.with_suffix(".part").unlink(missing_ok=True)
                if path.parent.exists():
                    path.parent.rmdir()
            except OSError:
                logger.warning("Result cleanup deferred job=%s", job_id)
                continue
            row.encrypted_sql = row.manifest = None
            row.reserved_bytes = 0
            row.expires_at = row.expires_at or now
            if row.expires_at <= now - timedelta(days=1):
                session.delete(row)
            removed += 1
    return removed + _purge_orphans(now)


def _purge_orphans(now: datetime) -> int:
    """Recover files after a metadata restore. Only remove recognized old artifacts."""
    root = get_settings().entity_results_dir
    if not root.is_dir():
        return 0
    cutoff = (now - timedelta(days=1)).timestamp()
    removed = 0
    for day in root.iterdir():
        if (
            not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day.name)
            or day.is_symlink()
            or not day.is_dir()
        ):
            continue
        for folder in day.iterdir():
            if (
                not QUERY_ID.fullmatch(folder.name)
                or folder.is_symlink()
                or not folder.is_dir()
            ):
                continue
            try:
                if folder.stat().st_mtime >= cutoff:
                    continue
                with transaction() as session:
                    if session.get(LargeQuery, folder.name) is not None:
                        continue
                for name in ("result.part", "result.parquet"):
                    artifact = folder / name
                    if (
                        artifact.is_file()
                        and not artifact.is_symlink()
                        and artifact.stat().st_mtime < cutoff
                    ):
                        artifact.unlink()
                folder.rmdir()
                removed += 1
                if removed >= 100:
                    return removed
            except FileNotFoundError:
                continue  # Another sweep removed it.
            except OSError as exc:
                if exc.errno not in (errno.ENOTEMPTY, errno.EEXIST):
                    logger.warning(
                        "Orphan result cleanup deferred query=%s errno=%s",
                        folder.name,
                        exc.errno,
                    )
        if day.name < now.date().isoformat():
            try:
                day.rmdir()
            except OSError as exc:
                if exc.errno not in (errno.ENOTEMPTY, errno.EEXIST, errno.ENOENT):
                    logger.warning(
                        "Result directory cleanup deferred day=%s errno=%s",
                        day.name,
                        exc.errno,
                    )
    return removed
