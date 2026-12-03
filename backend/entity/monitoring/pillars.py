"""Internal pillar readers for Entity Monitoring."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from statistics import median
from typing import Any, Protocol

from backend.entity.access.records import OUTCOME_OK, LogAggregateFacts, LogVerbOutcomeCount
from backend.entity.channel_links import EntityChannelLinkSummary
from backend.entity.lifecycle import entity_list_status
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

WRITE_VERBS = frozenset(
    {"channel-write", "create", "create-many", "update", "update-where", "upsert"}
)
WRITE_FAILURE_CODES = frozenset({"ENTITY_ROW_WRITE_FAILED", "ENTITY_ROW_CONFLICT"})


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


class _PillarReader(Protocol):
    name: PillarName
    def read(self, ctx: PillarContext) -> dict[str, PillarReading]: ...


class ServicePillarReader:
    name: PillarName = "service"

    def read(self, ctx: PillarContext) -> dict[str, PillarReading]:
        out: dict[str, PillarReading] = {}
        for ent in ctx.entities:
            rows = ctx.counts_by_entity.get(ent.id, [])
            total = sum(r.count for r in rows)
            errors = sum(r.count for r in rows if r.outcome_code != OUTCOME_OK)
            err_rate = (errors / total) if total > 0 else 0.0
            p95 = ctx.log_facts.p95_by_entity_ms.get(ent.id)
            pending_views = ent.id in ctx.pending_view_ids

            status: PillarStatus = "healthy"
            reason: str | None = None
            if total >= SERVICE_MIN_SAMPLES and err_rate >= SERVICE_ERROR_RATE_UNHEALTHY:
                status = "unhealthy"
                reason = "HIGH_ERROR_RATE"
            elif p95 is not None and p95 >= SERVICE_P95_UNHEALTHY_MS:
                status = "unhealthy"
                reason = "HIGH_LATENCY_P95"
            elif pending_views:
                status = "attention"
                reason = "VIEWS_PENDING"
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


class FreshnessPillarReader:
    name: PillarName = "freshness"

    def read(self, ctx: PillarContext) -> dict[str, PillarReading]:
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


class VolumePillarReader:
    name: PillarName = "volume"

    def read(self, ctx: PillarContext) -> dict[str, PillarReading]:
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


class StructurePillarReader:
    name: PillarName = "structure"

    def read(self, ctx: PillarContext) -> dict[str, PillarReading]:
        out: dict[str, PillarReading] = {}
        for ent in ctx.entities:
            versions = ctx.versions_by_entity.get(ent.id, [])
            current = ctx.current_by_entity.get(ent.id)
            lstatus = entity_list_status(ent, versions)
            pub_status = current.publish_status if current is not None else None

            status: PillarStatus = "healthy"
            reason: str | None = None
            if pub_status == "failed":
                status = "unhealthy"
                reason = "PUBLISH_FAILED"
            elif lstatus == "not_serving":
                status = "attention"
                reason = "NOT_SERVING"

            out[ent.id] = PillarReading(
                pillar="structure",
                status=status,
                sli_value=pub_status or lstatus,
                sli_unit="state",
                reason_code=reason,
                detail={
                    "lifecycle": lstatus,
                    "publish_status": pub_status,
                    "version_count": len(versions),
                },
            )
        return out


class QualityPillarReader:
    name: PillarName = "quality"

    def read(self, ctx: PillarContext) -> dict[str, PillarReading]:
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
                if r.outcome_code in WRITE_FAILURE_CODES or r.outcome_code != OUTCOME_OK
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


class LineagePillarReader:
    name: PillarName = "lineage"

    def read(self, ctx: PillarContext) -> dict[str, PillarReading]:
        out: dict[str, PillarReading] = {}
        for ent in ctx.entities:
            links = ctx.channel_links.get(ent.id, EntityChannelLinkSummary())
            inbound = ctx.inbound_refs_by_entity.get(ent.id, [])
            out[ent.id] = PillarReading(
                pillar="lineage",
                status="healthy",
                sli_value=links.writer_count + links.reader_count + len(inbound),
                sli_unit="edges",
                detail={
                    "writers": links.writer_count,
                    "readers": links.reader_count,
                    "inbound_entities": len(inbound),
                },
            )
        return out


ALL_PILLAR_READERS: tuple[_PillarReader, ...] = (
    ServicePillarReader(),
    FreshnessPillarReader(),
    VolumePillarReader(),
    StructurePillarReader(),
    QualityPillarReader(),
    LineagePillarReader(),
)
