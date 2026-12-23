"""Pydantic schemas for Source APIs."""

from __future__ import annotations

from backend.core.pagination import OffsetPage
from backend.core.time import Instant
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.worker.schemas.schedules import ScheduleOut
from backend.metadata.capture.transport_config import CaptureTransport
from backend.metadata.capture.configuration import CaptureCredential, SnapshotWindow


class TargetInspection(BaseModel):
    table: str = Field(min_length=1, max_length=128)
    target_fingerprint: str = Field(min_length=1, max_length=80)


class WriteColumn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    type: str = Field(min_length=1, max_length=128)
    temporal_kind: str | None = None
    precision: int | None = None
    scale: int | None = None
    nullable: bool | None = None


class CreationPreview(BaseModel):
    target_fingerprint: str = Field(min_length=1, max_length=80)
    columns: list[WriteColumn] = Field(min_length=1, max_length=4096)
    primary_key: list[str] = Field(default_factory=list, max_length=128)


class SourceOut(BaseModel):
    id: str
    key: str
    locator_key: str | None = None
    name: str
    kind: str
    status: str
    description: str | None = None
    engine: str | None
    access: dict[str, Any] | None = None
    write_target_fingerprint: str | None = None
    can_read_jobs: bool | None = None
    can_write: bool | None = None
    has_access: bool | None = None
    access_updated_at: Instant | None = None
    capture_credential_set: bool | None = None
    capture_credential_updated_at: Instant | None = None
    capture_transport: CaptureTransport | None = None
    capture_state: Literal["disabled", "configured"] | None = None
    snapshot_window: SnapshotWindow | None = None
    schedule_timezone: str | None = None


class SourceListResponse(OffsetPage[SourceOut]):
    pass


class SourceResponse(BaseModel):
    source: SourceOut


class PatchSourceResponse(BaseModel):
    source: SourceOut
    schedules: list[ScheduleOut] | None = None


class SourceAccessResponse(BaseModel):
    access: dict[str, Any]


class AccessSchemaResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    engine: str
    access_schema: dict[str, Any] = Field(alias="schema")


class CreateSourceRequest(BaseModel):
    key: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=256)
    kind: Literal["database"] = "database"
    description: str | None = None
    engine: Literal["postgresql", "mssql", "oracle", "mysql"]
    access: dict[str, Any]
    capture_credential: CaptureCredential | None = None
    snapshot_window: SnapshotWindow | None = None


class PatchSourceRequest(BaseModel):
    capture_transport: CaptureTransport | None = None
    name: str | None = Field(default=None, min_length=1, max_length=256)
    description: str | None = None
    status: Literal["active", "disabled"] | None = None
    engine: Literal["postgresql", "mssql", "oracle", "mysql"] | None = None
    access: dict[str, Any] | None = None
    capture_credential: CaptureCredential | None = None
    snapshot_window: SnapshotWindow | None = None


class TestSourceDraftRequest(BaseModel):
    engine: Literal["postgresql", "mssql", "oracle", "mysql"]
    access: dict[str, Any]


class TestSourceRequest(BaseModel):
    engine: Literal["postgresql", "mssql", "oracle", "mysql"] | None = None
    access: dict[str, Any] | None = None


class SourceTestResponse(BaseModel):
    ok: bool
    code: str | None = None
    message: str | None = None


class CaptureCheckDraftRequest(BaseModel):
    engine: Literal["postgresql", "mssql", "oracle", "mysql"]
    access: dict[str, Any]
    capture_credential: CaptureCredential | None = None


class CaptureCheckRequest(BaseModel):
    engine: Literal["postgresql", "mssql", "oracle", "mysql"] | None = None
    access: dict[str, Any] | None = None
    capture_credential: CaptureCredential | None = None


class CaptureCheckSnippet(BaseModel):
    kind: Literal["sql", "shell", "config"]
    platform: Literal["windows", "linux"] | None = None
    text: str
    grant_login_issue: Literal["missing", "unsupported"] | None = None


class CaptureCheckItem(BaseModel):
    key: str
    result: Literal["pass", "fail", "blocked", "not_applicable"]
    expected: str | None = None
    observed: str | None = None
    action: str | None = None
    note: Literal["access_credential"] | None = None
    blocked_by: str | None = None
    snippets: list[CaptureCheckSnippet] = []


class CaptureCheckTable(BaseModel):
    name: str
    result: Literal["pass", "fail", "blocked"]
    cause: Literal["schema", "permission"] | None = None
    observed: str | None = None
    note: Literal["access_credential"] | None = None
    blocked_by: str | None = None


class CaptureCheckCauseSnippets(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    permission: list[CaptureCheckSnippet] = Field(default_factory=list)
    schema_snippets: list[CaptureCheckSnippet] = Field(
        default_factory=list, alias="schema"
    )


class CaptureCheckTables(BaseModel):
    total: int
    truncated: bool
    limit: int
    items: list[CaptureCheckTable]
    cause_snippets: CaptureCheckCauseSnippets = Field(
        default_factory=CaptureCheckCauseSnippets
    )


class CaptureCheckStage(BaseModel):
    key: Literal["connectivity", "privileges", "changelog", "tables"]
    status: Literal["pass", "fail", "blocked"]
    blocked_by: str | None = None
    items: list[CaptureCheckItem]
    tables: CaptureCheckTables | None = None


class CaptureCheckResponse(BaseModel):
    ok: bool
    code: str | None = None
    message: str | None = None
    advisory: bool | None = None
    credential: Literal["request", "stored", "access"] | None = None
    engine: str | None = None
    stages: list[CaptureCheckStage] | None = None


class SourceCollectionSummaryOut(BaseModel):
    visible_sources: int
    enabled_sources: int
    structure_healthy_sources: int
    structure_failed_sources: int
    join_healthy_sources: int
    join_failed_sources: int
    stale_sources: int
    capture_configured_sources: int
    present_objects_total: int
    semantics_ready_objects_total: int
    recent_structure_diffs_24h: int


class SourceCollectionItemOut(BaseModel):
    source_id: str
    source_key: str
    source_name: str
    kind: Literal["structure", "join_detection", "structure_diff"]
    status: Literal["failed", "changed"]
    error_code: str | None = None
    summary: str
    occurred_at: str | None = None


class SourceCollectionHealthResponse(BaseModel):
    summary: SourceCollectionSummaryOut
    items: list[SourceCollectionItemOut]
