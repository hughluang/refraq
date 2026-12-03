"""Entity Monitoring assessment implementation (exposed via 3 assess_* functions)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from backend.admin.deps import resolve_user_permissions
from backend.admin.role_store import get_role_store
from backend.admin.service_health import estimate_p95_from_buckets, read_call_usage
from backend.admin.subjects import user_labels
from backend.admin.user_store import UserRecord
from backend.core.pagination import apply_offset_page
from backend.core.time import format_instant, utc_now
from backend.entity.access.records import OUTCOME_OK, LogVerbOutcomeCount
from backend.entity.access.store import get_access_store
from backend.entity.channel_links import read_channel_links
from backend.entity.embed_jobs.index_state import get_entity_index_store
from backend.entity.entity_db import get_entity_engine
from backend.entity.errors import EntityNotFound
from backend.entity.lifecycle import entity_list_status
from backend.entity.liveness import read_entity_mcp_liveness
from backend.entity.mcp.catalog import TOOLS_LIST_TTL_MS
from backend.entity.monitoring.pillars import ALL_PILLAR_READERS, PillarContext
from backend.entity.monitoring.policy import (
    MCP_ADMISSION_CODES,
    MCP_SQL_INVALID_RATIO_ATTENTION,
    MCP_TOOL_ERROR_RATE_UNHEALTHY,
    MCP_TOOL_MIN_SAMPLES,
    redact_consumer,
    worst_status,
)
from backend.entity.monitoring.types import (
    CodeBreakdown,
    ConsumerUsageRow,
    EntityAssessment,
    EntityHealthRow,
    FleetAssessment,
    FleetFilters,
    LineageEdge,
    McpAssessment,
    McpEntityRank,
    McpSqlDigest,
    McpToolMetric,
    PillarIssueSummary,
    PillarName,
    PillarReading,
    PillarStatus,
    SurfaceBreakdown,
    TimeSeriesPoint,
    Viewer,
    VolumePoint,
    Window,
)
from backend.entity.monitoring.volume import get_volume_store
from backend.entity.service import _sees_every_definition, _visible_ids
from backend.entity.store import get_entity_store
from backend.tags.api import KIND_ENTITY, read_assignments_batch

_API_READ_VERBS = frozenset({"schema", "get", "query", "resolve", "dictionary-codes"})
_API_WRITE_VERBS = frozenset(
    {"create", "create-many", "update", "update-where", "delete", "delete-where", "upsert"}
)
_CHANNEL_VERBS = frozenset({"channel-read", "channel-write"})
_ENTITY_HEALTH_PERMS = ("entity:read", "entity:access_manage", "entity:data_read")
_SEVERITY_ORDER: dict[PillarStatus, int] = {
    "unhealthy": 0,
    "attention": 1,
    "unknown": 2,
    "healthy": 3,
}


def _window_delta(window: Window) -> timedelta:
    if window == "7d":
        return timedelta(days=7)
    if window == "24h":
        return timedelta(hours=24)
    return timedelta(hours=1)


def _probe_entity_db_ready() -> bool:
    from backend.core.config import get_settings

    if get_settings().store_backend == "memory":
        return True
    try:
        with get_entity_engine().connect():
            return True
    except Exception:  # noqa: BLE001
        return False


def viewer_for(user: UserRecord) -> Viewer:
    """Build a Viewer with visible entity ids and identity-redaction capability."""
    store = get_entity_store()
    all_entities = [
        ent for ent in store.list_all_entities() if ent.deprecated_at is None
    ]
    perms = resolve_user_permissions(user, get_role_store())
    can_manage = "entity:access_manage" in perms
    if _sees_every_definition(user) or can_manage:
        vis = frozenset(e.id for e in all_entities)
    else:
        vis = frozenset(_visible_ids(user, [e.id for e in all_entities]))
    return Viewer(
        user_id=user.id,
        visible_entity_ids=vis,
        can_see_identities=can_manage,
    )


def _build_context(
    entity_ids: list[str],
    *,
    window: Window,
    user: UserRecord | None,
) -> PillarContext:
    now = utc_now()
    since = now - _window_delta(window)
    since_day = (now - timedelta(days=30)).date()

    entity_store = get_entity_store()
    all_entities = [
        e for e in entity_store.list_all_entities() if e.deprecated_at is None
    ]
    wanted_set = set(entity_ids)
    entities = [e for e in all_entities if e.id in wanted_set]

    versions_by: dict[str, list[Any]] = {}
    current_by: dict[str, Any] = {}
    inbound_refs: dict[str, list[tuple[str, str]]] = {e.id: [] for e in entities}

    for ent in all_entities:
        cur = entity_store.current_version(ent.id)
        if ent.id in wanted_set:
            versions_by[ent.id] = entity_store.list_all_versions(ent.id)
            current_by[ent.id] = cur
        if cur is not None:
            for attr in cur.attributes:
                if attr.target_entity_id and attr.target_entity_id in wanted_set:
                    inbound_refs.setdefault(attr.target_entity_id, []).append(
                        (ent.id, ent.name)
                    )

    acc = get_access_store()
    pending_views = acc.pending_view_entity_ids(entity_ids)
    log_facts = acc.aggregate_log_facts(entity_ids, since)
    channel_links = read_channel_links(entity_ids, user=user)
    volumes = get_volume_store().list_for_entities(entity_ids, since_day=since_day)
    volumes_by: dict[str, list[Any]] = {}
    for v in volumes:
        volumes_by.setdefault(v.entity_id, []).append(v)

    counts_by: dict[str, list[LogVerbOutcomeCount]] = {}
    for c in log_facts.counts:
        counts_by.setdefault(c.entity_id, []).append(c)

    return PillarContext(
        now=now,
        entities=entities,
        versions_by_entity=versions_by,
        current_by_entity=current_by,
        pending_view_ids=pending_views,
        log_facts=log_facts,
        channel_links=channel_links,
        volumes_by_entity=volumes_by,
        inbound_refs_by_entity=inbound_refs,
        counts_by_entity=counts_by,
    )


def _evaluate_pillars(ctx: PillarContext) -> dict[str, dict[PillarName, PillarReading]]:
    per_entity: dict[str, dict[PillarName, PillarReading]] = {
        ent.id: {} for ent in ctx.entities
    }
    for reader in ALL_PILLAR_READERS:
        readings = reader.read(ctx)
        for eid, reading in readings.items():
            per_entity[eid][reader.name] = reading
    return per_entity


def _label_text(lbl: object, fallback: str | None) -> str | None:
    if lbl is None:
        return fallback
    if isinstance(lbl, str):
        return lbl
    if isinstance(lbl, dict):
        val = lbl.get("display_name") or lbl.get("account") or fallback
        return str(val) if val is not None else None
    val = getattr(lbl, "display_name", None) or getattr(lbl, "account", None) or fallback
    return str(val) if val is not None else None


def _build_consumers(
    ctx: PillarContext, *, can_see_identities: bool, limit: int = 10
) -> tuple[ConsumerUsageRow, ...]:
    actors = ctx.log_facts.actors[:limit]
    labels: dict[str, object] = {}
    if can_see_identities and actors:
        labels = user_labels([a.user_id for a in actors if a.user_id])
    rows: list[ConsumerUsageRow] = []
    for idx, actor in enumerate(actors):
        raw = ConsumerUsageRow(
            actor_key=f"{actor.user_id}:{actor.pat_id or ''}",
            user_id=actor.user_id,
            user_label=_label_text(labels.get(actor.user_id), actor.user_id),
            pat_id=actor.pat_id,
            credential_kind="pat" if actor.pat_id else "session",
            calls=actor.calls,
            errors=actor.errors,
            rows_read=actor.rows_read,
            anonymized=False,
        )
        rows.append(redact_consumer(raw, can_see_identities=can_see_identities, index=idx))
    return tuple(rows)


def assess_fleet(
    viewer: Viewer,
    *,
    window: Window = "1h",
    filters: FleetFilters | None = None,
    limit: int = 50,
    offset: int = 0,
    user: UserRecord | None = None,
) -> FleetAssessment:
    """Assess all Entities visible to the Viewer."""
    flt = filters or FleetFilters()
    entity_ids = sorted(viewer.visible_entity_ids)
    ctx = _build_context(entity_ids, window=window, user=user)
    per_entity = _evaluate_pillars(ctx)

    serving_count = 0
    not_serving_count = 0
    publish_failed_count = 0
    views_pending_count = 0

    for ent in ctx.entities:
        versions = ctx.versions_by_entity.get(ent.id, [])
        cur = ctx.current_by_entity.get(ent.id)
        lstatus = entity_list_status(ent, versions)
        if lstatus == "serving":
            serving_count += 1
        elif lstatus == "not_serving":
            not_serving_count += 1
        if cur is not None and cur.publish_status == "failed":
            publish_failed_count += 1
        if ent.id in ctx.pending_view_ids and cur is not None and cur.publish_status == "published":
            views_pending_count += 1

    # Traffic totals across all visible entities
    api_read_count = 0
    api_write_count = 0
    mcp_call_count = 0
    channel_io_count = 0
    error_count = 0
    access_pending_rejects = 0
    for c in ctx.log_facts.counts:
        if c.verb == "sql":
            mcp_call_count += c.count
        elif c.verb in _CHANNEL_VERBS:
            channel_io_count += c.count
        elif c.verb in _API_WRITE_VERBS:
            api_write_count += c.count
        elif c.verb in _API_READ_VERBS:
            api_read_count += c.count
        if c.outcome_code != OUTCOME_OK:
            error_count += c.count
            if c.outcome_code == "ENTITY_ACCESS_PENDING":
                access_pending_rejects += c.count

    # Pillar summary across visible entities
    pillar_summary: list[PillarIssueSummary] = []
    for reader in ALL_PILLAR_READERS:
        h_cnt = a_cnt = u_cnt = k_cnt = 0
        for ent in ctx.entities:
            st = per_entity[ent.id][reader.name].status
            if st == "healthy":
                h_cnt += 1
            elif st == "attention":
                a_cnt += 1
            elif st == "unhealthy":
                u_cnt += 1
            else:
                k_cnt += 1
        pillar_summary.append(
            PillarIssueSummary(
                pillar=reader.name,
                healthy_count=h_cnt,
                attention_count=a_cnt,
                unhealthy_count=u_cnt,
                unknown_count=k_cnt,
            )
        )

    tag_map = (
        read_assignments_batch(KIND_ENTITY, entity_ids)
        if flt.tag_id and entity_ids
        else {}
    )

    rows: list[EntityHealthRow] = []
    healthy_cnt = attention_cnt = unhealthy_cnt = unknown_cnt = 0
    for ent in ctx.entities:
        readings = per_entity[ent.id]
        overall = worst_status(list(readings.values()))
        if overall == "healthy":
            healthy_cnt += 1
        elif overall == "attention":
            attention_cnt += 1
        elif overall == "unhealthy":
            unhealthy_cnt += 1
        else:
            unknown_cnt += 1

        if flt.domain_id and ent.domain_id != flt.domain_id:
            continue
        if flt.tag_id:
            assigned = tag_map.get(ent.id)
            tag_ids = {t.id for t in assigned.tags} if assigned else set()
            if flt.tag_id not in tag_ids:
                continue
        if flt.pillar:
            target_status = readings[flt.pillar].status
            if flt.status and target_status != flt.status:
                continue
            if not flt.status and target_status not in ("unhealthy", "attention"):
                continue
        elif flt.status and overall != flt.status:
            continue

        ecounts = ctx.counts_by_entity.get(ent.id, [])
        req_cnt = sum(r.count for r in ecounts)
        err_cnt = sum(r.count for r in ecounts if r.outcome_code != OUTCOME_OK)
        rows.append(
            EntityHealthRow(
                entity_id=ent.id,
                name=ent.name,
                table_name=ent.table_name,
                domain_id=ent.domain_id,
                overall_status=overall,
                pillars=readings,
                request_count=req_cnt,
                error_count=err_cnt,
                p95_duration_ms=ctx.log_facts.p95_by_entity_ms.get(ent.id),
            )
        )

    rows.sort(
        key=lambda r: (
            _SEVERITY_ORDER[r.overall_status],
            -r.error_count,
            -r.request_count,
            r.name,
        )
    )
    paged_rows, total = apply_offset_page(rows, limit=limit, offset=offset)

    known_total = healthy_cnt + attention_cnt + unhealthy_cnt
    slo_attainment = round(healthy_cnt / known_total, 4) if known_total > 0 else None

    liveness = read_entity_mcp_liveness()
    idx_state = get_entity_index_store().get()
    consumers = _build_consumers(ctx, can_see_identities=viewer.can_see_identities)

    return FleetAssessment(
        window=window,
        visible_total=len(ctx.entities),
        serving_count=serving_count,
        not_serving_count=not_serving_count,
        publish_failed_count=publish_failed_count,
        views_pending_count=views_pending_count,
        healthy_count=healthy_cnt,
        attention_count=attention_cnt,
        unhealthy_count=unhealthy_cnt,
        unknown_count=unknown_cnt,
        slo_attainment=slo_attainment,
        entity_db_ready=_probe_entity_db_ready(),
        entity_mcp_status=liveness.probe_status,
        entity_mcp_inconsistent=liveness.inconsistent,
        entity_mcp_probe_target=liveness.probe_target,
        entity_index_ready=idx_state.ready,
        entity_index_written=idx_state.written,
        entity_index_failed=idx_state.failed,
        entity_index_rebuild_owed=idx_state.rebuild_owed,
        api_read_count=api_read_count,
        api_write_count=api_write_count,
        mcp_call_count=mcp_call_count,
        channel_io_count=channel_io_count,
        error_count=error_count,
        access_pending_rejects=access_pending_rejects,
        p95_duration_ms=ctx.log_facts.p95_overall_ms,
        pillar_summary=tuple(pillar_summary),
        items=tuple(paged_rows),
        total=total,
        limit=limit,
        offset=offset,
        consumers=consumers,
    )


def assess_entity(
    viewer: Viewer,
    entity_id: str,
    *,
    window: Window = "1h",
    user: UserRecord | None = None,
) -> EntityAssessment:
    """Assess a single Entity visible to the Viewer."""
    if entity_id not in viewer.visible_entity_ids:
        raise EntityNotFound(f"Business Entity {entity_id!r} not found")
    ctx = _build_context([entity_id], window=window, user=user)
    if not ctx.entities:
        raise EntityNotFound(f"Business Entity {entity_id!r} not found")
    ent = ctx.entities[0]
    readings = _evaluate_pillars(ctx)[entity_id]
    overall = worst_status(list(readings.values()))

    ecounts = ctx.counts_by_entity.get(entity_id, [])
    req_cnt = sum(r.count for r in ecounts)
    err_cnt = sum(r.count for r in ecounts if r.outcome_code != OUTCOME_OK)

    surf_map: dict[str, list[int]] = {}
    code_map: dict[str, int] = {}
    for c in ecounts:
        surf = (
            "entity_mcp"
            if c.verb == "sql"
            else ("channel" if c.verb in _CHANNEL_VERBS else "api")
        )
        se = surf_map.setdefault(surf, [0, 0])
        se[0] += c.count
        if c.outcome_code != OUTCOME_OK:
            se[1] += c.count
            code_map[c.outcome_code] = code_map.get(c.outcome_code, 0) + c.count

    by_surface = tuple(
        SurfaceBreakdown(surface=s, calls=v[0], errors=v[1])
        for s, v in sorted(surf_map.items())
    )
    top_codes = tuple(
        CodeBreakdown(code=k, count=v)
        for k, v in sorted(code_map.items(), key=lambda kv: kv[1], reverse=True)[:10]
    )

    hour_map: dict[str, list[int]] = {}
    for hb in ctx.log_facts.hourly:
        ts = format_instant(hb.hour)
        he = hour_map.setdefault(ts, [0, 0])
        he[0] += hb.calls
        he[1] += hb.errors
    series = tuple(
        TimeSeriesPoint(ts=ts, calls=v[0], errors=v[1])
        for ts, v in sorted(hour_map.items())
    )

    vol_history = tuple(
        VolumePoint(
            day=v.day.isoformat(),
            row_estimate=v.row_estimate,
            exact=v.exact,
        )
        for v in ctx.volumes_by_entity.get(entity_id, [])
    )

    links = ctx.channel_links.get(entity_id)
    lineage: list[LineageEdge] = []
    if links is not None:
        for w in links.writes:
            lineage.append(
                LineageEdge(
                    kind="channel_write",
                    target_id=w.channel_id,
                    name=w.name,
                    inaccessible=w.inaccessible,
                    schedule_interval_seconds=w.schedule_interval_seconds,
                )
            )
        for r in links.reads:
            lineage.append(
                LineageEdge(
                    kind="channel_read",
                    target_id=r.channel_id,
                    name=r.name,
                    inaccessible=r.inaccessible,
                )
            )
    for ref_eid, ref_name in ctx.inbound_refs_by_entity.get(entity_id, []):
        if ref_eid in viewer.visible_entity_ids:
            lineage.append(
                LineageEdge(
                    kind="entity_ref",
                    target_id=ref_eid,
                    name=ref_name,
                    inaccessible=False,
                )
            )

    consumers = _build_consumers(ctx, can_see_identities=viewer.can_see_identities)
    return EntityAssessment(
        window=window,
        entity_id=ent.id,
        name=ent.name,
        table_name=ent.table_name,
        domain_id=ent.domain_id,
        overall_status=overall,
        pillars=readings,
        request_count=req_cnt,
        error_count=err_cnt,
        p95_duration_ms=ctx.log_facts.p95_by_entity_ms.get(entity_id),
        by_surface=by_surface,
        top_codes=top_codes,
        series=series,
        volume_history=vol_history,
        lineage=tuple(lineage),
        consumers=consumers,
    )


def assess_entity_mcp(
    viewer: Viewer,
    *,
    window: Window = "1h",
) -> McpAssessment:
    """Assess Entity MCP endpoint liveness, tool matrix, rejections, clients, and SQL."""
    now = utc_now()
    since = now - _window_delta(window)
    liveness = read_entity_mcp_liveness()
    usage_rows = read_call_usage(surface="entity_mcp", since=since)

    total_calls = 0
    error_calls = 0
    overall_buckets = [0] * 10
    tool_acc: dict[str, dict[str, Any]] = {}
    rej_map: dict[str, int] = {}
    client_map: dict[tuple[str | None, str | None, str | None], list[int]] = {}
    sql_calls = 0
    sql_invalid_calls = 0
    validate_calls = 0

    for row in usage_rows:
        total_calls += row.call_count
        error_calls += row.error_count
        for i in range(min(10, len(row.duration_buckets))):
            overall_buckets[i] += row.duration_buckets[i]

        t_entry = tool_acc.setdefault(
            row.target,
            {"calls": 0, "errors": 0, "buckets": [0] * 10, "codes": {}},
        )
        t_entry["calls"] += row.call_count
        t_entry["errors"] += row.error_count
        for i in range(min(10, len(row.duration_buckets))):
            t_entry["buckets"][i] += row.duration_buckets[i]
        if row.outcome not in ("ok", "OK"):
            t_entry["codes"][row.outcome] = t_entry["codes"].get(row.outcome, 0) + row.call_count
            rej_map[row.outcome] = rej_map.get(row.outcome, 0) + row.call_count

        if row.target == "run_sql":
            sql_calls += row.call_count
        elif row.target == "validate_sql":
            validate_calls += row.call_count
        if row.outcome == "ENTITY_SQL_INVALID":
            sql_invalid_calls += row.call_count

        ck = (row.credential_kind, row.actor_token_id, row.user_id)
        ce = client_map.setdefault(ck, [0, 0])
        ce[0] += row.call_count
        ce[1] += row.error_count

    tools: list[McpToolMetric] = []
    for tool_name, td in sorted(tool_acc.items(), key=lambda kv: kv[1]["calls"], reverse=True):
        c_cnt = td["calls"]
        e_cnt = td["errors"]
        top_c = tuple(
            CodeBreakdown(code=k, count=v)
            for k, v in sorted(td["codes"].items(), key=lambda kv: kv[1], reverse=True)[:5]
        )
        tools.append(
            McpToolMetric(
                tool=tool_name,
                calls=c_cnt,
                errors=e_cnt,
                error_rate=round(e_cnt / c_cnt, 4) if c_cnt > 0 else 0.0,
                p95_ms=estimate_p95_from_buckets(td["buckets"]),
                top_codes=top_c,
            )
        )

    rejections = tuple(
        CodeBreakdown(code=k, count=v)
        for k, v in sorted(rej_map.items(), key=lambda kv: kv[1], reverse=True)[:12]
    )

    sorted_clients = sorted(client_map.items(), key=lambda kv: kv[1][0], reverse=True)[:20]
    labels: dict[str, object] = {}
    if viewer.can_see_identities and sorted_clients:
        uids = [k[2] for k, _ in sorted_clients if k[2]]
        if uids:
            labels = user_labels(uids)
    clients: list[ConsumerUsageRow] = []
    for idx, ((cred, tok, uid), vals) in enumerate(sorted_clients):
        raw = ConsumerUsageRow(
            actor_key=f"{cred or ''}:{tok or ''}:{uid or ''}",
            user_id=uid,
            user_label=_label_text(labels.get(uid), uid) if uid else None,
            pat_id=tok,
            credential_kind=cred,
            calls=vals[0],
            errors=vals[1],
            rows_read=0,
            anonymized=False,
        )
        clients.append(redact_consumer(raw, can_see_identities=viewer.can_see_identities, index=idx))

    # Entity-level MCP usage & SQL digests from entity_access_logs (scoped to visible entities)
    entity_ids = sorted(viewer.visible_entity_ids)
    log_facts = get_access_store().aggregate_log_facts(entity_ids, since)
    ent_store = get_entity_store()
    ent_map = {e.id: e for e in ent_store.list_all_entities() if e.deprecated_at is None}
    mcp_ent_acc: dict[str, list[int]] = {}
    for c in log_facts.counts:
        if c.verb == "sql":
            ee = mcp_ent_acc.setdefault(c.entity_id, [0, 0])
            ee[0] += c.count
            if c.outcome_code != OUTCOME_OK:
                ee[1] += c.count
    entities = tuple(
        McpEntityRank(
            entity_id=eid,
            name=ent_map[eid].name if eid in ent_map else eid,
            table_name=ent_map[eid].table_name if eid in ent_map else "",
            calls=vals[0],
            errors=vals[1],
        )
        for eid, vals in sorted(mcp_ent_acc.items(), key=lambda kv: kv[1][0], reverse=True)[:10]
    )

    sql_digests = tuple(
        McpSqlDigest(
            sql_sha256=d.sql_sha256,
            statement_summary=d.statement_summary if viewer.can_see_identities else None,
            calls=d.calls,
            errors=d.errors,
            avg_duration_ms=d.avg_duration_ms,
        )
        for d in log_facts.sql_digests
    )

    # Evaluate overall MCP status
    reasons: list[str] = []
    status: PillarStatus = "healthy"
    if liveness.probe_status == "unreachable" and not liveness.inconsistent:
        status = "unhealthy"
        reasons.append("ENTITY_MCP_UNREACHABLE")
    if any(
        t.calls >= MCP_TOOL_MIN_SAMPLES and t.error_rate >= MCP_TOOL_ERROR_RATE_UNHEALTHY
        for t in tools
    ):
        status = "unhealthy"
        reasons.append("MCP_TOOL_HIGH_ERROR_RATE")

    if liveness.inconsistent:
        if status != "unhealthy":
            status = "attention"
        reasons.append("ENTITY_MCP_PROBE_INCONSISTENT")
    sql_total = sql_calls + validate_calls
    if sql_total > 0 and (sql_invalid_calls / sql_total) >= MCP_SQL_INVALID_RATIO_ATTENTION:
        if status != "unhealthy":
            status = "attention"
        reasons.append("MCP_SQL_INVALID_HIGH")
    if any(code in MCP_ADMISSION_CODES for code in rej_map):
        if status != "unhealthy":
            status = "attention"
        reasons.append("MCP_ADMISSION_REJECTS")

    return McpAssessment(
        window=window,
        status=status,
        reasons=tuple(reasons),
        probe_status=liveness.probe_status,
        probe_target=liveness.probe_target,
        prom_up=liveness.prom_up,
        inconsistent=liveness.inconsistent,
        loop_lag_seconds=liveness.loop_lag_seconds,
        tools_list_ttl_ms=TOOLS_LIST_TTL_MS,
        total_calls=total_calls,
        error_calls=error_calls,
        p95_ms=estimate_p95_from_buckets(overall_buckets),
        tools=tuple(tools),
        rejections=rejections,
        clients=tuple(clients),
        sql_run_count=sql_calls,
        sql_digests=sql_digests,
        entities=entities,
    )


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
    viewer = viewer_for(user)
    fleet = assess_fleet(viewer, window="1h", limit=50, offset=0, user=user)
    signals: list[dict[str, Any]] = []
    if fleet.entity_mcp_inconsistent:
        signals.append(
            {
                "id": "entity_mcp_probe_inconsistent",
                "domain": "entity",
                "severity": "warning",
                "code": "ENTITY_MCP_PROBE_INCONSISTENT",
                "title": "Entity MCP readyz probe disagrees with Prometheus up",
                "meta": fleet.entity_mcp_probe_target or "/mcp/entity",
                "href": "/console/entity-monitoring?tab=mcp",
                "occurred_at": None,
            }
        )
    elif fleet.entity_mcp_status == "unreachable":
        signals.append(
            {
                "id": "entity_mcp_unreachable",
                "domain": "entity",
                "severity": "danger",
                "code": "ENTITY_MCP_UNREACHABLE",
                "title": "Entity MCP endpoint is unreachable",
                "meta": fleet.entity_mcp_probe_target or "/mcp/entity",
                "href": "/console/entity-monitoring?tab=mcp",
                "occurred_at": None,
            }
        )
    if fleet.entity_index_rebuild_owed:
        signals.append(
            {
                "id": "entity_index_rebuild_owed",
                "domain": "entity",
                "severity": "warning",
                "code": "ENTITY_INDEX_REBUILD_OWED",
                "title": "Entity semantic index rebuild owed",
                "meta": None,
                "href": "/console/entity-monitoring",
                "occurred_at": None,
            }
        )
    for row in fleet.items:
        if row.overall_status not in ("unhealthy", "attention"):
            continue
        reason = None
        for p in ("service", "freshness", "volume", "structure", "quality"):
            if row.pillars[p].status == row.overall_status and row.pillars[p].reason_code:
                reason = row.pillars[p].reason_code
                break
        signals.append(
            {
                "id": f"entity_issue_{row.entity_id}",
                "domain": "entity",
                "severity": "danger" if row.overall_status == "unhealthy" else "warning",
                "code": reason or "ENTITY_UNHEALTHY",
                "title": row.name,
                "meta": reason or row.overall_status,
                "href": f"/console/entity-monitoring/{row.entity_id}",
                "occurred_at": None,
            }
        )
    return signals
