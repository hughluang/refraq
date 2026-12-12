"""Internal and published types for Entity Monitoring."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from backend.admin.service_health import OutcomeClass
from backend.entity.monitoring.advice import IndexAdvice

Window = Literal["1h", "24h", "7d"]
AccessVerb = Literal[
    "schema",
    "dictionary-codes",
    "get",
    "query",
    "create",
    "create-many",
    "update",
    "delete",
    "update-where",
    "delete-where",
    "upsert",
    "resolve",
    "sql",
    "preview",
    "channel-read",
    "channel-write",
    "read",
    "write",
]
PillarName = Literal[
    "service",
    "freshness",
    "volume",
    "structure",
    "quality",
    "lineage",
]
PillarStatus = Literal["healthy", "attention", "unhealthy", "unknown"]


@dataclass(frozen=True, slots=True)
class Viewer:
    user_id: str
    visible_entity_ids: frozenset[str]
    can_see_identities: bool


@dataclass(frozen=True, slots=True)
class FleetFilters:
    pillar: PillarName | None = None
    status: PillarStatus | None = None
    domain_id: str | None = None
    tag_id: str | None = None


@dataclass(frozen=True, slots=True)
class EvidenceLink:
    kind: Literal["access_logs", "service_events"]
    entity_id: str | None = None
    outcome: str | None = None
    code: str | None = None
    surface: str | None = None


@dataclass(frozen=True, slots=True)
class PillarReading:
    pillar: PillarName
    status: PillarStatus
    sli_value: float | int | str | None = None
    sli_unit: str | None = None
    reason_code: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)
    evidence: EvidenceLink | None = None


@dataclass(frozen=True, slots=True)
class PillarIssueSummary:
    pillar: PillarName
    healthy_count: int
    attention_count: int
    unhealthy_count: int
    unknown_count: int


@dataclass(frozen=True, slots=True)
class EntityHealthRow:
    entity_id: str
    name: str
    table_name: str
    domain_id: str | None
    overall_status: PillarStatus
    pillars: dict[PillarName, PillarReading]
    request_count: int
    error_count: int
    service_errors: int
    caller_rejects: int
    p95_duration_ms: int | None


@dataclass(frozen=True, slots=True)
class ConsumerUsageRow:
    actor_key: str
    user_id: str | None
    user_label: str | None
    pat_id: str | None
    credential_kind: str | None
    calls: int
    errors: int
    rows_read: int
    anonymized: bool = False


@dataclass(frozen=True, slots=True)
class FleetAssessment:
    window: Window
    visible_total: int
    serving_count: int
    not_serving_count: int
    publish_failed_count: int
    views_pending_count: int
    healthy_count: int
    attention_count: int
    unhealthy_count: int
    unknown_count: int
    slo_attainment: float | None
    entity_db_ready: bool
    entity_mcp_status: Literal["ready", "unreachable", "in_process"]
    entity_mcp_inconsistent: bool
    entity_mcp_probe_target: str | None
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
    p95_duration_ms: int | None
    pillar_summary: tuple[PillarIssueSummary, ...]
    items: tuple[EntityHealthRow, ...]
    total: int
    limit: int
    offset: int
    consumers: tuple[ConsumerUsageRow, ...]


@dataclass(frozen=True, slots=True)
class TimeSeriesPoint:
    ts: str
    calls: int
    errors: int


@dataclass(frozen=True, slots=True)
class VolumePoint:
    day: str
    row_estimate: int
    exact: bool


@dataclass(frozen=True, slots=True)
class CodeBreakdown:
    code: str
    count: int
    classification: OutcomeClass


@dataclass(frozen=True, slots=True)
class SurfaceBreakdown:
    surface: str
    calls: int
    errors: int
    service_errors: int
    caller_rejects: int


@dataclass(frozen=True, slots=True)
class LineageEdge:
    kind: Literal["channel_write", "channel_read", "entity_ref"]
    target_id: str
    name: str | None
    inaccessible: bool = False
    schedule_interval_seconds: int | None = None


@dataclass(frozen=True, slots=True)
class EntityAssessment:
    window: Window
    entity_id: str
    name: str
    table_name: str
    domain_id: str | None
    overall_status: PillarStatus
    pillars: dict[PillarName, PillarReading]
    request_count: int
    error_count: int
    service_errors: int
    caller_rejects: int
    p95_duration_ms: int | None
    by_surface: tuple[SurfaceBreakdown, ...]
    top_codes: tuple[CodeBreakdown, ...]
    series: tuple[TimeSeriesPoint, ...]
    volume_history: tuple[VolumePoint, ...]
    lineage: tuple[LineageEdge, ...]
    consumers: tuple[ConsumerUsageRow, ...]
    index_advice: tuple[IndexAdvice, ...] = ()


@dataclass(frozen=True, slots=True)
class McpToolMetric:
    tool: str
    calls: int
    errors: int
    error_rate: float
    p95_ms: int | None
    top_codes: tuple[CodeBreakdown, ...]
    service_errors: int
    caller_rejects: int
    service_error_rate: float
    caller_reject_rate: float


@dataclass(frozen=True, slots=True)
class McpSqlDigest:
    sql_sha256: str
    statement_summary: str | None
    calls: int
    errors: int
    avg_duration_ms: int | None


@dataclass(frozen=True, slots=True)
class McpEntityRank:
    entity_id: str
    name: str
    table_name: str
    calls: int
    errors: int


@dataclass(frozen=True, slots=True)
class McpAssessment:
    window: Window
    status: PillarStatus
    reasons: tuple[str, ...]
    probe_status: Literal["ready", "unreachable", "in_process"]
    probe_target: str | None
    prom_up: bool | None
    inconsistent: bool
    loop_lag_seconds: float | None
    tools_list_ttl_ms: int
    total_calls: int
    error_calls: int
    service_errors: int
    caller_rejects: int
    p95_ms: int | None
    tools: tuple[McpToolMetric, ...]
    rejections: tuple[CodeBreakdown, ...]
    clients: tuple[ConsumerUsageRow, ...]
    sql_run_count: int
    sql_digests: tuple[McpSqlDigest, ...]
    entities: tuple[McpEntityRank, ...]
