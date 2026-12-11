"""Prometheus + Service Event read aggregation and Console attention signals."""

from __future__ import annotations

import math
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, cast

from backend.admin.host.errors import HostSeriesUnavailable
from backend.admin.host.prometheus import PrometheusRead
from backend.admin.system_parameters import resolve_int, resolve_str
from backend.admin.system_parameters.errors import UnregisteredParameter
from backend.admin.service_health.schemas import (
    CapacityOut,
    ProcessSummaryOut,
    ProcessTrendOut,
    ServiceHealthOut,
    ServiceSeriesPointOut,
    TopCodeOut,
    TopTargetOut,
)
from backend.admin.service_health.store import get_service_event_store
from backend.admin.user_store import UserRecord
from backend.core.time import format_instant, utc_now

PROCESSES: tuple[Literal["api", "mcp", "entity_mcp"], ...] = (
    "api",
    "mcp",
    "entity_mcp",
)

SIGNAL_ERROR_RATE_THRESHOLD = 0.05
SIGNAL_MIN_CALLS_5M = 20
SIGNAL_P95_THRESHOLD_SEC = 10.0
SIGNAL_LOOP_LAG_THRESHOLD_SEC = 5.0

AccessLogReader = Callable[[str], list[dict[str, Any]]]
_access_log_reader: AccessLogReader | None = None


def bind_access_log_reader(reader: AccessLogReader | None) -> None:
    global _access_log_reader
    _access_log_reader = reader


def read_correlated_access_logs(request_id: str) -> list[dict[str, Any]]:
    return cast(AccessLogReader, _access_log_reader)(request_id)


