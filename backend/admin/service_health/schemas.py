"""Pydantic response schemas for Console Service Health endpoints."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class ServiceSeriesPointOut(BaseModel):
    ts: str
    v: float | None


class ProcessSummaryOut(BaseModel):
    process: Literal["api", "mcp", "entity_mcp"]
    up: bool | None
    loop_lag_seconds: float | None
    request_rate_rps: float | None
    error_rate: float | None
    p95_seconds: float | None
    event_count: int


class ProcessTrendOut(BaseModel):
    process: Literal["api", "mcp", "entity_mcp"]
    request_rate: list[ServiceSeriesPointOut]
    error_rate: list[ServiceSeriesPointOut]
    p95_seconds: list[ServiceSeriesPointOut]


class TopCodeOut(BaseModel):
    code: str
    count: int


class TopTargetOut(BaseModel):
    process: str
    surface: str
    target: str
    count: int
    max_duration_ms: int


class CapacityOut(BaseModel):
    threads: int
    api_workers: int
    derived_api_workers: int
    fast_pool_size: int
    derived_fast_pool_size: int
    slow_pool_size: int
    reader_occupied: int
    slow_occupied: int
    share_limit: int
    target_read_rps: int
    target_p95_ms: int
    active_query_budget: int
    pgbouncer_pool_size: int
    request_budget_ms: int
    lane_mode: str
    checkout_wait_p95_ms: float | None = None
    rejects: list[TopCodeOut] = []


class ServiceHealthOut(BaseModel):
    window: Literal["1h", "24h"]
    prometheus_available: bool
    processes: list[ProcessSummaryOut]
    trends: list[ProcessTrendOut]
    top_codes: list[TopCodeOut]
    top_targets: list[TopTargetOut]
    capacity: CapacityOut | None = None


class ServiceEventOut(BaseModel):
    id: str
    created_at: str
    request_id: str
    process: str
    surface: str
    route_or_tool: str
    method: str | None
    status_code: int | None
    user_id: str | None
    actor_token_id: str | None
    code: str
    message: str | None
    duration_ms: int


class ServiceEventsPageOut(BaseModel):
    items: list[ServiceEventOut]
    total: int
    limit: int
    offset: int


class EntityAccessCorrelationOut(BaseModel):
    id: str
    created_at: str
    entity_id: str
    verb: str
    outcome_code: str
    duration_ms: int | None
    row_count: int | None
    pat_id: str | None
    view_name: str | None


class ServiceEventDetailOut(BaseModel):
    request_id: str
    events: list[ServiceEventOut]
    entity_access_logs: list[EntityAccessCorrelationOut]
