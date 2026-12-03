"""Read-only aggregated Entity serving health across Data API, Entity MCP, and Profile Views."""

from __future__ import annotations

import json
import math
import urllib.error
import urllib.request
from datetime import timedelta
from typing import Any, Literal

from backend.admin.deps import resolve_user_permissions
from backend.admin.permissions import permissions_include
from backend.admin.role_store import get_role_store
from backend.admin.user_store import UserRecord
from backend.core.config import get_settings
from backend.core.time import format_instant, utc_now
from backend.entity.access.store import get_access_store
from backend.entity.embed_jobs.index_state import get_entity_index_store
from backend.entity.entity_db import get_entity_engine
from backend.entity.lifecycle import entity_list_status
from backend.entity.service import _sees_every_definition, _visible_ids
from backend.entity.store import get_entity_store

__all__ = [
    "collect_entity_health_signals",
    "entity_access_logs_for_request",
    "get_entity_serving_health",
]

_API_READ_VERBS = frozenset({"schema", "get", "query", "resolve"})
_API_WRITE_VERBS = frozenset(
    {
        "create",
        "create-many",
        "update",
        "update-where",
        "delete",
        "delete-where",
        "upsert",
    }
)
_CHANNEL_VERBS = frozenset({"channel-read", "channel-write"})
_ENTITY_HEALTH_PERMS = ("entity:read", "entity:access_manage", "entity:data_read")


def probe_entity_mcp_status() -> Literal["ready", "unreachable", "in_process"]:
    settings = get_settings()
    if settings.store_backend == "memory":
        return "in_process"
    url = f"http://{settings.refraq_entity_mcp_host}:{settings.refraq_entity_mcp_port}/readyz"
    try:
        with urllib.request.urlopen(url, timeout=0.5) as resp:
            if resp.status == 200:
                payload = json.loads(resp.read().decode("utf-8"))
                if payload.get("status") == "ready":
                    return "ready"
    except (OSError, ValueError, urllib.error.URLError):
        return "unreachable"
    return "unreachable"


def _probe_entity_db_ready() -> bool:
    settings = get_settings()
    if settings.store_backend == "memory":
        return True
    try:
        with get_entity_engine().connect():
            return True
    except Exception:  # noqa: BLE001
        return False


def _visible_entities_for_health(user: UserRecord) -> list[Any]:
    store = get_entity_store()
    all_entities = [
        entity for entity in store.list_all_entities() if entity.deprecated_at is None
    ]
    if _sees_every_definition(user):
        return all_entities
    perms = resolve_user_permissions(user, get_role_store())
    if permissions_include(perms, "entity:access_manage"):
        return all_entities
    vis = _visible_ids(user, [e.id for e in all_entities])
    return [e for e in all_entities if e.id in vis]


def _p95(values: list[int]) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil(len(ordered) * 0.95) - 1))
    return ordered[idx]


