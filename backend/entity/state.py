"""Pure Business Entity lifecycle, version alignment, and pillar-health derivation.

No store, engine, or clock. Console HTTP and Entity Monitoring read the same facts.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import IntEnum
from typing import Literal

from backend.entity.lifecycle import (
    PUBLISHED,
    UNPUBLISHED,
    entity_list_status,
)
from backend.entity.records import BusinessEntityRecord, EntityVersionRecord
from backend.entity.table_name import physical_table_name, table_present

RetryAction = Literal["publish", "retry_change_log_policy"]

_INFLIGHT = frozenset({"queued", "running"})


class KnownSeverity(IntEnum):
    """Total order over known pillar health. Unknown is not a member."""

    HEALTHY = 0
    ATTENTION = 1
    UNHEALTHY = 2

    @property
    def wire(self) -> Literal["healthy", "attention", "unhealthy"]:
        return ("healthy", "attention", "unhealthy")[self.value]


@dataclass(frozen=True, slots=True)
class KnownPillarHealth:
    severity: KnownSeverity
    reason_code: str | None = None


@dataclass(frozen=True, slots=True)
class UnknownPillarHealth:
    """Missing evidence. Identity element of the pillar join-semilattice."""

    reason_code: str


PillarHealth = KnownPillarHealth | UnknownPillarHealth


@dataclass(frozen=True, slots=True)
class VersionAlignment:
    table_present: bool
    physical_table: str | None
    is_serving_head: bool
    can_drop_table: bool
    change_log_policy_pending: bool
    retry_action: RetryAction | None
    latest_job_id: str | None
    latest_job_status: str | None

    def as_http(self) -> dict[str, object]:
        return {
            "table_present": self.table_present,
            "latest_job_id": self.latest_job_id,
            "latest_job_status": self.latest_job_status,
            "change_log_policy_pending": self.change_log_policy_pending,
            "retry_action": self.retry_action,
            "is_serving_head": self.is_serving_head,
            "can_drop_table": self.can_drop_table,
        }


@dataclass(frozen=True, slots=True)
class DerivedEntityState:
    entity_id: str
    list_status: Literal["not_serving", "serving", "deprecated"]
    metadata_head: EntityVersionRecord | None
    head_physical_table: str | None
    current: EntityVersionRecord | None
    publish_failed: bool
    change_log_policy_pending: bool
    views_pending: bool
    structure: PillarHealth
    alignments: Mapping[str, VersionAlignment]


def fold_pillar_health(scored: Iterable[PillarHealth]) -> PillarHealth:
    """Unknown does not outrank a known status. All-unknown stays unknown."""
    best: KnownPillarHealth | None = None
    unknown_reason = "ALL_PILLARS_UNKNOWN"
    for item in scored:
        if isinstance(item, UnknownPillarHealth):
            if item.reason_code:
                unknown_reason = item.reason_code
            continue
        if best is None or item.severity > best.severity:
            best = item
    if best is not None:
        return best
    return UnknownPillarHealth(unknown_reason)


def health_from_status(status: str, reason_code: str | None) -> PillarHealth:
    if status == "unhealthy":
        return KnownPillarHealth(KnownSeverity.UNHEALTHY, reason_code)
    if status == "attention":
        return KnownPillarHealth(KnownSeverity.ATTENTION, reason_code)
    if status == "healthy":
        return KnownPillarHealth(KnownSeverity.HEALTHY, reason_code)
    return UnknownPillarHealth(reason_code or "UNKNOWN")


def status_of(health: PillarHealth) -> tuple[str, str | None]:
    if isinstance(health, UnknownPillarHealth):
        return "unknown", health.reason_code
    return health.severity.wire, health.reason_code


def derive_entity_state(
    entity: BusinessEntityRecord,
    versions: Sequence[EntityVersionRecord],
    *,
    reconcile_jobs: Mapping[str, str] | None = None,
    views_pending: bool = False,
) -> DerivedEntityState:
    """One derivation for list status, head table, alignment, and Structure health."""
    jobs = reconcile_jobs or {}
    ordered = tuple(sorted(versions, key=lambda item: (item.version, item.id)))
    current = ordered[-1] if ordered else None
    deprecated = entity.deprecated_at is not None
    live_candidates = [
        item
        for item in ordered
        if item.publish_status == PUBLISHED and table_present(item) and not deprecated
    ]
    metadata_head = live_candidates[-1] if live_candidates else None
    head_physical = (
        physical_table_name(metadata_head, entity.table_name)
        if metadata_head is not None
        else None
    )
    list_status = entity_list_status(entity, list(ordered))
    alignments = {
        item.id: _alignment(
            entity,
            item,
            current=current,
            metadata_head=metadata_head,
            job_status=_job_status(item, jobs),
        )
        for item in ordered
    }
    publish_failed = _publish_failed(current, ordered, jobs)
    policy_pending = any(row.change_log_policy_pending for row in alignments.values())
    pending_views = bool(views_pending) and list_status == "serving"
    structure = _structure_health(
        list_status=list_status,
        publish_failed=publish_failed,
        policy_pending=policy_pending,
        views_pending=pending_views,
    )
    return DerivedEntityState(
        entity_id=entity.id,
        list_status=list_status,
        metadata_head=metadata_head,
        head_physical_table=head_physical,
        current=current,
        publish_failed=publish_failed,
        change_log_policy_pending=policy_pending,
        views_pending=pending_views,
        structure=structure,
        alignments=alignments,
    )


def _job_status(
    version: EntityVersionRecord, jobs: Mapping[str, str]
) -> str | None:
    job_id = version.latest_reconcile_job_id
    if job_id is None:
        return None
    return jobs.get(job_id)


def _publish_failed(
    current: EntityVersionRecord | None,
    versions: Sequence[EntityVersionRecord],
    jobs: Mapping[str, str],
) -> bool:
    if current is not None and current.publish_status == UNPUBLISHED:
        if _job_status(current, jobs) == "failed":
            return True
    for item in versions:
        if item.publish_status != PUBLISHED:
            continue
        if item.change_log_policy == "pending" and _job_status(item, jobs) == "failed":
            return True
    return False


def _structure_health(
    *,
    list_status: str,
    publish_failed: bool,
    policy_pending: bool,
    views_pending: bool,
) -> PillarHealth:
    if publish_failed:
        return KnownPillarHealth(KnownSeverity.UNHEALTHY, "PUBLISH_FAILED")
    if policy_pending:
        return KnownPillarHealth(KnownSeverity.ATTENTION, "CHANGE_LOG_POLICY_PENDING")
    if views_pending:
        return KnownPillarHealth(KnownSeverity.ATTENTION, "VIEWS_PENDING")
    if list_status == "not_serving":
        return UnknownPillarHealth("NOT_PUBLISHED")
    return KnownPillarHealth(KnownSeverity.HEALTHY, None)


def _alignment(
    entity: BusinessEntityRecord,
    version: EntityVersionRecord,
    *,
    current: EntityVersionRecord | None,
    metadata_head: EntityVersionRecord | None,
    job_status: str | None,
) -> VersionAlignment:
    present = table_present(version)
    physical = physical_table_name(version, entity.table_name) if present else None
    is_head = metadata_head is not None and version.id == metadata_head.id
    deprecated = entity.deprecated_at is not None
    can_drop = present and not is_head
    policy_pending = (
        version.publish_status == PUBLISHED and version.change_log_policy == "pending"
    )
    retry: RetryAction | None = None
    if policy_pending and job_status not in _INFLIGHT:
        retry = "retry_change_log_policy"
    elif (
        current is not None
        and version.id == current.id
        and version.publish_status == UNPUBLISHED
        and not deprecated
        and job_status == "failed"
    ):
        retry = "publish"
    return VersionAlignment(
        table_present=present,
        physical_table=physical,
        is_serving_head=is_head,
        can_drop_table=can_drop,
        change_log_policy_pending=policy_pending,
        retry_action=retry,
        latest_job_id=version.latest_reconcile_job_id,
        latest_job_status=job_status,
    )
