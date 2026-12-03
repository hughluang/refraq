"""Read-only Metadata MCP service health, search mode, and catalog activity."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from datetime import timedelta
from typing import Any, Literal

from backend.admin.deps import resolve_user_permissions
from backend.admin.permissions import permissions_include
from backend.admin.role_store import get_role_store
from backend.admin.token_store import get_token_store
from backend.admin.user_store import UserRecord
from backend.core.config import get_settings
from backend.core.time import utc_now
from backend.metadata.catalog.embedding import embedding_configured
from backend.metadata.catalog.index_state import get_catalog_index_store
from backend.metadata.catalog.store import get_catalog_store
from backend.metadata.mcp_catalog import tools_for_permissions
from backend.metadata.source_access import source_ids_for
from backend.metadata.sources.store import get_source_store

__all__ = ["collect_metadata_mcp_signals", "get_metadata_mcp_health"]


def probe_metadata_mcp_status() -> Literal["ready", "unreachable", "in_process"]:
    settings = get_settings()
    if settings.store_backend == "memory":
        return "in_process"
    url = f"http://{settings.refraq_mcp_host}:{settings.refraq_mcp_port}/readyz"
    try:
        with urllib.request.urlopen(url, timeout=0.5) as resp:
            if resp.status == 200:
                payload = json.loads(resp.read().decode("utf-8"))
                if payload.get("status") == "ready":
                    return "ready"
    except (OSError, ValueError, urllib.error.URLError):
        return "unreachable"
    return "unreachable"


def get_metadata_mcp_health(user: UserRecord) -> dict[str, Any]:
    perms = resolve_user_permissions(user, get_role_store())
    tools = tools_for_permissions(perms)
    read_tools = sum(1 for t in tools if t.execution == "read" and t.name != "run_sql")
    write_tools = sum(1 for t in tools if t.execution == "write")
    query_tools = sum(1 for t in tools if t.name == "run_sql")

    active_pat_count = 0
    if permissions_include(perms, "tokens:read"):
        now = utc_now()
        pats, _total = get_token_store().list_for_user(user.id)
        active_pat_count = sum(
            1
            for p in pats
            if p.deleted_at is None
            and p.revoked_at is None
            and (p.expires_at is None or p.expires_at > now)
        )

    idx = get_catalog_index_store().get()
    emb_ok = embedding_configured()
    mode: Literal["vector", "lexical"] = (
        "vector" if (emb_ok and idx.ready) else "lexical"
    )

    catalog_scoped = permissions_include(perms, "metadata:read")
    sem_24h = 0
    sem_7d = 0
    join_7d = 0
    mcp_join_7d = 0
    open_q = 0
    if catalog_scoped:
        now = utc_now()
        id_set = source_ids_for(user.id, "metadata:read")
        if id_set.all_sources:
            all_sources, _total = get_source_store().list_sources()
            src_ids = [s.id for s in all_sources]
        else:
            src_ids = sorted(id_set.source_ids)
        if src_ids:
            sem_24h, sem_7d, join_7d, mcp_join_7d, open_q = (
                get_catalog_store().mcp_activity_summary(
                    src_ids,
                    since_24h=now - timedelta(hours=24),
                    since_7d=now - timedelta(days=7),
                )
            )

    return {
        "endpoint_status": probe_metadata_mcp_status(),
        "tool_surface": {
            "total": len(tools),
            "read_tools": read_tools,
            "write_tools": write_tools,
            "query_tools": query_tools,
            "active_pat_count": active_pat_count,
        },
        "search": {
            "mode": mode,
            "index_ready": idx.ready,
            "objects_written": idx.objects_written,
            "objects_failed": idx.objects_failed,
            "rebuild_owed": idx.rebuild_owed,
            "failure_summary": idx.failure_summary,
        },
        "activity": {
            "catalog_scoped": catalog_scoped,
            "semantics_changes_24h": sem_24h,
            "semantics_changes_7d": sem_7d,
            "join_changes_7d": join_7d,
            "mcp_join_changes_7d": mcp_join_7d,
            "open_questions_objects": open_q,
        },
    }


def collect_metadata_mcp_signals(
    user: UserRecord, perms: frozenset[str]
) -> list[dict[str, Any]]:
    del user
    signals: list[dict[str, Any]] = []
    status = probe_metadata_mcp_status()
    if status == "unreachable":
        signals.append(
            {
                "id": "metadata_mcp_unreachable",
                "domain": "metadata",
                "severity": "danger",
                "code": "METADATA_MCP_UNREACHABLE",
                "title": "Metadata MCP endpoint is unreachable",
                "meta": "/mcp",
                "href": "/console/mcp/metadata",
                "occurred_at": None,
            }
        )
    if permissions_include(perms, "metadata:read"):
        idx = get_catalog_index_store().get()
        if idx.rebuild_owed or idx.objects_failed > 0:
            signals.append(
                {
                    "id": "catalog_index_degraded",
                    "domain": "metadata",
                    "severity": "warning",
                    "code": "CATALOG_INDEX_REBUILD_OWED"
                    if idx.rebuild_owed
                    else "CATALOG_INDEX_PARTIAL",
                    "title": "Catalog semantic search index requires attention",
                    "meta": "lexical fallback" if not idx.ready else f"{idx.objects_failed} failed",
                    "href": "/console/catalog",
                    "occurred_at": None,
                }
            )
    return signals