def _finite_float(raw: object) -> float | None:
    try:
        val = float(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return val if math.isfinite(val) else None


def _instant_by_label(payload: dict, label: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for item in payload.get("data", {}).get("result", []):
        key = item.get("metric", {}).get(label)
        val_pair = item.get("value")
        if not key or not isinstance(val_pair, (list, tuple)) or len(val_pair) < 2:
            continue
        parsed = _finite_float(val_pair[1])
        if parsed is not None:
            out[str(key)] = parsed
    return out


def _range_by_label(
    payload: dict, label: str, instants: list[int]
) -> dict[str, list[ServiceSeriesPointOut]]:
    allowed = set(instants)
    raw_map: dict[str, dict[int, float | None]] = {}
    for item in payload.get("data", {}).get("result", []):
        key = item.get("metric", {}).get(label)
        if not key:
            continue
        bucket = raw_map.setdefault(str(key), {})
        for pair in item.get("values", []):
            if not isinstance(pair, (list, tuple)) or len(pair) < 2:
                continue
            ts = int(float(pair[0]))
            if ts in allowed:
                bucket[ts] = _finite_float(pair[1])
    out: dict[str, list[ServiceSeriesPointOut]] = {}
    for proc in PROCESSES:
        series_map = raw_map.get(proc, {})
        out[proc] = [
            ServiceSeriesPointOut(
                ts=format_instant(datetime.fromtimestamp(ts, tz=UTC)),
                v=series_map.get(ts),
            )
            for ts in instants
        ]
    return out


def _compute_error_rate(
    total_rps: dict[str, float], err_rps: dict[str, float], proc: str
) -> float | None:
    tot = total_rps.get(proc)
    if tot is None:
        return None
    if tot <= 0.0:
        return 0.0
    err = err_rps.get(proc, 0.0)
    return min(1.0, max(0.0, err / tot))


def _read_prom_health(
    window: Literal["1h", "24h"], prom: PrometheusRead
) -> tuple[list[ProcessSummaryOut], list[ProcessTrendOut]] | None:
    span_sec = 3600 if window == "1h" else 86400
    step = 60 if window == "1h" else 600
    end_unix = int(utc_now().replace(microsecond=0).timestamp())
    start_unix = end_unix - span_sec
    instants = list(range(start_unix, end_unix + 1, step))

    try:
        up_map = _instant_by_label(
            prom.query_instant('up{job="refraq_app"}', time=end_unix), "process"
        )
        lag_map = _instant_by_label(
            prom.query_instant('refraq_event_loop_lag_seconds{job="refraq_app"}', time=end_unix),
            "process",
        )
        rps_map = _instant_by_label(
            prom.query_instant(
                'sum by (process) (rate(refraq_http_requests_total{job="refraq_app"}[2m]))',
                time=end_unix,
            ),
            "process",
        )
        err_map = _instant_by_label(
            prom.query_instant(
                'sum by (process) (rate(refraq_http_requests_total{job="refraq_app",status_class="5xx"}[2m]))',
                time=end_unix,
            ),
            "process",
        )
        p95_map = _instant_by_label(
            prom.query_instant(
                'histogram_quantile(0.95, sum by (process, le) (rate(refraq_http_request_seconds_bucket{job="refraq_app"}[2m])))',
                time=end_unix,
            ),
            "process",
        )
        rps_series = _range_by_label(
            prom.query_range(
                'sum by (process) (rate(refraq_http_requests_total{job="refraq_app"}[2m]))',
                start=start_unix,
                end=end_unix,
                step=step,
            ),
            "process",
            instants,
        )
        err_series_raw = _range_by_label(
            prom.query_range(
                'sum by (process) (rate(refraq_http_requests_total{job="refraq_app",status_class="5xx"}[2m]))',
                start=start_unix,
                end=end_unix,
                step=step,
            ),
            "process",
            instants,
        )
        p95_series = _range_by_label(
            prom.query_range(
                'histogram_quantile(0.95, sum by (process, le) (rate(refraq_http_request_seconds_bucket{job="refraq_app"}[2m])))',
                start=start_unix,
                end=end_unix,
                step=step,
            ),
            "process",
            instants,
        )
    except HostSeriesUnavailable:
        return None

    summaries: list[ProcessSummaryOut] = []
    trends: list[ProcessTrendOut] = []
    for proc in PROCESSES:
        up_val = up_map.get(proc)
        summaries.append(
            ProcessSummaryOut(
                process=proc,
                up=(up_val >= 1.0) if up_val is not None else None,
                loop_lag_seconds=lag_map.get(proc),
                request_rate_rps=rps_map.get(proc),
                error_rate=_compute_error_rate(rps_map, err_map, proc),
                p95_seconds=p95_map.get(proc),
                event_count=0,
            )
        )
        req_pts = rps_series.get(proc, [])
        err_pts = err_series_raw.get(proc, [])
        rate_pts: list[ServiceSeriesPointOut] = []
        for idx, pt in enumerate(req_pts):
            tot = pt.v
            ev = err_pts[idx].v if idx < len(err_pts) else None
            if tot is None:
                rate_pts.append(ServiceSeriesPointOut(ts=pt.ts, v=None))
            elif tot <= 0.0:
                rate_pts.append(ServiceSeriesPointOut(ts=pt.ts, v=0.0))
            else:
                rate_pts.append(
                    ServiceSeriesPointOut(
                        ts=pt.ts, v=min(1.0, max(0.0, (ev or 0.0) / tot))
                    )
                )
        trends.append(
            ProcessTrendOut(
                process=proc,
                request_rate=req_pts,
                error_rate=rate_pts,
                p95_seconds=p95_series.get(proc, []),
            )
        )
    return summaries, trends


def read_service_health(
    window: Literal["1h", "24h"] = "1h",
    *,
    prom: PrometheusRead,
) -> ServiceHealthOut:
    since = utc_now() - (timedelta(hours=1) if window == "1h" else timedelta(hours=24))
    summary = get_service_event_store().summarize_since(since)
    events_by_proc: dict[str, int] = summary["events_by_process"]

    prom_result = _read_prom_health(window, prom)

    if prom_result is not None:
        prom_available = True
        raw_processes, trends = prom_result
        processes = [
            p.model_copy(update={"event_count": events_by_proc.get(p.process, 0)})
            for p in raw_processes
        ]
    else:
        prom_available = False
        processes = [
            ProcessSummaryOut(
                process=proc,
                up=None,
                loop_lag_seconds=None,
                request_rate_rps=None,
                error_rate=None,
                p95_seconds=None,
                event_count=events_by_proc.get(proc, 0),
            )
            for proc in PROCESSES
        ]
        trends = [
            ProcessTrendOut(process=proc, request_rate=[], error_rate=[], p95_seconds=[])
            for proc in PROCESSES
        ]

    return ServiceHealthOut(
        window=window,
        prometheus_available=prom_available,
        processes=processes,
        trends=trends,
        top_codes=[TopCodeOut(**item) for item in summary["top_codes"]],
        top_targets=[TopTargetOut(**item) for item in summary["top_targets"]],
        capacity=_capacity(prom, prom_available=prom_available),
    )


def _request_budget_ms() -> int:
    try:
        return resolve_int("entity_request_budget_ms").value
    except UnregisteredParameter:
        return 25_000


def _lane_mode() -> str:
    try:
        return resolve_str("entity_query_lane_mode").value
    except UnregisteredParameter:
        return "observe"


def _capacity(prom: PrometheusRead, *, prom_available: bool) -> CapacityOut:
    from backend.core.read_gate import get_reader_gate
    from backend.core.runtime import get_runtime_capacity

    cap = get_runtime_capacity()
    occupied, share, slow = get_reader_gate().snapshot()
    checkout: float | None = None
    rejects: list[TopCodeOut] = []
    if prom_available:
        end_unix = int(utc_now().replace(microsecond=0).timestamp())
        try:
            checkout_raw = prom.query_instant(
                "histogram_quantile(0.95, sum by (le) "
                "(rate(refraq_db_pool_checkout_wait_seconds_bucket[5m])))",
                time=end_unix,
            )
            checkout = _first_prom_value(checkout_raw)
            if checkout is not None:
                checkout = checkout * 1000
            reject_raw = prom.query_instant(
                "sum by (code) (increase(refraq_capacity_rejects_total[1h]))",
                time=end_unix,
            )
            rejects = _reject_codes(reject_raw)
        except HostSeriesUnavailable:
            checkout = None
            rejects = []
    return CapacityOut(
        threads=cap.thread_tokens,
        api_workers=cap.api_workers,
        derived_api_workers=cap.derived_api_workers,
        fast_pool_size=cap.reader_fast_pool_size,
        derived_fast_pool_size=cap.derived_fast_pool_size,
        slow_pool_size=cap.reader_slow_pool_size,
        reader_occupied=occupied,
        slow_occupied=slow,
        share_limit=share,
        target_read_rps=cap.target_read_rps,
        target_p95_ms=cap.target_p95_ms,
        active_query_budget=cap.active_query_budget,
        pgbouncer_pool_size=cap.pgbouncer_pool_size,
        request_budget_ms=_request_budget_ms(),
        lane_mode=_lane_mode(),
        checkout_wait_p95_ms=checkout,
        rejects=rejects,
    )


def _first_prom_value(payload: dict[str, Any]) -> float | None:
    result = payload.get("data", {}).get("result", [])
    if not isinstance(result, list) or not result:
        return None
    value = result[0].get("value")
    if not isinstance(value, list) or len(value) < 2:
        return None
    return _finite_float(value[1])


def _reject_codes(payload: dict[str, Any]) -> list[TopCodeOut]:
    result = payload.get("data", {}).get("result", [])
    if not isinstance(result, list):
        return []
    found: list[TopCodeOut] = []
    for item in result:
        if not isinstance(item, dict):
            continue
        metric = item.get("metric")
        value = item.get("value")
        if not isinstance(metric, dict) or not isinstance(value, list) or len(value) < 2:
            continue
        count = _finite_float(value[1])
        code = metric.get("code")
        if count is None or not isinstance(code, str) or count <= 0:
            continue
        found.append(TopCodeOut(code=code, count=int(count)))
    found.sort(key=lambda item: item.count, reverse=True)
    return found


def collect_service_health_signals(
    _user: UserRecord,
    perms: frozenset[str],
    *,
    prom: PrometheusRead,
) -> list[dict[str, Any]]:
    if "host:read" not in perms:
        return []
    end_unix = int(utc_now().replace(microsecond=0).timestamp())
    return _evaluate_signals(prom, end_unix)


def _evaluate_signals(prom: PrometheusRead, end_unix: int) -> list[dict[str, Any]]:
    up_map = _instant_by_label(
        prom.query_instant('up{job="refraq_app"}', time=end_unix), "process"
    )
    lag_map = _instant_by_label(
        prom.query_instant('refraq_event_loop_lag_seconds{job="refraq_app"}', time=end_unix),
        "process",
    )
    calls_5m = _instant_by_label(
        prom.query_instant(
            'sum by (process) (increase(refraq_http_requests_total{job="refraq_app"}[5m]))',
            time=end_unix,
        ),
        "process",
    )
    err_5m = _instant_by_label(
        prom.query_instant(
            'sum by (process) (increase(refraq_http_requests_total{job="refraq_app",status_class="5xx"}[5m]))',
            time=end_unix,
        ),
        "process",
    )
    mcp_calls_5m = _instant_by_label(
        prom.query_instant(
            'sum by (surface) (increase(refraq_mcp_tool_calls_total{job="refraq_app"}[5m]))',
            time=end_unix,
        ),
        "surface",
    )
    mcp_err_5m = _instant_by_label(
        prom.query_instant(
            'sum by (surface) (increase(refraq_mcp_tool_calls_total{job="refraq_app",outcome!="ok"}[5m]))',
            time=end_unix,
        ),
        "surface",
    )
    p95_map = _instant_by_label(
        prom.query_instant(
            'histogram_quantile(0.95, sum by (process, le) (rate(refraq_http_request_seconds_bucket{job="refraq_app"}[5m])))',
            time=end_unix,
        ),
        "process",
    )

    signals: list[dict[str, Any]] = []
    for proc in PROCESSES:
        if proc in up_map and up_map[proc] < 1.0:
            signals.append(
                {
                    "id": f"service_down:{proc}",
                    "domain": "host",
                    "severity": "danger",
                    "code": "PROCESS_DOWN",
                    "title": f"{proc} metrics scrape failed",
                    "meta": "up=0",
                    "href": "/console/services",
                    "occurred_at": None,
                }
            )
        lag = lag_map.get(proc)
        if lag is not None and lag >= SIGNAL_LOOP_LAG_THRESHOLD_SEC:
            signals.append(
                {
                    "id": f"loop_lag:{proc}",
                    "domain": "host",
                    "severity": "danger",
                    "code": "EVENT_LOOP_LAG",
                    "title": f"{proc} event loop lag",
                    "meta": f"{lag:.1f}s",
                    "href": "/console/services",
                    "occurred_at": None,
                }
            )
        tot = calls_5m.get(proc, 0.0)
        err = err_5m.get(proc, 0.0)
        if tot >= SIGNAL_MIN_CALLS_5M and (err / tot) >= SIGNAL_ERROR_RATE_THRESHOLD:
            signals.append(
                {
                    "id": f"http_error_rate:{proc}",
                    "domain": "host",
                    "severity": "danger",
                    "code": "HIGH_ERROR_RATE",
                    "title": f"{proc} 5xx error rate",
                    "meta": f"{(err / tot) * 100:.1f}%",
                    "href": "/console/services",
                    "occurred_at": None,
                }
            )
        p95 = p95_map.get(proc)
        if p95 is not None and p95 >= SIGNAL_P95_THRESHOLD_SEC:
            signals.append(
                {
                    "id": f"high_p95:{proc}",
                    "domain": "host",
                    "severity": "warning",
                    "code": "HIGH_LATENCY_P95",
                    "title": f"{proc} p95 latency",
                    "meta": f"{p95:.1f}s",
                    "href": "/console/services",
                    "occurred_at": None,
                }
            )

    tot = mcp_calls_5m.get("entity_mcp", 0.0)
    err = mcp_err_5m.get("entity_mcp", 0.0)
    if tot >= SIGNAL_MIN_CALLS_5M and (err / tot) >= SIGNAL_ERROR_RATE_THRESHOLD:
        signals.append(
            {
                "id": "mcp_error_rate:entity_mcp",
                "domain": "host",
                "severity": "danger",
                "code": "MCP_HIGH_ERROR_RATE",
                "title": "entity_mcp tool error rate",
                "meta": f"{(err / tot) * 100:.1f}%",
                "href": "/console/services",
                "occurred_at": None,
            }
        )
    return signals
