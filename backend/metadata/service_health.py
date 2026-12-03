"""Deep module for Metadata external service health, SLOs, dependencies, and signals."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Literal

import httpx

from backend.admin.host.errors import HostSeriesUnavailable
from backend.admin.host.prometheus import PrometheusRead
from backend.admin.permissions import permissions_include
from backend.admin.service_health import (
    AdminProcessLiveness,
    ProcessLivenessSnapshot,
    SloReading,
    redact_actors,
    slo_attainment,
    summarize_call_usage,
)
from backend.admin.subjects import user_labels
from backend.admin.user_store import UserRecord
from backend.core.time import format_instant, utc_now
from backend.metadata.catalog.embedding import embedding_configured
from backend.metadata.catalog.index_state import get_catalog_index_store
from backend.metadata.mcp_catalog import (
    CAPABILITY_ORDER,
    HTTP_CAPABILITIES,
    Capability,
    capability_for_target,
    classify_outcome,
)

__all__ = [
    "MetadataServiceAssessment",
    "MetadataViewer",
    "SLO_AVAILABILITY_TARGET",
    "SLO_LATENCY_TARGET_MS",
    "assess_metadata_service",
    "collect_metadata_service_signals",
    "viewer_for_metadata",
]

Window = Literal["1h", "24h", "7d"]
ServiceStatus = Literal["healthy", "attention", "unhealthy"]

SLO_AVAILABILITY_TARGET = 0.995
SLO_LATENCY_TARGET_MS = 2_000
SERVICE_ERROR_RATE_UNHEALTHY = 0.05
SERVICE_MIN_SAMPLES = 20

_ADMISSION_CODES = frozenset(
    {
        "ADMISSION_CAPACITY_EXCEEDED",
        "ADMISSION_ACTOR_LIMIT_EXCEEDED",
        "PLATFORM_CAPACITY_EXCEEDED",
    }
)

_DANGER_REASONS = frozenset(
    {
        "METADATA_MCP_UNREACHABLE",
        "METADATA_SERVICE_HIGH_ERROR_RATE",
        "METADATA_SLO_BUDGET_EXHAUSTED",
    }
)


@dataclass(frozen=True, slots=True)
class MetadataViewer:
    user_id: str
    can_see_identities: bool


def viewer_for_metadata(user: UserRecord, perms: frozenset[str]) -> MetadataViewer:
    return MetadataViewer(
        user_id=user.id,
        can_see_identities=permissions_include(perms, "host:read"),
    )


@dataclass(frozen=True, slots=True)
class MetadataSeriesPoint:
    ts: str
    calls: int
    service_errors: int
    caller_rejects: int


@dataclass(frozen=True, slots=True)
class MetadataCodeCount:
    code: str
    count: int
    classification: Literal["service", "caller"]


@dataclass(frozen=True, slots=True)
class MetadataTargetMetric:
    surface: str
    target: str
    calls: int
    service_errors: int
    caller_rejects: int
    service_error_rate: float
    caller_reject_rate: float
    p95_ms: int | None
    top_codes: tuple[MetadataCodeCount, ...]


@dataclass(frozen=True, slots=True)
class MetadataCapabilityMetric:
    capability: Capability
    calls: int
    service_errors: int
    caller_rejects: int
    service_error_rate: float
    caller_reject_rate: float
    p95_ms: int | None
    targets: tuple[MetadataTargetMetric, ...]


@dataclass(frozen=True, slots=True)
class MetadataClientUsage:
    actor_key: str
    user_id: str | None
    user_label: str | None
    pat_id: str | None
    credential_kind: str | None
    calls: int
    errors: int
    service_errors: int
    caller_rejects: int
    anonymized: bool


@dataclass(frozen=True, slots=True)
class VectorErrorCount:
    reason: str
    count: int


@dataclass(frozen=True, slots=True)
class EmbeddingDependencyHealth:
    vector_searches: int
    lexical_searches: int
    vector_ratio: float | None
    neighbor_embed_p95_ms: int | None
    vector_errors: tuple[VectorErrorCount, ...]


@dataclass(frozen=True, slots=True)
class AdmissionRejectCount:
    code: str
    count: int


@dataclass(frozen=True, slots=True)
class AdmissionDependencyHealth:
    slots_occupied: int | None
    slots_limit: int | None
    rejects: tuple[AdmissionRejectCount, ...]


@dataclass(frozen=True, slots=True)
class VectorIndexHealth:
    search_mode: Literal["vector", "lexical"]
    index_ready: bool
    objects_written: int
    objects_failed: int
    columns_written: int
    columns_failed: int
    rebuild_owed: bool
    failure_summary: str | None


@dataclass(frozen=True, slots=True)
class MetadataDependenciesHealth:
    mcp_probe_status: Literal["ready", "unreachable", "in_process"]
    mcp_probe_target: str | None
    mcp_prom_up: bool | None
    mcp_inconsistent: bool
    mcp_loop_lag_seconds: float | None
    prom_available: bool
    index: VectorIndexHealth
    embedding_service: EmbeddingDependencyHealth | None
    admission: AdmissionDependencyHealth | None


@dataclass(frozen=True, slots=True)
class MetadataServiceAssessment:
    window: Window
    status: ServiceStatus
    reasons: tuple[str, ...]
    total_calls: int
    service_errors: int
    caller_rejects: int
    service_error_rate: float
    caller_reject_rate: float
    p95_ms: int | None
    slo: SloReading
    series: tuple[MetadataSeriesPoint, ...]
    capabilities: tuple[MetadataCapabilityMetric, ...]
    top_codes: tuple[MetadataCodeCount, ...]
    clients: tuple[MetadataClientUsage, ...]
    dependencies: MetadataDependenciesHealth


def _window_delta(window: Window) -> timedelta:
    if window == "7d":
        return timedelta(days=7)
    if window == "24h":
        return timedelta(hours=24)
    return timedelta(hours=1)


def _finite_float(raw: object) -> float | None:
    try:
        val = float(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return val if math.isfinite(val) else None


def _scalar_value(payload: dict[str, Any]) -> float | None:
    for item in payload.get("data", {}).get("result", []):
        pair = item.get("value")
        if isinstance(pair, (list, tuple)) and len(pair) >= 2:
            val = _finite_float(pair[1])
            if val is not None:
                return val
    return None


def _by_label_counts(payload: dict[str, Any], label: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for item in payload.get("data", {}).get("result", []):
        key = item.get("metric", {}).get(label)
        pair = item.get("value")
        if not key or not isinstance(pair, (list, tuple)) or len(pair) < 2:
            continue
        val = _finite_float(pair[1])
        if val is not None and val > 0:
            out[str(key)] = int(round(val))
    return out


def _read_prom_dependencies(
    prom: PrometheusRead | None,
    *,
    window: Window,
    end_unix: int,
) -> tuple[bool, EmbeddingDependencyHealth | None, AdmissionDependencyHealth | None]:
    if prom is None:
        return False, None, None
    span = window
    try:
        vec_res = prom.query_instant(
            f'sum(increase(refraq_catalog_search_hybrid_total{{job="refraq_app",outcome="vector"}}[{span}]))',
            time=end_unix,
        )
        lex_res = prom.query_instant(
            f'sum(increase(refraq_catalog_search_hybrid_total{{job="refraq_app",outcome="lexical"}}[{span}]))',
            time=end_unix,
        )
        vec_err_res = prom.query_instant(
            f'sum by (reason) (increase(refraq_catalog_search_vector_errors_total{{job="refraq_app"}}[{span}]))',
            time=end_unix,
        )
        embed_p95_res = prom.query_instant(
            f'histogram_quantile(0.95, sum by (le) (rate(refraq_catalog_neighbor_seconds_bucket{{job="refraq_app",step="embed"}}[{span}])))',
            time=end_unix,
        )
        slots_occ_res = prom.query_instant(
            'sum(refraq_admission_slots_occupied{job="refraq_app"})',
            time=end_unix,
        )
        slots_lim_res = prom.query_instant(
            'sum(refraq_admission_slots_limit{job="refraq_app"})',
            time=end_unix,
        )
        rejects_res = prom.query_instant(
            f'sum by (code) (increase(refraq_capacity_rejects_total{{job="refraq_app"}}[{span}]))',
            time=end_unix,
        )
    except (HostSeriesUnavailable, httpx.HTTPError):
        return False, None, None

    vec_n = int(round(_scalar_value(vec_res) or 0.0))
    lex_n = int(round(_scalar_value(lex_res) or 0.0))
    total_searches = vec_n + lex_n
    vec_ratio = round(vec_n / total_searches, 4) if total_searches > 0 else None

    p95_sec = _scalar_value(embed_p95_res)
    embed_p95_ms = int(round(p95_sec * 1000)) if p95_sec is not None else None

    vec_errs = tuple(
        VectorErrorCount(reason=k, count=v)
        for k, v in sorted(_by_label_counts(vec_err_res, "reason").items(), key=lambda kv: kv[1], reverse=True)
    )
    emb_health = EmbeddingDependencyHealth(
        vector_searches=vec_n,
        lexical_searches=lex_n,
        vector_ratio=vec_ratio,
        neighbor_embed_p95_ms=embed_p95_ms,
        vector_errors=vec_errs,
    )

    occ_val = _scalar_value(slots_occ_res)
    lim_val = _scalar_value(slots_lim_res)
    rejects = tuple(
        AdmissionRejectCount(code=k, count=v)
        for k, v in sorted(_by_label_counts(rejects_res, "code").items(), key=lambda kv: kv[1], reverse=True)
    )
    adm_health = AdmissionDependencyHealth(
        slots_occupied=int(round(occ_val)) if occ_val is not None else None,
        slots_limit=int(round(lim_val)) if lim_val is not None else None,
        rejects=rejects,
    )
    return True, emb_health, adm_health


def _evaluate_status(
    *,
    liveness: ProcessLivenessSnapshot,
    total_calls: int,
    service_error_rate: float,
    p95_ms: int | None,
    slo: SloReading,
    index: VectorIndexHealth,
    emb_health: EmbeddingDependencyHealth | None,
    adm_health: AdmissionDependencyHealth | None,
    codes: tuple[MetadataCodeCount, ...],
) -> tuple[ServiceStatus, tuple[str, ...]]:
    unhealthy_reasons: list[str] = []
    attention_reasons: list[str] = []

    if liveness.probe_status == "unreachable" and not liveness.inconsistent:
        unhealthy_reasons.append("METADATA_MCP_UNREACHABLE")
    if total_calls >= SERVICE_MIN_SAMPLES and service_error_rate >= SERVICE_ERROR_RATE_UNHEALTHY:
        unhealthy_reasons.append("METADATA_SERVICE_HIGH_ERROR_RATE")
    if slo.budget_exhausted:
        unhealthy_reasons.append("METADATA_SLO_BUDGET_EXHAUSTED")

    if liveness.inconsistent:
        attention_reasons.append("METADATA_MCP_PROBE_INCONSISTENT")
    if index.search_mode == "lexical":
        attention_reasons.append("METADATA_SEARCH_LEXICAL_FALLBACK")
    if index.rebuild_owed:
        attention_reasons.append("CATALOG_INDEX_REBUILD_OWED")
    if index.objects_failed > 0 or index.columns_failed > 0:
        attention_reasons.append("CATALOG_INDEX_PARTIAL")
    if p95_ms is not None and p95_ms > SLO_LATENCY_TARGET_MS:
        attention_reasons.append("METADATA_HIGH_LATENCY_P95")

    has_admission_reject = bool(adm_health and adm_health.rejects) or any(
        c.code in _ADMISSION_CODES for c in codes
    )
    if has_admission_reject:
        attention_reasons.append("METADATA_ADMISSION_REJECTS")
    if emb_health and emb_health.vector_errors:
        attention_reasons.append("METADATA_EMBEDDING_ERRORS")

    reasons = tuple(unhealthy_reasons + attention_reasons)
    if unhealthy_reasons:
        return "unhealthy", reasons
    if attention_reasons:
        return "attention", reasons
    return "healthy", ()


def assess_metadata_service(
    viewer: MetadataViewer,
    window: Window = "1h",
    *,
    prom: PrometheusRead | None,
    liveness: ProcessLivenessSnapshot,
) -> MetadataServiceAssessment:
    """Assess Metadata external service health (MCP + HTTP), SLOs, capabilities, and dependencies."""
    now = utc_now()
    since = now - _window_delta(window)
    surface_map = {
        "metadata_mcp": None,
        "api": HTTP_CAPABILITIES.keys(),
    }
    usage = summarize_call_usage(
        surface_map,
        since,
        classify=classify_outcome,
        until=now,
    )

    if window == "7d":
        slo_usage = usage
    else:
        slo_usage = summarize_call_usage(
            surface_map,
            now - timedelta(days=7),
            classify=classify_outcome,
            until=now,
        )
    slo = slo_attainment(
        slo_usage,
        availability_target=SLO_AVAILABILITY_TARGET,
        latency_target_ms=SLO_LATENCY_TARGET_MS,
    )

    cap_targets: dict[Capability, list[MetadataTargetMetric]] = {
        cap: [] for cap in CAPABILITY_ORDER
    }
    for t in usage.by_target:
        cap = capability_for_target(t.surface, t.target)
        cap_targets[cap].append(
            MetadataTargetMetric(
                surface=t.surface,
                target=t.target,
                calls=t.calls,
                service_errors=t.service_errors,
                caller_rejects=t.caller_rejects,
                service_error_rate=t.service_error_rate,
                caller_reject_rate=t.caller_reject_rate,
                p95_ms=t.p95_ms,
                top_codes=tuple(
                    MetadataCodeCount(
                        code=k, count=v, classification=classify_outcome(k)
                    )
                    for k, v in t.top_codes
                ),
            )
        )

    capabilities: list[MetadataCapabilityMetric] = []
    for cap in CAPABILITY_ORDER:
        tgts = cap_targets[cap]
        c_calls = sum(x.calls for x in tgts)
        c_svc = sum(x.service_errors for x in tgts)
        c_cal = sum(x.caller_rejects for x in tgts)
        p95_vals = [x.p95_ms for x in tgts if x.p95_ms is not None]
        capabilities.append(
            MetadataCapabilityMetric(
                capability=cap,
                calls=c_calls,
                service_errors=c_svc,
                caller_rejects=c_cal,
                service_error_rate=round(c_svc / c_calls, 4) if c_calls > 0 else 0.0,
                caller_reject_rate=round(c_cal / c_calls, 4) if c_calls > 0 else 0.0,
                p95_ms=max(p95_vals) if p95_vals else None,
                targets=tuple(tgts),
            )
        )

    top_codes = tuple(
        MetadataCodeCount(code=k, count=v, classification=classify_outcome(k))
        for k, v in usage.codes[:12]
    )

    clients = tuple(
        MetadataClientUsage(
            actor_key=a.actor_key,
            user_id=a.user_id,
            user_label=a.user_label,
            pat_id=a.pat_id,
            credential_kind=a.credential_kind,
            calls=a.calls,
            errors=a.errors,
            service_errors=a.service_errors,
            caller_rejects=a.caller_rejects,
            anonymized=a.anonymized,
        )
        for a in redact_actors(
            usage.actors[:20],
            reveal=viewer.can_see_identities,
            label_lookup=user_labels,
        )
    )

    series = tuple(
        MetadataSeriesPoint(
            ts=format_instant(pt.hour),
            calls=pt.calls,
            service_errors=pt.service_errors,
            caller_rejects=pt.caller_rejects,
        )
        for pt in usage.hourly
    )

    idx = get_catalog_index_store().get()
    emb_ok = embedding_configured()
    index_health = VectorIndexHealth(
        search_mode="vector" if (emb_ok and idx.ready) else "lexical",
        index_ready=idx.ready,
        objects_written=idx.objects_written,
        objects_failed=idx.objects_failed,
        columns_written=idx.columns_written,
        columns_failed=idx.columns_failed,
        rebuild_owed=idx.rebuild_owed,
        failure_summary=idx.failure_summary,
    )

    end_unix = int(now.replace(microsecond=0).timestamp())
    prom_available, emb_health, adm_health = _read_prom_dependencies(
        prom, window=window, end_unix=end_unix
    )

    total_calls = usage.total
    svc_err_rate = round(usage.service_errors / total_calls, 4) if total_calls > 0 else 0.0
    cal_rej_rate = round(usage.caller_rejects / total_calls, 4) if total_calls > 0 else 0.0

    status, reasons = _evaluate_status(
        liveness=liveness,
        total_calls=total_calls,
        service_error_rate=svc_err_rate,
        p95_ms=usage.p95_ms,
        slo=slo,
        index=index_health,
        emb_health=emb_health,
        adm_health=adm_health,
        codes=top_codes,
    )

    return MetadataServiceAssessment(
        window=window,
        status=status,
        reasons=reasons,
        total_calls=total_calls,
        service_errors=usage.service_errors,
        caller_rejects=usage.caller_rejects,
        service_error_rate=svc_err_rate,
        caller_reject_rate=cal_rej_rate,
        p95_ms=usage.p95_ms,
        slo=slo,
        series=series,
        capabilities=tuple(capabilities),
        top_codes=top_codes,
        clients=clients,
        dependencies=MetadataDependenciesHealth(
            mcp_probe_status=liveness.probe_status,
            mcp_probe_target=liveness.probe_target,
            mcp_prom_up=liveness.prom_up,
            mcp_inconsistent=liveness.inconsistent,
            mcp_loop_lag_seconds=liveness.loop_lag_seconds,
            prom_available=prom_available,
            index=index_health,
            embedding_service=emb_health,
            admission=adm_health,
        ),
    )


_SIGNAL_TITLES = {
    "METADATA_MCP_UNREACHABLE": "Metadata MCP is unreachable",
    "METADATA_SERVICE_HIGH_ERROR_RATE": "Metadata service error rate is high",
    "METADATA_SLO_BUDGET_EXHAUSTED": "Metadata SLO error budget is exhausted",
    "METADATA_MCP_PROBE_INCONSISTENT": "Metadata MCP probe disagrees with Prometheus",
    "METADATA_SEARCH_LEXICAL_FALLBACK": "Metadata search fell back to lexical",
    "CATALOG_INDEX_REBUILD_OWED": "Catalog vector index rebuild is owed",
    "CATALOG_INDEX_PARTIAL": "Catalog vector index rebuild partially failed",
    "METADATA_HIGH_LATENCY_P95": "Metadata P95 latency is above target",
    "METADATA_ADMISSION_REJECTS": "Metadata admission rejected callers",
    "METADATA_EMBEDDING_ERRORS": "Embedding service reported errors",
}


def collect_metadata_service_signals(
    user: UserRecord,
    perms: frozenset[str],
    *,
    prom: PrometheusRead | None = None,
    liveness: ProcessLivenessSnapshot | None = None,
) -> list[dict[str, Any]]:
    """Derive home Console attention signals directly from assess_metadata_service."""
    if not (permissions_include(perms, "metadata:read") or permissions_include(perms, "host:read")):
        return []
    snap = liveness if liveness is not None else AdminProcessLiveness().probe("mcp")
    assessment = assess_metadata_service(
        viewer_for_metadata(user, perms),
        window="1h",
        prom=prom,
        liveness=snap,
    )
    signals: list[dict[str, Any]] = []
    for reason in assessment.reasons:
        severity = "danger" if reason in _DANGER_REASONS else "warning"
        href = (
            "/console/catalog"
            if reason in {"CATALOG_INDEX_REBUILD_OWED", "CATALOG_INDEX_PARTIAL"}
            else "/console/services/metadata"
        )
        signals.append(
            {
                "id": f"metadata_service:{reason.lower()}",
                "domain": "metadata",
                "severity": severity,
                "code": reason,
                "title": _SIGNAL_TITLES[reason],
                "meta": None,
                "href": href,
                "occurred_at": None,
            }
        )
    return signals
