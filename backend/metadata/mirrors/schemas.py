"""Strict public mirror management shapes; never row-bearing target payloads."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.core.time import Instant

MirrorStatus = Literal["waiting", "snapshotting", "catching_up", "ready", "stale", "rebuilding", "paused", "needs_attention", "disable_pending", "unknown", "disabled", "source_fault"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StopAcknowledgment(StrictModel):
    operation_id: str
    source_operation_id: str
    observed_at: Instant


class Control(StrictModel):
    control_revision: int
    credential_revision: int | None
    owner_epoch: int | None
    runtime_instance_id: str | None
    applied_revision: int | None
    observed_at: Instant | None
    stop_ack: StopAcknowledgment | None = None


class Readiness(StrictModel):
    key: str
    result: Literal["pass", "fail", "unknown", "not_applicable"]
    expected: str | None
    observed: str | None
    observed_at: Instant | None
    owner: str
    action: str


class Operation(StrictModel):
    id: str
    mirror_id: str
    kind: Literal["open", "enable", "disable", "delete", "recovery", "retry"]
    state: Literal["pending", "applied", "superseded"]
    control_revision: int
    observed_evidence_refs: list[str]
    fault_code: str | None
    requested_at: Instant


class Profile(StrictModel):
    qualification: Literal["unverified", "qualified"]


class HistoryPosition(StrictModel):
    mirror_id: str
    history_epoch: str
    commit_seq: int = Field(strict=True, ge=0)
    entry_seq: int = Field(strict=True, ge=0)


class SnapshotProgress(StrictModel):
    stage: Literal["scan", "catching_up"]
    notification_offset: int = Field(ge=0)
    generation_id: str
    observed_at: Instant | None
    scanned_bytes: int | None = Field(default=None, ge=0)
    byte_notification_offset: int | None = Field(default=None, ge=0)
    bytes_observed_at: Instant | None = None
    scan_percent: float | None = Field(default=None, ge=0, le=100)
    scan_complete: bool = False


class SyncHour(StrictModel):
    at: Instant
    changes: int = Field(ge=0)


class MirrorSync(StrictModel):
    observed_at: Instant | None = None
    stale: bool = True
    phase: Literal["waiting", "copying", "syncing"] | None = None
    written: int | None = None
    received: int | None = None
    total: int | None = None
    total_source: Literal["scan", "catalog"] | None = None
    pending: int | None = None
    data_through: Instant | None = None
    data_through_supported: bool = False
    last_change_at: Instant | None = None
    last_commit_at: Instant | None = None
    changes_24h: int | None = None
    hours: list[SyncHour] = []
    row_count: int | None = None
    row_count_at: Instant | None = None
    waiting_for: str | None = None
    source_stalled: bool = False
    source_stall_reason: Literal["agent_stopped", "log_idle", "clock_unavailable"] | None = None
    remaining_seconds: int | None = None


class Mirror(StrictModel):
    id: str
    source_id: str
    object_id: str
    source_key: str
    source_name: str
    source_engine: str
    table_identity: str
    qualified_table: str
    enabled: bool
    deletion_operation_id: str | None = None
    status: MirrorStatus
    published_generation_id: str | None
    capture_generation: str | None
    history_epoch: str | None
    retained_lower_bound: HistoryPosition | None = None
    committed_upper_bound: HistoryPosition | None = None
    control: Control
    progress: SnapshotProgress | None = None
    profile: Profile
    readiness: list[Readiness]
    fault: None = None
    operations: list[Operation]
    sync: MirrorSync | None = None


class MirrorResponse(StrictModel):
    mirror: Mirror


class JournalEvent(StrictModel):
    id: str
    category: Literal["request", "observation"]
    kind: str
    at: Instant
    operation_id: str
    control_revision: int
    history_epoch: str | int | None
    generation_id: str | None
    outcome: str | None
    outcome_at: Instant | None
    related_operation_id: str | None


class JournalPage(StrictModel):
    items: list[JournalEvent]
    next_cursor: str | None


class MirrorBlocker(StrictModel):
    cause: Literal["continuity", "permission", "schema"]
    since: Instant
    last_checked_at: Instant


class MirrorDetail(Mirror):
    can_write: bool = False
    journal: JournalPage
    open_request: JournalEvent | None
    latest_request: JournalEvent | None
    latest_observation: JournalEvent | None
    continuity_check: JournalEvent | None
    can_retry: bool
    blocker: MirrorBlocker | None
    published_at: Instant | None
    allocated_generation_id: str | None
    source_size_bytes: int | None = Field(ge=0)
    estimated_rows: int | None = Field(ge=0)
    storage_destination: str


class MirrorDetailResponse(MirrorResponse):
    mirror: MirrorDetail
    can_enable: bool


class PatchMirrorRequest(StrictModel):
    enabled: bool = Field(strict=True)


class PatchMirrorResponse(MirrorResponse):
    operation_id: str


class RecoveryResponse(StrictModel):
    operation_id: str
    state: Literal["pending"]
