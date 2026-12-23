"""Domain facade for Source-scoped structure and join-detection Scheduled Tasks."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session

from backend.admin.audit import persist_audit_event
from backend.core.time import utc_now
from backend.jobs.store import JobRecord, JobStatus, get_job_store
from backend.metadata.errors import (
    JobInputInvalid,
    ScheduleKindInvalid,
    SourceNotFound,
)
from backend.metadata.source_access import allows, effective_permissions
from backend.metadata.sources.store import SourceRecord, get_source_store
from backend.worker.api import (
    current_schedule_timezone,
    get_schedule,
    initial_next_run_at,
    schedule_out,
    validate_cadence,
    validate_running_timeout,
    validate_start_at,
    withdraw_schedules_by_owner_ref,
)
from backend.worker.errors import ScheduleNotFound, ScheduleSystemImmutable
from backend.worker.schemas.schedules import (
    ScheduleOut,
    ScheduleRecentJobOut,
    ScheduleTargetOut,
)
from backend.worker.schedules import ScheduledTaskRecord, get_schedule_store

__all__ = [
    "DEFAULT_JOIN_DETECTION_CRON",
    "DEFAULT_STRUCTURE_CRON",
    "JOIN_DETECTION_ENQUEUE_TASK_NAME",
    "SOURCE_WORK_KINDS",
    "STRUCTURE_ENQUEUE_TASK_NAME",
    "create_source_schedule",
    "delete_source_schedules_by_source_id",
    "ensure_default_source_schedules_if_none",
    "list_jobs_for_schedule",
    "list_source_schedules",
    "public_schedule",
    "public_schedules",
    "recent_jobs_by_schedule",
    "require_runnable_schedule",
    "require_source_jobs",
    "require_stamped_schedule_mutable",
    "require_stamped_schedule_visible",
    "schedule_label_for_record",
    "seed_default_source_schedules",
    "source_owner_ref",
    "work_kind_for_record",
]


STRUCTURE_ENQUEUE_TASK_NAME = "backend.metadata.source_jobs.fire_scheduled_structure"
JOIN_DETECTION_ENQUEUE_TASK_NAME = (
    "backend.metadata.source_jobs.fire_scheduled_join_detection"
)
RECENT_JOBS_LIMIT = 20
DEFAULT_STRUCTURE_CRON = "0 2 * * *"
DEFAULT_JOIN_DETECTION_CRON = "0 4 * * *"


@dataclass(frozen=True)
class SourceWorkKindSpec:
    kind: str
    task_name: str
    key_prefix: str
    default_cron: str


SOURCE_WORK_KINDS: dict[str, SourceWorkKindSpec] = {
    "structure": SourceWorkKindSpec(
        kind="structure",
        task_name=STRUCTURE_ENQUEUE_TASK_NAME,
        key_prefix="structure:",
        default_cron=DEFAULT_STRUCTURE_CRON,
    ),
    "join_detection": SourceWorkKindSpec(
        kind="join_detection",
        task_name=JOIN_DETECTION_ENQUEUE_TASK_NAME,
        key_prefix="join_detection:",
        default_cron=DEFAULT_JOIN_DETECTION_CRON,
    ),
}

_TASK_NAME_TO_KIND = {spec.task_name: spec.kind for spec in SOURCE_WORK_KINDS.values()}


def source_owner_ref(source_id: str) -> str:
    return f"metadata:source:{source_id}"


def work_kind_for_record(record: ScheduledTaskRecord) -> str | None:
    kind = _TASK_NAME_TO_KIND.get(record.task_name)
    if kind is not None:
        return kind
    for spec in SOURCE_WORK_KINDS.values():
        if record.key.startswith(spec.key_prefix):
            return spec.kind
    return None


def _spec_for_kind(kind: str) -> SourceWorkKindSpec:
    spec = SOURCE_WORK_KINDS.get(kind)
    if spec is None:
        raise ScheduleKindInvalid()
    return spec


def _spec_for_record(record: ScheduledTaskRecord) -> SourceWorkKindSpec | None:
    kind = work_kind_for_record(record)
    if kind is None:
        return None
    return SOURCE_WORK_KINDS[kind]


def _schedule_key(spec: SourceWorkKindSpec, source_id: str, schedule_id: str) -> str:
    return f"{spec.key_prefix}{source_id}:{schedule_id}"


def _schedule_label(spec: SourceWorkKindSpec, name: str | None, source_key: str) -> str:
    stripped = name.strip() if name else ""
    return stripped or f"{spec.kind} · {source_key}"


def schedule_label_for_record(
    record: ScheduledTaskRecord, name: str | None
) -> str | None:
    """None means omit (leave stored name). Empty/whitespace restores the work-kind default when one exists; otherwise omit."""
    if name is None:
        return None
    stripped = name.strip()
    if stripped:
        return stripped
    from backend.metadata.catalog_embed_jobs.schedule import (
        DEFAULT_CATALOG_EMBED_NAME,
        is_catalog_embed_schedule,
    )

    if is_catalog_embed_schedule(record):
        return DEFAULT_CATALOG_EMBED_NAME
    spec = _spec_for_record(record)
    source_id = record.kwargs_json.get("source_id")
    if spec is None or not isinstance(source_id, str) or not source_id:
        return None
    source = get_source_store().get_source(source_id)
    if source is None:
        return None
    return _schedule_label(spec, "", source.key)


def public_schedule(
    record: ScheduledTaskRecord,
    *,
    source_key: str | None = None,
    recent_jobs: list[ScheduleRecentJobOut],
) -> ScheduleOut:
    """Project a mechanism record as an operator Scheduled Task.

    Source shape lives here: system rows stay mechanism-null; a string
    ``source_id`` in kwargs becomes ``work_kind`` plus target.
    """
    projected = schedule_out(record, recent_jobs=recent_jobs)
    if record.store_only:
        return projected
    from backend.metadata.catalog_embed_jobs.schedule import is_catalog_embed_schedule

    if is_catalog_embed_schedule(record):
        return projected.model_copy(
            update={"work_kind": "catalog_embed", "target": None}
        )
    source_id = record.kwargs_json.get("source_id")
    if not isinstance(source_id, str) or not source_id:
        return projected
    resolved_key = source_key
    if resolved_key is None:
        source = get_source_store().get_source(source_id)
        if source is not None:
            resolved_key = source.key
    kind = work_kind_for_record(record)
    return projected.model_copy(
        update={
            "work_kind": kind,
            "target": ScheduleTargetOut(
                source_id=source_id, source_key=resolved_key
            ),
        }
    )


def recent_jobs_by_schedule(
    schedule_ids: Sequence[str],
) -> dict[str, list[ScheduleRecentJobOut]]:
    """Latest Jobs per schedule (oldest first), one store query for the whole page."""
    grouped = get_job_store().recent_by_trigger_refs(
        trigger_kind="schedule",
        trigger_refs=schedule_ids,
        per_ref=RECENT_JOBS_LIMIT,
    )
    return {
        schedule_id: [
            ScheduleRecentJobOut(
                id=job.id,
                status=job.status,
                is_delayed_recovery=job.is_delayed_recovery,
                scheduled_for=job.scheduled_for,
                created_at=job.created_at,
                started_at=job.started_at,
                finished_at=job.finished_at,
                error_code=job.error_code,
            )
            for job in reversed(grouped[schedule_id])
        ]
        for schedule_id in schedule_ids
    }


def public_schedules(
    records: Sequence[ScheduledTaskRecord], *, source_key: str | None = None
) -> list[ScheduleOut]:
    """Project a page of records with one batched recent-Jobs query."""
    recent = recent_jobs_by_schedule([record.id for record in records])
    return [
        public_schedule(
            record, source_key=source_key, recent_jobs=recent[record.id]
        )
        for record in records
    ]


def delete_source_schedules_by_source_id(source_id: str) -> None:
    """Withdraw Source schedules via opaque owner_ref (all work kinds)."""
    withdraw_schedules_by_owner_ref(source_owner_ref(source_id))


def _require_database_source(source_id: str):
    source = get_source_store().get_source(source_id)
    if source is None:
        raise SourceNotFound()
    if source.kind != "database":
        raise JobInputInvalid("Source schedules require a database Source")
    if not source.engine or not source.access_ciphertext:
        raise JobInputInvalid("Source has no access configuration")
    return source


def _new_schedule_record(
    source: SourceRecord,
    spec: SourceWorkKindSpec,
    *,
    cron: str | None,
    interval_seconds: int | None,
    enabled: bool,
    name: str | None,
    running_timeout_sec: int | None = None,
    start_at: datetime | None = None,
) -> ScheduledTaskRecord:
    cron_value = cron.strip() if cron else None
    now = utc_now()
    schedule_id = f"sched_{uuid.uuid4().hex[:12]}"
    zone = current_schedule_timezone()
    next_run = initial_next_run_at(
        cron=cron_value,
        interval_seconds=interval_seconds if not cron_value else None,
        enabled=enabled,
        after=now,
        schedule_timezone=zone,
        start_at=start_at,
    )
    return ScheduledTaskRecord(
        id=schedule_id,
        key=_schedule_key(spec, source.id, schedule_id),
        name=_schedule_label(spec, name, source.key),
        enabled=enabled,
        interval_seconds=interval_seconds if not cron_value else None,
        cron=cron_value,
        task_name=spec.task_name,
        args_json=[],
        kwargs_json={"source_id": source.id, "schedule_id": schedule_id},
        commitment_timezone=zone,
        owner_ref=source_owner_ref(source.id),
        last_run_at=now,
        next_run_at=next_run,
        running_timeout_sec=running_timeout_sec,
        start_at=start_at,
        created_at=now,
        updated_at=now,
        access_stamp=source.id,
    )


def _default_schedule_record(
    source: SourceRecord, spec: SourceWorkKindSpec
) -> ScheduledTaskRecord:
    return _new_schedule_record(
        source,
        spec,
        cron=spec.default_cron,
        interval_seconds=None,
        enabled=True,
        name=None,
    )


def _schedule_create_detail(source_id: str, kind: str) -> dict[str, str]:
    return {"kind": kind, "source_id": source_id}


def _kind_records_for_source(
    source_id: str,
    spec: SourceWorkKindSpec,
    *,
    session: Session | None = None,
) -> list[ScheduledTaskRecord]:
    records, _ = get_schedule_store().list_by_owner_ref(
        source_owner_ref(source_id), session=session
    )
    return [
        record
        for record in records
        if record.task_name == spec.task_name
        or record.key.startswith(spec.key_prefix)
    ]


def create_source_schedule(
    *,
    source_id: str,
    kind: str,
    cron: str | None,
    interval_seconds: int | None,
    enabled: bool,
    name: str | None,
    running_timeout_sec: int | None = None,
    start_at: datetime | None = None,
    actor_user_id: str | None,
    actor_token_id: str | None,
) -> ScheduleOut:
    spec = _spec_for_kind(kind)
    source = _require_database_source(source_id)
    start = validate_start_at(start_at)
    validate_cadence(
        cron=cron.strip() if cron else None,
        interval_seconds=interval_seconds,
        start_at=start,
    )
    timeout = validate_running_timeout(running_timeout_sec)
    record = _new_schedule_record(
        source,
        spec,
        cron=cron,
        interval_seconds=interval_seconds,
        enabled=enabled,
        name=name,
        running_timeout_sec=timeout,
        start_at=start,
    )
    stored = get_schedule_store().upsert(record)
    persist_audit_event(
        actor_user_id=actor_user_id,
        actor_token_id=actor_token_id,
        resource_type="schedule",
        resource_id=stored.id,
        action="schedule.create",
        result="success",
        detail=_schedule_create_detail(source_id, spec.kind),
    )
    return public_schedule(
        stored,
        source_key=source.key,
        recent_jobs=recent_jobs_by_schedule([stored.id])[stored.id],
    )


def _seed_default_schedule(
    source: SourceRecord,
    spec: SourceWorkKindSpec,
    *,
    actor_user_id: str | None,
    actor_token_id: str | None,
    session: Session | None = None,
) -> ScheduleOut:
    validate_cadence(
        cron=spec.default_cron,
        interval_seconds=None,
    )
    record = _default_schedule_record(source, spec)
    stored = get_schedule_store().upsert(record, session=session)
    persist_audit_event(
        actor_user_id=actor_user_id,
        actor_token_id=actor_token_id,
        resource_type="schedule",
        resource_id=stored.id,
        action="schedule.create",
        result="success",
        detail=_schedule_create_detail(source.id, spec.kind),
        session=session,
    )
    return public_schedule(
        stored,
        source_key=source.key,
        recent_jobs=recent_jobs_by_schedule([stored.id])[stored.id],
    )


def seed_default_source_schedules(
    source: SourceRecord,
    *,
    actor_user_id: str | None,
    actor_token_id: str | None,
    session: Session | None = None,
) -> list[ScheduleOut]:
    return [
        _seed_default_schedule(
            source,
            spec,
            actor_user_id=actor_user_id,
            actor_token_id=actor_token_id,
            session=session,
        )
        for spec in SOURCE_WORK_KINDS.values()
    ]


def _ensure_default_schedule_if_none(
    source: SourceRecord,
    spec: SourceWorkKindSpec,
    *,
    actor_user_id: str | None,
    actor_token_id: str | None,
    session: Session | None = None,
) -> ScheduleOut | None:
    if source.kind != "database":
        return None
    existing = _kind_records_for_source(source.id, spec, session=session)
    if existing:
        return None
    return _seed_default_schedule(
        source,
        spec,
        actor_user_id=actor_user_id,
        actor_token_id=actor_token_id,
        session=session,
    )


def ensure_default_source_schedules_if_none(
    source: SourceRecord,
    *,
    actor_user_id: str | None,
    actor_token_id: str | None,
    session: Session | None = None,
) -> list[ScheduleOut]:
    inserted: list[ScheduleOut] = []
    for spec in SOURCE_WORK_KINDS.values():
        seeded = _ensure_default_schedule_if_none(
            source,
            spec,
            actor_user_id=actor_user_id,
            actor_token_id=actor_token_id,
            session=session,
        )
        if seeded is not None:
            inserted.append(seeded)
    return inserted


def list_source_schedules(
    source_id: str, *, limit: int | None = None, offset: int = 0
) -> tuple[list[ScheduleOut], int]:
    source = get_source_store().get_source(source_id)
    if source is None:
        raise SourceNotFound()
    records, total = get_schedule_store().list_by_owner_ref(
        source_owner_ref(source_id), limit=limit, offset=offset
    )
    return public_schedules(records, source_key=source.key), total


def list_jobs_for_schedule(
    schedule_id: str,
    *,
    kind: str | None = None,
    status: JobStatus | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> tuple[list[JobRecord], int]:
    get_schedule(schedule_id)
    return get_job_store().list(
        kind=kind,
        status=status,
        trigger_kind="schedule",
        trigger_ref=schedule_id,
        limit=limit,
        offset=offset,
    )


def require_runnable_schedule(schedule_id: str) -> ScheduledTaskRecord:
    record = get_schedule(schedule_id)
    if record.locked:
        raise ScheduleSystemImmutable()
    return record


def require_source_jobs(user_id: str, source_id: str, permission: str) -> None:
    """Source-scoped schedule routes. No level is not-found; a weaker level is forbidden."""
    if not allows(user_id, source_id, permission):
        raise SourceNotFound()


def require_stamped_schedule_visible(
    user_id: str, record: ScheduledTaskRecord
) -> None:
    """GET of one schedule. A null stamp keeps the Role rule."""
    stamp = record.access_stamp
    if stamp is None:
        return
    if "jobs:read" not in effective_permissions(user_id, stamp):
        raise ScheduleNotFound()


def require_stamped_schedule_mutable(
    user_id: str, record: ScheduledTaskRecord
) -> None:
    """Update, enable, disable, delete, and run-now. A null stamp keeps the Role rule."""
    stamp = record.access_stamp
    if stamp is None:
        return
    if not allows(user_id, stamp, "jobs:run"):
        raise ScheduleNotFound()