def get_entity_serving_health(
    user: UserRecord, *, window: Literal["1h", "24h"] = "1h"
) -> dict[str, Any]:
    entities = _visible_entities_for_health(user)
    entity_ids = [e.id for e in entities]
    entity_store = get_entity_store()
    now = utc_now()
    since = now - (timedelta(hours=1) if window == "1h" else timedelta(hours=24))

    pending_view_ids, logs = get_access_store().serving_health_facts(entity_ids, since)

    serving_count = 0
    not_serving_count = 0
    publish_failed_count = 0
    views_pending_count = 0
    issues: list[dict[str, Any]] = []

    for ent in entities:
        versions = entity_store.list_all_versions(ent.id)
        current = entity_store.current_version(ent.id)
        status = entity_list_status(ent, versions)
        if status == "serving":
            serving_count += 1
        elif status == "not_serving":
            not_serving_count += 1
        if current is not None and current.publish_status == "failed":
            publish_failed_count += 1
            issues.append(
                {
                    "entity_id": ent.id,
                    "name": ent.name,
                    "table_name": ent.table_name,
                    "reason": "publish_failed",
                    "detail_count": 1,
                }
            )
        if ent.id in pending_view_ids and current is not None and current.publish_status == "published":
            views_pending_count += 1
            issues.append(
                {
                    "entity_id": ent.id,
                    "name": ent.name,
                    "table_name": ent.table_name,
                    "reason": "views_pending",
                    "detail_count": 1,
                }
            )

    api_read_count = 0
    api_write_count = 0
    mcp_call_count = 0
    channel_io_count = 0
    error_count = 0
    access_pending_rejects = 0
    durations: list[int] = []
    errors_by_entity: dict[str, int] = {}

    for log in logs:
        if log.verb == "sql":
            mcp_call_count += 1
        elif log.verb in _CHANNEL_VERBS:
            channel_io_count += 1
        elif log.verb in _API_WRITE_VERBS:
            api_write_count += 1
        elif log.verb in _API_READ_VERBS:
            api_read_count += 1

        if log.outcome_code != "OK":
            error_count += 1
            errors_by_entity[log.entity_id] = errors_by_entity.get(log.entity_id, 0) + 1
            if log.outcome_code == "ENTITY_ACCESS_PENDING":
                access_pending_rejects += 1
        if log.duration_ms is not None:
            durations.append(log.duration_ms)

    ent_map = {e.id: e for e in entities}
    for eid, err_cnt in sorted(errors_by_entity.items(), key=lambda kv: kv[1], reverse=True):
        if err_cnt < 3:
            continue
        ent = ent_map.get(eid)
        if ent is None:
            continue
        issues.append(
            {
                "entity_id": ent.id,
                "name": ent.name,
                "table_name": ent.table_name,
                "reason": "high_error_rate",
                "detail_count": err_cnt,
            }
        )

    idx_state = get_entity_index_store().get()
    return {
        "window": window,
        "readiness": {
            "visible_total": len(entities),
            "serving_count": serving_count,
            "not_serving_count": not_serving_count,
            "publish_failed_count": publish_failed_count,
            "views_pending_count": views_pending_count,
            "entity_db_ready": _probe_entity_db_ready(),
            "entity_mcp_status": probe_entity_mcp_status(),
            "entity_index": {
                "ready": idx_state.ready,
                "written": idx_state.written,
                "failed": idx_state.failed,
                "rebuild_owed": idx_state.rebuild_owed,
            },
        },
        "traffic": {
            "api_read_count": api_read_count,
            "api_write_count": api_write_count,
            "mcp_call_count": mcp_call_count,
            "channel_io_count": channel_io_count,
            "error_count": error_count,
            "access_pending_rejects": access_pending_rejects,
            "p95_duration_ms": _p95(durations),
        },
        "issues": issues[:8],
    }


def entity_access_logs_for_request(request_id: str) -> list[dict[str, Any]]:
    rows = get_access_store().logs_for_request(request_id)
    return [
        {
            "id": row.id,
            "created_at": format_instant(row.created_at),
            "entity_id": row.entity_id,
            "verb": row.verb,
            "outcome_code": row.outcome_code,
            "duration_ms": row.duration_ms,
            "row_count": row.row_count,
            "pat_id": row.pat_id,
            "view_name": row.view_name,
        }
        for row in rows
    ]


def collect_entity_health_signals(
    user: UserRecord, perms: frozenset[str]
) -> list[dict[str, Any]]:
    if not any(p in perms for p in _ENTITY_HEALTH_PERMS):
        return []
    health = get_entity_serving_health(user, window="1h")
    signals: list[dict[str, Any]] = []
    if health["readiness"]["entity_mcp_status"] == "unreachable":
        signals.append(
            {
                "id": "entity_mcp_unreachable",
                "domain": "entity",
                "severity": "danger",
                "code": "ENTITY_MCP_UNREACHABLE",
                "title": "Entity MCP endpoint is unreachable",
                "meta": "/mcp/entity",
                "href": "/console/mcp/entity",
                "occurred_at": None,
            }
        )
    for issue in health["issues"][:4]:
        sev = "danger" if issue["reason"] in ("publish_failed", "high_error_rate") else "warning"
        signals.append(
            {
                "id": f"entity_issue:{issue['entity_id']}:{issue['reason']}",
                "domain": "entity",
                "severity": sev,
                "code": issue["reason"].upper(),
                "title": issue["name"],
                "meta": issue["reason"],
                "href": f"/console/entities/{issue['entity_id']}",
                "occurred_at": None,
            }
        )
    return signals
