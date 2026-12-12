"""Pydantic schemas for Entity Monitoring and Access Log HTTP adapters."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from backend.admin.service_health import OutcomeClass

PillarNameOut = Literal[
    "service",
    "freshness",
    "volume",
    "structure",
    "quality",
    "lineage",
]
PillarStatusOut = Literal["healthy", "attention", "unhealthy", "unknown"]


class EvidenceLinkOut(BaseModel):
    kind: Literal["access_logs", "service_events"]
    entity_id: str | None = None
    outcome: str | None = None
    code: str | None = None
    surface: str | None = None


class PillarReadingOut(BaseModel):
    pillar: PillarNameOut
    status: PillarStatusOut
    sli_value: float | int | str | None = None
    sli_unit: str | None = None
    reason_code: str | None = None
    detail: dict[str, Any]
    evidence: EvidenceLinkOut | None = None


class PillarIssueSummaryOut(BaseModel):
    pillar: PillarNameOut
    healthy_count: int
    attention_count: int
    unhealthy_count: int
    unknown_count: int


class EntityHealthRowOut(BaseModel):
    entity_id: str
    name: str
    table_name: str
    domain_id: str | None = None
    overall_status: PillarStatusOut
    pillars: dict[PillarNameOut, PillarReadingOut]
    request_count: int
    error_count: int
    service_errors: int
    caller_rejects: int
    p95_duration_ms: int | None = None


class ConsumerUsageOut(BaseModel):
    actor_key: str
    user_id: str | None = None
    user_label: str | None = None
    pat_id: str | None = None
    credential_kind: str | None = None
    calls: int
    errors: int
    rows_read: int
    anonymized: bool = False


class FleetMonitoringResponse(BaseModel):
    window: Literal["1h", "24h", "7d"]
    visible_total: int
    serving_count: int
    not_serving_count: int
    publish_failed_count: int
    views_pending_count: int
    healthy_count: int
    attention_count: int
    unhealthy_count: int
    unknown_count: int
    slo_attainment: float | None = None
    entity_db_ready: bool
    entity_mcp_status: Literal["ready", "unreachable", "in_process"]
    entity_mcp_inconsistent: bool
    entity_mcp_probe_target: str | None = None
    entity_index_ready: bool
    entity_index_written: int
    entity_index_failed: int
    entity_index_rebuild_owed: bool
    api_read_count: int
    api_write_count: int
    mcp_call_count: int
    channel_io_count: int
    error_count: int
    service_errors: int
    caller_rejects: int
    access_pending_rejects: int
    p95_duration_ms: int | None = None
    pillar_summary: list[PillarIssueSummaryOut]
    items: list[EntityHealthRowOut]
    total: int
    limit: int
    offset: int
    consumers: list[ConsumerUsageOut]


class TimeSeriesPointOut(BaseModel):
    ts: str
    calls: int
    errors: int


class VolumePointOut(BaseModel):
    day: str
    row_estimate: int
    exact: bool


class CodeBreakdownOut(BaseModel):
    code: str
    count: int
    classification: OutcomeClass


class SurfaceBreakdownOut(BaseModel):
    surface: str
    calls: int
    errors: int
    service_errors: int
    caller_rejects: int


class LineageEdgeOut(BaseModel):
    kind: Literal["channel_write", "channel_read", "entity_ref"]
    target_id: str
    name: str | None = None
    inaccessible: bool = False
    schedule_interval_seconds: int | None = None


class IndexAdviceOut(BaseModel):
    field: str
    op: str
    pattern: str
    calls: int


class EntityMonitoringResponse(BaseModel):
    window: Literal["1h", "24h", "7d"]
    entity_id: str
    name: str
    table_name: str
    domain_id: str | None = None
    overall_status: PillarStatusOut
    pillars: dict[PillarNameOut, PillarReadingOut]
    request_count: int
    error_count: int
    service_errors: int
    caller_rejects: int
    p95_duration_ms: int | None = None
    by_surface: list[SurfaceBreakdownOut]
    top_codes: list[CodeBreakdownOut]
    series: list[TimeSeriesPointOut]
    volume_history: list[VolumePointOut]
    lineage: list[LineageEdgeOut]
    consumers: list[ConsumerUsageOut]
    index_advice: list[IndexAdviceOut] = Field(default_factory=list)


class McpToolMetricOut(BaseModel):
    tool: str
    calls: int
    errors: int
    error_rate: float
    p95_ms: int | None = None
    top_codes: list[CodeBreakdownOut]
    service_errors: int
    caller_rejects: int
    service_error_rate: float
    caller_reject_rate: float


class McpSqlDigestOut(BaseModel):
    sql_sha256: str
    statement_summary: str | None = None
    calls: int
    errors: int
    avg_duration_ms: int | None = None


class McpEntityRankOut(BaseModel):
    entity_id: str
    name: str
    table_name: str
    calls: int
    errors: int


class McpMonitoringResponse(BaseModel):
    window: Literal["1h", "24h", "7d"]
    status: PillarStatusOut
    reasons: list[str]
    probe_status: Literal["ready", "unreachable", "in_process"]
    probe_target: str | None = None
    prom_up: bool | None = None
    inconsistent: bool
    loop_lag_seconds: float | None = None
    tools_list_ttl_ms: int
    total_calls: int
    error_calls: int
    service_errors: int
    caller_rejects: int
    p95_ms: int | None = None
    tools: list[McpToolMetricOut]
    rejections: list[CodeBreakdownOut]
    clients: list[ConsumerUsageOut]
    sql_run_count: int
    sql_digests: list[McpSqlDigestOut]
    entities: list[McpEntityRankOut]


class EntityAccessLogItemOut(BaseModel):
    id: str
    created_at: str
    entity_id: str
    entity_name: str | None = None
    table_name: str | None = None
    verb: str
    outcome_code: str
    duration_ms: int | None = None
    row_count: int | None = None
    user_id: str
    user_label: str | None = None
    pat_id: str | None = None
    request_id: str | None = None
    view_name: str | None = None


class EntityAccessLogPageOut(BaseModel):
    items: list[EntityAccessLogItemOut]
    total: int
    limit: int
    offset: int


class EntityAccessLogDetailOut(EntityAccessLogItemOut):
    effective_grant_ids: list[str]
    narrowing: dict[str, Any] | None = None
    policy_revision: int
    preview_subject_user_id: str | None = None
    sql_sha256: str | None = None
    statement_summary: str | None = None
