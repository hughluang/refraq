"""Phase 1 fixed thresholds and redaction rules (internal to entity.monitoring)."""

from __future__ import annotations

from backend.entity.monitoring.types import (
    ConsumerUsageRow,
    PillarReading,
    PillarStatus,
)

# Service pillar
SERVICE_ERROR_RATE_UNHEALTHY = 0.05
SERVICE_MIN_SAMPLES = 20
SERVICE_P95_UNHEALTHY_MS = 10_000

# Freshness pillar
FRESHNESS_STALE_MULTIPLIER = 2.0

# Volume pillar
VOLUME_DROP_RATIO = 0.50

# Quality pillar
QUALITY_WRITE_FAIL_RATE_ATTENTION = 0.01

# Entity MCP thresholds
MCP_TOOL_ERROR_RATE_UNHEALTHY = 0.05
MCP_TOOL_MIN_SAMPLES = 20
MCP_SQL_INVALID_RATIO_ATTENTION = 0.30
MCP_ADMISSION_CODES = frozenset(
    {
        "ADMISSION_CAPACITY_EXCEEDED",
        "ADMISSION_ACTOR_LIMIT_EXCEEDED",
        "PLATFORM_CAPACITY_EXCEEDED",
    }
)

_STATUS_RANK: dict[PillarStatus, int] = {
    "unhealthy": 3,
    "attention": 2,
    "unknown": 1,
    "healthy": 0,
}


def worst_status(readings: list[PillarReading] | tuple[PillarReading, ...]) -> PillarStatus:
    best: PillarStatus = "healthy"
    best_rank = 0
    saw_known = False
    for r in readings:
        if r.pillar == "lineage":
            continue
        if r.status != "unknown":
            saw_known = True
        rank = _STATUS_RANK[r.status]
        if rank > best_rank:
            best_rank = rank
            best = r.status
    if not saw_known and best == "healthy":
        return "unknown"
    return best


def redact_consumer(
    row: ConsumerUsageRow, *, can_see_identities: bool, index: int
) -> ConsumerUsageRow:
    if can_see_identities:
        return row
    return ConsumerUsageRow(
        actor_key=f"actor_{index + 1}",
        user_id=None,
        user_label=f"Consumer #{index + 1}",
        pat_id=None,
        credential_kind=row.credential_kind,
        calls=row.calls,
        errors=row.errors,
        rows_read=row.rows_read,
        anonymized=True,
    )
