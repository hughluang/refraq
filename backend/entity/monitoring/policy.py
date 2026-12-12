"""Phase 1 fixed thresholds and redaction rules (internal to entity.monitoring)."""

from __future__ import annotations

from backend.admin.service_health import OutcomeClass
from backend.entity.monitoring.types import (
    ConsumerUsageRow,
    PillarReading,
    PillarStatus,
)
from backend.entity.state import fold_pillar_health, health_from_status, status_of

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

# Caller rejects do not burn the Service SLI. Serving, admission, timeout,
# and unknown codes stay service errors (including ENTITY_NOT_SERVING and
# ENTITY_ACCESS_PENDING).
_CALLER_EXACT_CODES = frozenset(
    {
        "ENTITY_ROW_CONFLICT",
        "ENTITY_ROW_WRITE_FAILED",
        "ENTITY_ROW_LIMIT_EXCEEDED",
        "ENTITY_SQL_CANCELLED",
        "ENTITY_ACCESS_WRITE_DENIED",
        "ENTITY_ACCESS_COMBINATION_LIMIT",
        "ENTITY_DEPRECATED",
    }
)
_CALLER_SUFFIXES = (
    "_INVALID",
    "_NOT_FOUND",
    "_REQUIRED",
    "_UNSUPPORTED",
)


def classify_entity_outcome(code: str) -> OutcomeClass:
    """Classify one Entity outcome code as a caller reject or a service error."""
    normalized = (code or "").strip().upper()
    if normalized.startswith("AUTH_"):
        return "caller"
    if normalized in _CALLER_EXACT_CODES:
        return "caller"
    if normalized.endswith(_CALLER_SUFFIXES):
        return "caller"
    return "service"

def worst_status(readings: list[PillarReading] | tuple[PillarReading, ...]) -> PillarStatus:
    """Worst known scored pillar. Unknown is missing evidence and does not outrank healthy."""
    folded = fold_pillar_health(
        health_from_status(item.status, item.reason_code)
        for item in readings
        if item.pillar != "lineage"
    )
    status, _reason = status_of(folded)
    return status  # type: ignore[return-value]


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
