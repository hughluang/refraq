"""Entity Monitoring assessment implementation (exposed via 3 assess_* functions)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from backend.admin.permissions import ENTITY_MONITORING_PERMISSIONS
from backend.admin.service_health import redact_actors, summarize_call_usage
from backend.admin.subjects import user_labels
from backend.admin.user_store import UserRecord
from backend.core.memo import SingleFlightMemo
from backend.core.pagination import apply_offset_page
from backend.core.time import format_instant, utc_now
from backend.entity.access.alignment import pending_view_entity_ids
from backend.entity.access.records import (
    OUTCOME_OK,
    WRITE_VERBS,
    ActorUsageCount,
    LogVerbOutcomeCount,
    MonitoringFleetFacts,
    infer_surface,
)
from backend.entity.access.store import get_access_store
from backend.entity.channel_links import read_channel_links
from backend.entity.embed_jobs.index_state import get_entity_index_store
from backend.entity.table_port import get_entity_table_port
from backend.entity.errors import EntityNotFound
from backend.entity.liveness import read_entity_mcp_liveness
from backend.entity.mcp.catalog import TOOLS_LIST_TTL_MS
from backend.entity.monitoring.pillars import PILLAR_NAMES, PillarContext, evaluate_pillars
from backend.entity.monitoring.policy import (
    MCP_ADMISSION_CODES,
    MCP_SQL_INVALID_RATIO_ATTENTION,
    MCP_TOOL_ERROR_RATE_UNHEALTHY,
    MCP_TOOL_MIN_SAMPLES,
    classify_entity_outcome,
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
from backend.entity.management.authorization import request_permissions
from backend.entity.service import _visible_ids
from backend.entity.store import get_entity_store
from backend.jobs.store import get_job_store
from backend.tags.api import KIND_ENTITY, read_assignments_batch

_MONITORING_PATH = "/console/monitoring/entities"
_FLEET_MEMO_TTL_SECONDS = 15.0
_fleet_memo = SingleFlightMemo(_FLEET_MEMO_TTL_SECONDS)
_SEVERITY_ORDER: dict[PillarStatus, int] = {
    "unhealthy": 0,
    "attention": 1,
    "unknown": 2,
    "healthy": 3,
}


def resolve_log_time_bounds(
    window: Window | None,
    since: datetime | None,
    until: datetime | None,
    now: datetime,
) -> tuple[datetime | None, datetime | None]:
    """Lower and upper bounds for an access-log page.

    An explicit ``since`` or ``until`` wins and ``window`` is ignored. When
    both are omitted, the lower bound is ``now`` minus ``window`` (default
    ``1h``) and the upper bound stays open.
    """
    if since is not None or until is not None:
        return since, until
    chosen: Window = window or "1h"
    return now - _window_delta(chosen), None


def _window_delta(window: Window) -> timedelta:
    if window == "7d":
        return timedelta(days=7)
    if window == "24h":
        return timedelta(hours=24)
    return timedelta(hours=1)


def viewer_for(user: UserRecord) -> Viewer:
    """Build a Viewer with visible entity ids and identity-redaction capability."""
    store = get_entity_store()
    all_entities = [
        ent for ent in store.list_all_entities() if ent.deprecated_at is None
    ]
    perms = request_permissions(user)
    can_read_logs = "entity:access_log_read" in perms
    if can_read_logs:
        vis = frozenset(e.id for e in all_entities)
    else:
        vis = frozenset(_visible_ids(user, [e.id for e in all_entities]))
    return Viewer(
        user_id=user.id,
        visible_entity_ids=vis,
        can_see_identities=can_read_logs,
    )


def _build_context(
    entity_ids: list[str],
    *,
    now: datetime,
    user: UserRecord | None,
    counts: tuple[LogVerbOutcomeCount, ...],
    p95_by_entity: dict[str, int],
    last_write: dict[str, datetime],
) -> PillarContext:
    since_day = (now - timedelta(days=30)).date()

    entity_store = get_entity_store()
    all_entities = [
        e for e in entity_store.list_all_entities() if e.deprecated_at is None
    ]
    wanted_set = set(entity_ids)
    entities = [e for e in all_entities if e.id in wanted_set]

    all_entity_ids = [e.id for e in all_entities]
    all_current = entity_store.current_versions(all_entity_ids)
    versions_by = entity_store.versions_for(entity_ids)
    current_by: dict[str, Any] = {}
    inbound_refs: dict[str, list[tuple[str, str]]] = {e.id: [] for e in entities}

    for ent in all_entities:
        cur = all_current.get(ent.id)
        if ent.id in wanted_set:
            current_by[ent.id] = cur
        if cur is not None:
            for attr in cur.attributes:
                if attr.target_entity_id and attr.target_entity_id in wanted_set:
                    inbound_refs.setdefault(attr.target_entity_id, []).append(
                        (ent.id, ent.name)
                    )

    pending_views = pending_view_entity_ids(entities, versions_by)
    channel_links = read_channel_links(entity_ids, user=user)
    volumes = get_volume_store().list_for_entities(entity_ids, since_day=since_day)
    volumes_by: dict[str, list[Any]] = {}
    for v in volumes:
        volumes_by.setdefault(v.entity_id, []).append(v)

    counts_by: dict[str, list[LogVerbOutcomeCount]] = {}
    for c in counts:
        counts_by.setdefault(c.entity_id, []).append(c)

    return PillarContext(
        now=now,
        entities=entities,
        versions_by_entity=versions_by,
        current_by_entity=current_by,
        pending_view_ids=pending_views,
        p95_by_entity_ms=p95_by_entity,
        last_write_ok_by_entity=last_write,
        channel_links=channel_links,
        volumes_by_entity=volumes_by,
        inbound_refs_by_entity=inbound_refs,
        counts_by_entity=counts_by,
        reconcile_jobs=_reconcile_job_statuses(versions_by),
    )


def _reconcile_job_statuses(versions_by: dict[str, list[Any]]) -> dict[str, str]:
    job_ids: list[str] = []
    for versions in versions_by.values():
        for version in versions:
            job_id = getattr(version, "latest_reconcile_job_id", None)
            if job_id:
                job_ids.append(job_id)
    jobs = get_job_store().get_many(job_ids)
    return {job_id: job.status for job_id, job in jobs.items()}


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
    actors: tuple[ActorUsageCount, ...], *, can_see_identities: bool
) -> tuple[ConsumerUsageRow, ...]:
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


_FleetEvaluation = tuple[
    PillarContext, MonitoringFleetFacts, dict[str, dict[PillarName, PillarReading]]
]


def _evaluate_fleet(
    entity_ids: list[str],
    window: Window,
    user: UserRecord | None,
) -> _FleetEvaluation:
    key = (
        user.id if user is not None else None,
        "channel:read" in request_permissions(user),
        window,
        frozenset(entity_ids),
    )

    def _compute() -> _FleetEvaluation:
        now = utc_now()
        facts = get_access_store().fleet_monitoring_facts(
            entity_ids, since=now - _window_delta(window)
        )
        ctx = _build_context(
            entity_ids,
            now=now,
            user=user,
            counts=facts.counts,
            p95_by_entity=facts.p95_by_entity_ms,
            last_write=facts.last_write_ok_by_entity,
        )
        return ctx, facts, evaluate_pillars(ctx)

    return _fleet_memo.get(key, _compute)


def _split_outcome_counts(rows: list[LogVerbOutcomeCount]) -> tuple[int, int, int]:
    """Return calls, service errors, and caller rejects. ``ok`` is neither."""
    calls = 0
    service_errors = 0
    caller_rejects = 0
    for row in rows:
        calls += row.count
        if row.outcome_code == OUTCOME_OK:
            continue
        if classify_entity_outcome(row.outcome_code) == "caller":
            caller_rejects += row.count
        else:
            service_errors += row.count
    return calls, service_errors, caller_rejects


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
    ctx, facts, per_entity = _evaluate_fleet(entity_ids, window, user)

    serving_count = 0
    not_serving_count = 0
    publish_failed_count = 0
    views_pending_count = 0

    for ent in ctx.entities:
        structure = per_entity[ent.id]["structure"]
        lifecycle = structure.detail.get("lifecycle")
        if lifecycle == "serving":
            serving_count += 1
        elif lifecycle == "not_serving":
            not_serving_count += 1
        if structure.detail.get("publish_failed"):
            publish_failed_count += 1
        if structure.detail.get("views_pending"):
            views_pending_count += 1

    # Traffic totals across all visible entities
    api_read_count = 0
    api_write_count = 0
    mcp_call_count = 0
    channel_io_count = 0
    error_count = 0
    service_errors = 0
    caller_rejects = 0
    access_pending_rejects = 0
    for c in facts.counts:
        surf = c.surface or infer_surface(c.verb)
        if surf == "entity_mcp":
            mcp_call_count += c.count
        elif surf == "channel":
            channel_io_count += c.count
        elif c.verb in WRITE_VERBS:
            api_write_count += c.count
        else:
            api_read_count += c.count
        if c.outcome_code != OUTCOME_OK:
            error_count += c.count
            if classify_entity_outcome(c.outcome_code) == "caller":
                caller_rejects += c.count
            else:
                service_errors += c.count
            if c.outcome_code == "ENTITY_ACCESS_PENDING":
                access_pending_rejects += c.count

    # Pillar summary across visible entities
    pillar_summary: list[PillarIssueSummary] = []
    for name in PILLAR_NAMES:
        h_cnt = a_cnt = u_cnt = k_cnt = 0
        for ent in ctx.entities:
            st = per_entity[ent.id][name].status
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
                pillar=name,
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
            if not flt.status and target_status == "healthy":
                continue
        elif flt.status and overall != flt.status:
            continue

        ecounts = ctx.counts_by_entity.get(ent.id, [])
        req_cnt, svc_cnt, caller_cnt = _split_outcome_counts(ecounts)
        rows.append(
            EntityHealthRow(
                entity_id=ent.id,
                name=ent.name,
                table_name=ent.table_name,
                domain_id=ent.domain_id,
                overall_status=overall,
                pillars=readings,
                request_count=req_cnt,
                error_count=svc_cnt + caller_cnt,
                service_errors=svc_cnt,
                caller_rejects=caller_cnt,
                p95_duration_ms=ctx.p95_by_entity_ms.get(ent.id),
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
    consumers = _build_consumers(
        facts.actors, can_see_identities=viewer.can_see_identities
    )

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
        entity_db_ready=get_entity_table_port().probe_ready(),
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
        service_errors=service_errors,
        caller_rejects=caller_rejects,
        access_pending_rejects=access_pending_rejects,
        p95_duration_ms=facts.p95_overall_ms,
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
    now = utc_now()
    facts = get_access_store().entity_monitoring_facts(
        entity_id, since=now - _window_delta(window)
    )
    ctx = _build_context(
        [entity_id],
        now=now,
        user=user,
        counts=facts.counts,
        p95_by_entity={entity_id: facts.p95_ms} if facts.p95_ms is not None else {},
        last_write=(
            {entity_id: facts.last_write_at} if facts.last_write_at is not None else {}
        ),
    )
    if not ctx.entities:
        raise EntityNotFound(f"Business Entity {entity_id!r} not found")
    ent = ctx.entities[0]
    readings = evaluate_pillars(ctx)[entity_id]
    overall = worst_status(list(readings.values()))

    ecounts = ctx.counts_by_entity.get(entity_id, [])
    req_cnt, svc_cnt, caller_cnt = _split_outcome_counts(ecounts)

    surf_map: dict[str, list[int]] = {}
    code_map: dict[str, int] = {}
    for c in ecounts:
        surf = c.surface or infer_surface(c.verb)
        se = surf_map.setdefault(surf, [0, 0, 0])
        se[0] += c.count
        if c.outcome_code == OUTCOME_OK:
            continue
        if classify_entity_outcome(c.outcome_code) == "caller":
            se[2] += c.count
        else:
            se[1] += c.count
        code_map[c.outcome_code] = code_map.get(c.outcome_code, 0) + c.count

    by_surface = tuple(
        SurfaceBreakdown(
            surface=s,
            calls=v[0],
            errors=v[1] + v[2],
            service_errors=v[1],
            caller_rejects=v[2],
        )
        for s, v in sorted(surf_map.items())
    )
    top_codes = tuple(
        CodeBreakdown(
            code=k,
            count=v,
            classification=classify_entity_outcome(k),
        )
        for k, v in sorted(code_map.items(), key=lambda kv: kv[1], reverse=True)[:10]
    )

    series = tuple(
        TimeSeriesPoint(ts=format_instant(bucket.hour), calls=bucket.calls, errors=bucket.errors)
        for bucket in facts.hourly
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

    consumers = _build_consumers(
        facts.actors, can_see_identities=viewer.can_see_identities
    )
    from backend.entity.lifecycle import latest_published_of
    from backend.entity.monitoring.advice import advise_indexes
    from backend.entity.store import get_entity_store
    from backend.entity.table_name import published_attributes

    published = latest_published_of(get_entity_store().list_all_versions(entity_id))
    advice = advise_indexes(
        entity_id,
        published_attributes(published) if published is not None else [],
    )
    return EntityAssessment(
        window=window,
        entity_id=ent.id,
        name=ent.name,
        table_name=ent.table_name,
        domain_id=ent.domain_id,
        overall_status=overall,
        pillars=readings,
        request_count=req_cnt,
        error_count=svc_cnt + caller_cnt,
        service_errors=svc_cnt,
        caller_rejects=caller_cnt,
        p95_duration_ms=facts.p95_ms,
        by_surface=by_surface,
        top_codes=top_codes,
        series=series,
        volume_history=vol_history,
        lineage=tuple(lineage),
        consumers=consumers,
        index_advice=advice,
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
    usage = summarize_call_usage(
        "entity_mcp",
        since,
        until=now,
        classify=classify_entity_outcome,
    )

    sql_calls = 0
    validate_calls = 0
    tools: list[McpToolMetric] = []
    for t in usage.by_target:
        if t.target == "run_sql":
            sql_calls += t.calls
        elif t.target == "validate_sql":
            validate_calls += t.calls
        tools.append(
            McpToolMetric(
                tool=t.target,
                calls=t.calls,
                errors=t.errors,
                error_rate=t.error_rate,
                p95_ms=t.p95_ms,
                top_codes=tuple(
                    CodeBreakdown(
                        code=k,
                        count=v,
                        classification=classify_entity_outcome(k),
                    )
                    for k, v in t.top_codes
                ),
                service_errors=t.service_errors,
                caller_rejects=t.caller_rejects,
                service_error_rate=t.service_error_rate,
                caller_reject_rate=t.caller_reject_rate,
            )
        )

    code_map = dict(usage.codes)
    sql_invalid_calls = code_map.get("ENTITY_SQL_INVALID", 0)
    rejections = tuple(
        CodeBreakdown(code=k, count=v, classification=classify_entity_outcome(k))
        for k, v in usage.codes[:12]
    )

    clients = tuple(
        ConsumerUsageRow(
            actor_key=a.actor_key,
            user_id=a.user_id,
            user_label=a.user_label,
            pat_id=a.pat_id,
            credential_kind=a.credential_kind,
            calls=a.calls,
            errors=a.errors,
            rows_read=0,
            anonymized=a.anonymized,
        )
        for a in redact_actors(
            usage.actors[:20],
            reveal=viewer.can_see_identities,
            label_lookup=user_labels,
        )
    )

    # Entity-level MCP usage & SQL digests from entity_access_logs (scoped to visible entities)
    entity_ids = sorted(viewer.visible_entity_ids)
    log_facts = get_access_store().mcp_monitoring_facts(entity_ids, since=since)
    ent_store = get_entity_store()
    ent_map = {e.id: e for e in ent_store.list_all_entities() if e.deprecated_at is None}
    entities = tuple(
        McpEntityRank(
            entity_id=row.entity_id,
            name=ent_map[row.entity_id].name if row.entity_id in ent_map else row.entity_id,
            table_name=(
                ent_map[row.entity_id].table_name if row.entity_id in ent_map else ""
            ),
            calls=row.calls,
            errors=row.errors,
        )
        for row in log_facts.entities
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
        t.calls >= MCP_TOOL_MIN_SAMPLES
        and t.service_error_rate >= MCP_TOOL_ERROR_RATE_UNHEALTHY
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
    if any(code in MCP_ADMISSION_CODES for code, _ in usage.codes):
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
        total_calls=usage.total,
        error_calls=usage.errors,
        service_errors=usage.service_errors,
        caller_rejects=usage.caller_rejects,
        p95_ms=usage.p95_ms,
        tools=tuple(tools),
        rejections=rejections,
        clients=clients,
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
    if not any(p in perms for p in ENTITY_MONITORING_PERMISSIONS):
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
                "href": f"{_MONITORING_PATH}?tab=mcp",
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
                "href": f"{_MONITORING_PATH}?tab=mcp",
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
                "href": _MONITORING_PATH,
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
                "href": f"{_MONITORING_PATH}/{row.entity_id}",
                "occurred_at": None,
            }
        )
    return signals
