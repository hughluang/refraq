"""Shapes returned by Channel Monitoring. Callers do not import pillar modules."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

PillarName = Literal["runs", "cadence", "checkpoint", "admission"]
PillarStatus = Literal["healthy", "attention", "unhealthy", "unknown"]
WindowName = Literal["24h", "7d", "30d"]

PILLAR_ORDER: tuple[PillarName, ...] = ("runs", "cadence", "checkpoint", "admission")
STATUS_RANK = {"unhealthy": 0, "attention": 1, "healthy": 2, "unknown": 3}


@dataclass(frozen=True, slots=True)
class PillarReading:
    pillar: PillarName
    status: PillarStatus
    reason_code: str
    issue_since: datetime | None = None
    evidence_href: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class EntityLink:
    entity_id: str
    role: str
    name: str
    status: str


def worst_status(readings: list[PillarReading]) -> PillarStatus:
    """Worst status that applies. Unknown does not pull a channel down."""
    ranked = [item.status for item in readings if item.status != "unknown"]
    if not ranked:
        return "unknown"
    return min(ranked, key=lambda status: STATUS_RANK[status])


def primary_reading(readings: list[PillarReading]) -> PillarReading | None:
    """The reading an operator should see first."""
    actionable = [item for item in readings if item.status in ("unhealthy", "attention")]
    if not actionable:
        return None
    order = {name: index for index, name in enumerate(PILLAR_ORDER)}
    actionable.sort(
        key=lambda item: (
            STATUS_RANK[item.status],
            order[item.pillar],
            item.issue_since or datetime.max.replace(tzinfo=timezone.utc),
        )
    )
    return actionable[0]
