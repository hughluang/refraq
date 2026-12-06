"""Internal pillar readers for Entity Monitoring."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from statistics import median
from typing import Any

from backend.entity.access.records import (
    OUTCOME_OK,
    WRITE_VERBS,
    LogAggregateFacts,
    LogVerbOutcomeCount,
)
from backend.entity.channel_links import EntityChannelLinkSummary
from backend.entity.monitoring.policy import (
    FRESHNESS_STALE_MULTIPLIER,
    QUALITY_WRITE_FAIL_RATE_ATTENTION,
    SERVICE_ERROR_RATE_UNHEALTHY,
    SERVICE_MIN_SAMPLES,
    SERVICE_P95_UNHEALTHY_MS,
    VOLUME_DROP_RATIO,
)
from backend.entity.monitoring.types import (
    EvidenceLink,
    PillarName,
    PillarReading,
    PillarStatus,
)
from backend.entity.monitoring.volume import VolumeSnapshotRecord
from backend.entity.state import derive_entity_state, status_of

SERVICE_CLIENT_ERROR_CODES = frozenset(
    {
        "REQUEST_INVALID",
        "ENTITY_ROW_INVALID",
        "ENTITY_ROW_NOT_FOUND",
        "ENTITY_ROW_CONFLICT",
        "ENTITY_ROW_WRITE_FAILED",
        "ENTITY_ROW_LIMIT_EXCEEDED",
        "ENTITY_SQL_INVALID",
        "ENTITY_ACCESS_WRITE_DENIED",
        "ENTITY_CHANGE_LOG_QUERY_UNSUPPORTED",
        "ENTITY_NOT_FOUND",
        "ENTITY_NOT_SERVING",
    }
)


@dataclass(frozen=True, slots=True)
class PillarContext:
    now: datetime
    entities: list[Any]
    versions_by_entity: dict[str, list[Any]]
    current_by_entity: dict[str, Any]
    pending_view_ids: set[str]
    log_facts: LogAggregateFacts
    channel_links: dict[str, EntityChannelLinkSummary]
    volumes_by_entity: dict[str, list[VolumeSnapshotRecord]]
    inbound_refs_by_entity: dict[str, list[tuple[str, str]]]
    counts_by_entity: dict[str, list[LogVerbOutcomeCount]]
    reconcile_jobs: dict[str, str] = field(default_factory=dict)



def _read_service(ctx: PillarContext) -> dict[str, PillarReading]:
    out: dict[str, PillarReading] = {}
    for ent in ctx.entities:
        rows = ctx.counts_by_entity.get(ent.id, [])
        total = sum(r.count for r in rows)
        errors = sum(
            r.count
            for r in rows
            if r.outcome_code != OUTCOME_OK
            and r.outcome_code not in SERVICE_CLIENT_ERROR_CODES
        )
        err_rate = (errors / total) if total > 0 else 0.0
        p95 = ctx.log_facts.p95_by_entity_ms.get(ent.id)
        pending_views = ent.id in ctx.pending_view_ids

        status: PillarStatus = "healthy"
        reason: str | None = None
        if total == 0:
            status = "unknown"
            reason = "NO_TRAFFIC"
        elif total >= SERVICE_MIN_SAMPLES and err_rate >= SERVICE_ERROR_RATE_UNHEALTHY:
            status = "unhealthy"
            reason = "HIGH_ERROR_RATE"
        elif p95 is not None and p95 >= SERVICE_P95_UNHEALTHY_MS:
            status = "unhealthy"
            reason = "HIGH_LATENCY_P95"
        elif errors > 0:
            status = "attention"
            reason = "ERRORS_OBSERVED"

        out[ent.id] = PillarReading(
            pillar="service",
            status=status,
            sli_value=round(err_rate, 4),
            sli_unit="ratio",
            reason_code=reason,
            detail={
                "calls": total,
                "errors": errors,
                "p95_ms": p95,
                "views_pending": pending_views,
            },
            evidence=EvidenceLink(
                kind="access_logs",
                entity_id=ent.id,
                outcome="error" if errors > 0 else None,
            ),
        )
    return out



def _read_freshness(ctx: PillarContext) -> dict[str, PillarReading]:
    out: dict[str, PillarReading] = {}
    for ent in ctx.entities:
        links = ctx.channel_links.get(ent.id, EntityChannelLinkSummary())
        cadences = [
            w.schedule_interval_seconds
            for w in links.writes
            if w.schedule_interval_seconds is not None and w.schedule_interval_seconds > 0
        ]
        last_write = ctx.log_facts.last_write_ok_by_entity.get(ent.id)
        lag_sec = (
            max(0, int((ctx.now - last_write).total_seconds()))
            if last_write is not None
            else None
        )

        if not cadences:
            status: PillarStatus = "unknown" if last_write is None else "healthy"
            reason = "NO_WRITER_SCHEDULE" if last_write is None else None
        else:
            expected = min(cadences)
            threshold = int(expected * FRESHNESS_STALE_MULTIPLIER)
            if lag_sec is None:
                status = "unhealthy"
                reason = "NEVER_WRITTEN"
            elif lag_sec > threshold:
                status = "unhealthy"
                reason = "FRESHNESS_STALE"
            else:
                status = "healthy"
                reason = None

        out[ent.id] = PillarReading(
            pillar="freshness",
            status=status,
            sli_value=lag_sec,
            sli_unit="seconds",
            reason_code=reason,
            detail={
                "last_write_at": last_write.isoformat() if last_write else None,
                "expected_cadence_seconds": min(cadences) if cadences else None,
            },
            evidence=EvidenceLink(kind="access_logs", entity_id=ent.id),
        )
    return out



def _read_volume(ctx: PillarContext) -> dict[str, PillarReading]:
    out: dict[str, PillarReading] = {}
    for ent in ctx.entities:
        snaps = ctx.volumes_by_entity.get(ent.id, [])
        written_rows = sum(
            r.row_sum
            for r in ctx.counts_by_entity.get(ent.id, [])
            if r.verb in WRITE_VERBS and r.outcome_code == OUTCOME_OK
        )
        if not snaps:
            out[ent.id] = PillarReading(
                pillar="volume",
                status="unknown",
                sli_value=None,
                sli_unit="rows",
                reason_code="NO_VOLUME_SNAPSHOT",
                detail={"written_rows": written_rows},
            )
            continue

        latest = snaps[-1].row_estimate
        baseline_pts = [s.row_estimate for s in snaps[:-1][-7:]]
        base_med = float(median(baseline_pts)) if baseline_pts else None

        status: PillarStatus = "healthy"
        reason: str | None = None
        if latest == 0 and base_med is not None and base_med > 0:
            status = "unhealthy"
            reason = "EMPTY_TABLE"
        elif base_med is not None and base_med > 0 and latest < base_med * VOLUME_DROP_RATIO:
            status = "unhealthy"
            reason = "VOLUME_DROP"

        out[ent.id] = PillarReading(
            pillar="volume",
            status=status,
            sli_value=latest,
            sli_unit="rows",
            reason_code=reason,
            detail={
                "baseline_median": base_med,
                "written_rows": written_rows,
                "exact": snaps[-1].exact,
            },
        )
    return out



def _read_structure(ctx: PillarContext) -> dict[str, PillarReading]:
    out: dict[str, PillarReading] = {}
    for ent in ctx.entities:
        versions = ctx.versions_by_entity.get(ent.id, [])
        current = ctx.current_by_entity.get(ent.id)
        derived = derive_entity_state(
            ent,
            versions,
            reconcile_jobs=ctx.reconcile_jobs,
            views_pending=ent.id in ctx.pending_view_ids,
        )
        status, reason = status_of(derived.structure)
        pub_status = current.publish_status if current is not None else None

        out[ent.id] = PillarReading(
            pillar="structure",
            status=status,  # type: ignore[arg-type]
            sli_value=pub_status or derived.list_status,
            sli_unit="state",
            reason_code=reason,
            detail={
                "lifecycle": derived.list_status,
                "publish_status": pub_status,
                "version_count": len(versions),
                "publish_failed": derived.publish_failed,
                "change_log_policy_pending": derived.change_log_policy_pending,
                "views_pending": derived.views_pending,
            },
        )
    return out



def _read_quality(ctx: PillarContext) -> dict[str, PillarReading]:
    out: dict[str, PillarReading] = {}
    for ent in ctx.entities:
        write_rows = [
            r
            for r in ctx.counts_by_entity.get(ent.id, [])
            if r.verb in WRITE_VERBS
        ]
        total_writes = sum(r.count for r in write_rows)
        failed_writes = sum(
            r.count
            for r in write_rows
            if r.outcome_code != OUTCOME_OK
        )
        fail_rate = (failed_writes / total_writes) if total_writes > 0 else 0.0

        status: PillarStatus = "healthy"
        reason: str | None = None
        if total_writes > 0 and fail_rate >= QUALITY_WRITE_FAIL_RATE_ATTENTION:
            status = "attention"
            reason = "WRITE_FAILURES"

        out[ent.id] = PillarReading(
            pillar="quality",
            status=status,
            sli_value=round(fail_rate, 4),
            sli_unit="ratio",
            reason_code=reason,
            detail={"writes": total_writes, "failed_writes": failed_writes},
            evidence=EvidenceLink(
                kind="access_logs",
                entity_id=ent.id,
                outcome="error" if failed_writes > 0 else None,
            ),
        )
    return out



def _read_lineage(ctx: PillarContext) -> dict[str, PillarReading]:
    out: dict[str, PillarReading] = {}
    for ent in ctx.entities:
        links = ctx.channel_links.get(ent.id, EntityChannelLinkSummary())
        inbound = ctx.inbound_refs_by_entity.get(ent.id, [])
        edges = links.writer_count + links.reader_count + len(inbound)
        out[ent.id] = PillarReading(
            pillar="lineage",
            status="healthy" if edges > 0 else "unknown",
            sli_value=edges,
            sli_unit="edges",
            reason_code=None if edges > 0 else "NO_LINEAGE",
            detail={
                "writers": links.writer_count,
                "readers": links.reader_count,
                "inbound_entities": len(inbound),
            },
        )
    return out


PILLAR_NAMES: tuple[PillarName, ...] = (
    "service",
    "freshness",
    "volume",
    "structure",
    "quality",
    "lineage",
)

_PILLAR_FUNCS = (
    _read_service,
    _read_freshness,
    _read_volume,
    _read_structure,
    _read_quality,
    _read_lineage,
)


def evaluate_pillars(ctx: PillarContext) -> dict[str, dict[PillarName, PillarReading]]:
    """Read every pillar. Callers do not reimplement thresholds."""
    per_entity: dict[str, dict[PillarName, PillarReading]] = {
        ent.id: {} for ent in ctx.entities
    }
    for name, read in zip(PILLAR_NAMES, _PILLAR_FUNCS, strict=True):
        for entity_id, reading in read(ctx).items():
            per_entity[entity_id][name] = reading
    return per_entity
