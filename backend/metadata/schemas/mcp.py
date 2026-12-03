"""HTTP shapes for the current User's MCP catalog.

Each tool is a catalog `McpToolSpec`, including `execution` (`read` or `write`).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from backend.metadata.mcp_catalog import Capability, McpToolSpec


class McpCatalogResponse(BaseModel):
    public_path: str
    tools: list[McpToolSpec]


class MetadataServiceSloOut(BaseModel):
    availability_target: float
    latency_target_ms: int
    attainment: float | None = None
    error_budget_remaining: float
    budget_exhausted: bool
    latency_compliant: bool | None = None


class MetadataSeriesPointOut(BaseModel):
    ts: str
    calls: int
    service_errors: int
    caller_rejects: int


class MetadataCodeCountOut(BaseModel):
    code: str
    count: int
    classification: Literal["service", "caller"]


class MetadataTargetMetricOut(BaseModel):
    surface: str
    target: str
    calls: int
    service_errors: int
    caller_rejects: int
    service_error_rate: float
    caller_reject_rate: float
    p95_ms: int | None = None
    top_codes: list[MetadataCodeCountOut]


class MetadataCapabilityMetricOut(BaseModel):
    capability: Capability
    calls: int
    service_errors: int
    caller_rejects: int
    service_error_rate: float
    caller_reject_rate: float
    p95_ms: int | None = None
    targets: list[MetadataTargetMetricOut]


class MetadataClientUsageOut(BaseModel):
    actor_key: str
    user_id: str | None = None
    user_label: str | None = None
    pat_id: str | None = None
    credential_kind: str | None = None
    calls: int
    errors: int
    service_errors: int
    caller_rejects: int
    anonymized: bool = False


class VectorErrorCountOut(BaseModel):
    reason: str
    count: int


class EmbeddingDependencyHealthOut(BaseModel):
    vector_searches: int
    lexical_searches: int
    vector_ratio: float | None = None
    neighbor_embed_p95_ms: int | None = None
    vector_errors: list[VectorErrorCountOut]


class AdmissionRejectCountOut(BaseModel):
    code: str
    count: int


class AdmissionDependencyHealthOut(BaseModel):
    slots_occupied: int | None = None
    slots_limit: int | None = None
    rejects: list[AdmissionRejectCountOut]


class VectorIndexHealthOut(BaseModel):
    search_mode: Literal["vector", "lexical"]
    index_ready: bool
    objects_written: int
    objects_failed: int
    columns_written: int
    columns_failed: int
    rebuild_owed: bool
    failure_summary: str | None = None


class MetadataDependenciesHealthOut(BaseModel):
    mcp_probe_status: Literal["ready", "unreachable", "in_process"]
    mcp_probe_target: str | None = None
    mcp_prom_up: bool | None = None
    mcp_inconsistent: bool
    mcp_loop_lag_seconds: float | None = None
    prom_available: bool
    index: VectorIndexHealthOut
    embedding_service: EmbeddingDependencyHealthOut | None = None
    admission: AdmissionDependencyHealthOut | None = None


class MetadataServiceHealthResponse(BaseModel):
    window: Literal["1h", "24h", "7d"]
    status: Literal["healthy", "attention", "unhealthy"]
    reasons: list[str]
    total_calls: int
    service_errors: int
    caller_rejects: int
    service_error_rate: float
    caller_reject_rate: float
    p95_ms: int | None = None
    slo: MetadataServiceSloOut
    series: list[MetadataSeriesPointOut]
    capabilities: list[MetadataCapabilityMetricOut]
    top_codes: list[MetadataCodeCountOut]
    clients: list[MetadataClientUsageOut]
    dependencies: MetadataDependenciesHealthOut
