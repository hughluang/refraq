"""Read-only Source collection health across structure, join detection, and diffs."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from backend.admin.user_permissions import user_effective_permissions
from backend.admin.permissions import permissions_include
from backend.admin.role_store import get_role_store
from backend.admin.user_store import UserRecord
from backend.core.time import format_instant, utc_now
from backend.jobs.store import get_job_store
from backend.metadata.catalog.store import get_catalog_store
from backend.metadata.errors import SourceNotFound
from backend.metadata.source_access import source_ids_for
from backend.metadata.source_schedules import source_owner_ref, work_kind_for_record
from backend.metadata.sources.store import get_source_store
from backend.metadata.structure_diffs.store import get_structure_diff_store
from backend.worker.schedules import get_schedule_store

__all__ = ["collect_source_collection_signals", "get_source_collection_health"]

_COLLECTION_PERMS = ("sources:read", "sources:access_manage", "metadata:read")
_STALE_HOURS = 36


def _visible_source_ids(user: UserRecord, perms: frozenset[str]) -> tuple[bool, set[str]]:
    visible: set[str] = set()
    for perm in _COLLECTION_PERMS:
        if permissions_include(perms, perm):
            id_set = source_ids_for(user.id, perm)
            if id_set.all_sources:
                return True, set()
            visible.update(id_set.source_ids)
    return False, visible


def get_source_collection_health(
    user: UserRecord, *, source_id: str | None = None
) -> dict[str, Any]:
    perms = user_effective_permissions(user, get_role_store())
    all_sources_visible, visible_ids = _visible_source_ids(user, perms)
    all_sources, _total = get_source_store().list_sources()
    if source_id is not None:
        if not all_sources_visible and source_id not in visible_ids:
            raise SourceNotFound()
        sources = [
            s
            for s in all_sources
            if s.id == source_id and s.kind == "database"
        ]
        if not sources:
            src_obj = get_source_store().get_source(source_id)
            if src_obj is None:
                raise SourceNotFound()
    else:
        sources = [
            s
            for s in all_sources
            if (all_sources_visible or s.id in visible_ids) and s.kind == "database"
        ]

    now = utc_now()
    stale_cutoff = now - timedelta(hours=_STALE_HOURS)
    since_24h = now - timedelta(hours=24)

    sched_store = get_schedule_store()
    source_schedules: dict[str, list[Any]] = {}
    all_sched_ids: list[str] = []
    for src in sources:
        recs, _ = sched_store.list_by_owner_ref(source_owner_ref(src.id))
        source_schedules[src.id] = recs
        for rec in recs:
            all_sched_ids.append(rec.id)

    recent_by_sched = (
        get_job_store().recent_by_trigger_refs(
            trigger_kind="schedule",
            trigger_refs=all_sched_ids,
            per_ref=1,
        )
        if all_sched_ids
        else {}
    )

    enabled_sources = 0
    structure_healthy_sources = 0
    structure_failed_sources = 0
    join_healthy_sources = 0
    join_failed_sources = 0
    stale_sources = 0
    capture_configured_sources = 0
    items: list[dict[str, Any]] = []

    for src in sources:
        is_enabled = src.status == "enabled"
        if is_enabled:
            enabled_sources += 1
        if src.capture_credential_updated_at is not None:
            capture_configured_sources += 1

        struct_job = None
        join_job = None
        for rec in source_schedules.get(src.id, []):
            kind = work_kind_for_record(rec)
            jobs = recent_by_sched.get(rec.id, [])
            latest = jobs[0] if jobs else None
            if kind == "structure" and latest is not None:
                if struct_job is None or latest.created_at > struct_job.created_at:
                    struct_job = latest
            elif kind == "join_detection" and latest is not None:
                if join_job is None or latest.created_at > join_job.created_at:
                    join_job = latest

        if struct_job is not None:
            if struct_job.status == "failed":
                structure_failed_sources += 1
                items.append(
                    {
                        "source_id": src.id,
                        "source_key": src.key,
                        "source_name": src.name,
                        "kind": "structure",
                        "status": "failed",
                        "error_code": struct_job.error_code,
                        "summary": struct_job.error_summary or "structure collection failed",
                        "occurred_at": format_instant(
                            struct_job.finished_at or struct_job.created_at
                        ),
                    }
                )
            elif struct_job.status == "succeeded":
                structure_healthy_sources += 1
                if is_enabled and (struct_job.finished_at or struct_job.created_at) < stale_cutoff:
                    stale_sources += 1
            elif struct_job.status == "running":
                structure_healthy_sources += 1
        elif is_enabled and src.created_at < stale_cutoff:
            stale_sources += 1

        if join_job is not None:
            if join_job.status == "failed":
                join_failed_sources += 1
                items.append(
                    {
                        "source_id": src.id,
                        "source_key": src.key,
                        "source_name": src.name,
                        "kind": "join_detection",
                        "status": "failed",
                        "error_code": join_job.error_code,
                        "summary": join_job.error_summary or "join detection failed",
                        "occurred_at": format_instant(
                            join_job.finished_at or join_job.created_at
                        ),
                    }
                )
            elif join_job.status in ("succeeded", "running"):
                join_healthy_sources += 1

    present_total = 0
    ready_total = 0
    recent_diffs_24h = 0
    if sources:
        src_ids = [s.id for s in sources]
        present_total, ready_total = get_catalog_store().object_readiness_counts(
            src_ids
        )
        diff_store = get_structure_diff_store()
        src_map = {s.id: s for s in sources}
        for sid in src_ids:
            diffs, _ = diff_store.list_for_source(sid, limit=5, offset=0)
            for diff in diffs:
                if diff.created_at >= since_24h:
                    recent_diffs_24h += 1
                    src = src_map[sid]
                    items.append(
                        {
                            "source_id": src.id,
                            "source_key": src.key,
                            "source_name": src.name,
                            "kind": "structure_diff",
                            "status": "changed",
                            "error_code": None,
                            "summary": f"class={diff.diff_class}",
                            "occurred_at": format_instant(diff.created_at),
                        }
                    )

    failed_items = sorted(
        [it for it in items if it["status"] == "failed"],
        key=lambda it: it["occurred_at"] or "",
        reverse=True,
    )
    other_items = sorted(
        [it for it in items if it["status"] != "failed"],
        key=lambda it: it["occurred_at"] or "",
        reverse=True,
    )

    return {
        "summary": {
            "visible_sources": len(sources),
            "enabled_sources": enabled_sources,
            "structure_healthy_sources": structure_healthy_sources,
            "structure_failed_sources": structure_failed_sources,
            "join_healthy_sources": join_healthy_sources,
            "join_failed_sources": join_failed_sources,
            "stale_sources": stale_sources,
            "capture_configured_sources": capture_configured_sources,
            "present_objects_total": present_total,
            "semantics_ready_objects_total": ready_total,
            "recent_structure_diffs_24h": recent_diffs_24h,
        },
        "items": (failed_items + other_items)[:10],
    }


def collect_source_collection_signals(
    user: UserRecord, perms: frozenset[str]
) -> list[dict[str, Any]]:
    if not any(permissions_include(perms, perm) for perm in _COLLECTION_PERMS):
        return []
    health = get_source_collection_health(user)
    signals: list[dict[str, Any]] = []
    for item in health["items"]:
        if item["status"] != "failed":
            continue
        signals.append(
            {
                "id": f"source_collect_fail:{item['source_id']}:{item['kind']}",
                "domain": "metadata",
                "severity": "danger",
                "code": item["error_code"] or "COLLECTION_FAILED",
                "title": f"{item['source_key']} · {item['kind']}",
                "meta": item["error_code"] or "failed",
                "href": f"/console/sources/{item['source_id']}",
                "occurred_at": item["occurred_at"],
            }
        )
        if len(signals) >= 4:
            break
    return signals
