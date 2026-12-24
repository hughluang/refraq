"""Stored access-policy records. Persistence only; brokenness is derived."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

__all__ = [
    "AccessLogRecord",
    "ActorUsageCount",
    "BindingRecord",
    "GrantRecord",
    "LadderRecord",
    "LogHourlyBucket",
    "LogVerbOutcomeCount",
    "McpEntityLogCount",
    "MembershipFacts",
    "MonitoringEntityFacts",
    "MonitoringFleetFacts",
    "MonitoringMcpFacts",
    "OUTCOME_OK",
    "ProfileRecord",
    "RestrictionRecord",
    "SqlDigestCount",
]

OUTCOME_OK = "ok"
AccessSurface = Literal["data_api", "entity_mcp", "channel", "console"]
WRITE_VERBS = frozenset(
    {
        "channel-write",
        "create",
        "create-many",
        "update",
        "update-where",
        "upsert",
        "delete",
        "delete-where",
    }
)


def infer_surface(verb: str) -> AccessSurface:
    if verb == "sql":
        return "entity_mcp"
    if verb in {"channel-read", "channel-write"}:
        return "channel"
    if verb == "preview":
        return "console"
    return "data_api"


@dataclass(frozen=True, slots=True)
class MutationDelta:
    inserted: int = 0
    updated: int = 0
    deleted: int = 0
    unchanged: int | None = None

    @property
    def mutated_rows(self) -> int:
        return self.inserted + self.updated + self.deleted


@dataclass
class LadderRecord:
    entity_id: str
    attribute_id: str
    levels: list[dict[str, Any]]
    updated_at: datetime


@dataclass
class ProfileRecord:
    id: str
    entity_id: str
    key: str
    name: str
    description: str | None
    columns: list[dict[str, str]]
    created_at: datetime
    updated_at: datetime


@dataclass
class GrantRecord:
    id: str
    entity_id: str
    subject_type: str
    subject_id: str
    profile_id: str
    row_rule: dict[str, Any] | None
    actions: list[str]
    status: str
    valid_until: datetime | None
    created_at: datetime
    updated_at: datetime
    locked: bool = False


@dataclass
class RestrictionRecord:
    id: str
    entity_id: str
    applies_to: dict[str, Any]
    row_rule: dict[str, Any] | None
    deny_columns: list[str]
    ceilings: list[dict[str, str]]
    actions: list[str]
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class ViewProgress:
    revision: int = 0
    views_revision: int = 0
    requested: int = 0
    applied: int = 0

    @property
    def pending(self) -> bool:
        return self.revision != self.views_revision or self.requested != self.applied


@dataclass
class BindingRecord:
    entity_id: str
    head_version_id: str
    policy_revision: int
    combo_key: str
    shape_key: str
    action: str
    view_name: str
    columns: list[dict[str, Any]]
    ddl_sha256: str
    status: str
    sql: str


@dataclass(frozen=True, slots=True)
class MembershipFacts:
    """Access rows one list-membership pass reads for a single Entity."""

    ladders: tuple[LadderRecord, ...]
    profiles: tuple[ProfileRecord, ...]
    grants: tuple[GrantRecord, ...]
    restrictions: tuple[RestrictionRecord, ...]


@dataclass
class AccessLogRecord:
    id: str
    created_at: datetime
    user_id: str
    pat_id: str | None
    request_id: str | None
    entity_id: str
    verb: str
    effective_grant_ids: list[str]
    narrowing: dict[str, Any] | None
    view_name: str | None
    policy_revision: int
    row_count: int | None
    outcome_code: str
    preview_subject_user_id: str | None
    duration_ms: int | None = None
    sql_sha256: str | None = None
    statement_summary: str | None = None
    surface: str = ""
    query_shape: dict[str, Any] | None = None
    unchanged_rows: int | None = None


@dataclass(frozen=True, slots=True)
class LogVerbOutcomeCount:
    entity_id: str
    verb: str
    outcome_code: str
    count: int
    row_sum: int
    surface: str = ""


@dataclass(frozen=True, slots=True)
class ActorUsageCount:
    user_id: str
    pat_id: str | None
    calls: int
    errors: int
    rows_read: int


@dataclass(frozen=True, slots=True)
class SqlDigestCount:
    sql_sha256: str
    statement_summary: str | None
    calls: int
    errors: int
    avg_duration_ms: int | None


@dataclass(frozen=True, slots=True)
class LogHourlyBucket:
    hour: datetime
    calls: int
    errors: int


@dataclass(frozen=True, slots=True)
class McpEntityLogCount:
    entity_id: str
    calls: int
    errors: int


@dataclass(frozen=True, slots=True)
class MonitoringFleetFacts:
    counts: tuple[LogVerbOutcomeCount, ...]
    p95_overall_ms: int | None
    p95_by_entity_ms: dict[str, int]
    last_write_ok_by_entity: dict[str, datetime]
    actors: tuple[ActorUsageCount, ...]


@dataclass(frozen=True, slots=True)
class MonitoringEntityFacts:
    counts: tuple[LogVerbOutcomeCount, ...]
    p95_ms: int | None
    last_write_at: datetime | None
    actors: tuple[ActorUsageCount, ...]
    hourly: tuple[LogHourlyBucket, ...]


@dataclass(frozen=True, slots=True)
class MonitoringMcpFacts:
    entities: tuple[McpEntityLogCount, ...]
    sql_digests: tuple[SqlDigestCount, ...]
