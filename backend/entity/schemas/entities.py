"""HTTP request and response shapes for Business Entity."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_serializer,
    model_validator,
)

from backend.core.pagination import OffsetPage
from backend.core.time import Instant
from backend.entity.attribute_type import resolve
from backend.entity.errors import EntityAttributeInvalid
from backend.entity.lifecycle import EntityListStatus
from backend.jobs.schemas.jobs import JobOut, JobReceipt


def _change_log_retention_days(value: Any) -> int | None:
    """Never-expire is null. A stored window is a whole number of days >= 1."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(
            "change_log_retention_days must be a whole number of days of at least 1"
        )
    return value


_RETIRED_ATTRIBUTE_FIELDS = (
    "kind",
    "normalized_type",
    "precision",
    "scale",
    "target_table_name",
    "enumeration",
    "inverse_attribute",
    "entries",
)


class AttributeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=63)
    display_name: str | None = None
    type: str | None = None
    required: bool = False
    unique: bool = False
    indexed: bool = False
    access_patterns: list[str] = Field(default_factory=list)
    business_key: bool = False
    description: str | None = None
    config: dict[str, Any] | None = None

    @model_validator(mode="before")
    @classmethod
    def _reject_retired_fields(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        for key in _RETIRED_ATTRIBUTE_FIELDS:
            if key in data:
                raise EntityAttributeInvalid(
                    f"Attribute field '{key}' is not accepted"
                )
        attribute_type = data.get("type")
        if attribute_type in ("many2one", "one2many"):
            raise EntityAttributeInvalid(
                f"Attribute type '{attribute_type}' is not accepted"
            )
        return data

    @model_validator(mode="after")
    def _require_type_and_config(self) -> AttributeIn:
        spec = resolve(self.type or "")
        if not isinstance(self.config, dict):
            raise EntityAttributeInvalid(
                f"Attribute '{self.name}' requires config"
            )
        unknown = set(self.config) - spec.config_keys
        if unknown:
            listed = ", ".join(sorted(unknown))
            raise EntityAttributeInvalid(
                f"Attribute '{self.name}' of type {self.type} rejects config {listed}"
            )
        return self


class ReferenceTargetOut(BaseModel):
    entity_id: str
    name: str
    table_name: str
    business_key: str | None = None
    title_attribute: str | None = None


class ReferenceSnapshotOut(BaseModel):
    attribute: str
    type: str
    max_length: int | None = None

    @model_serializer(mode="wrap")
    def _omit_absent_length(self, handler: Any) -> dict[str, Any]:
        data = handler(self)
        if data.get("max_length") is None:
            data.pop("max_length", None)
        return data


class DictionaryRefOut(BaseModel):
    id: str
    name: str
    display_name: str
    deprecated: bool


class AttributeOut(BaseModel):
    attribute_id: str | None = None
    name: str
    display_name: str | None = None
    type: str
    required: bool
    unique: bool = False
    indexed: bool = False
    access_patterns: list[str] = Field(default_factory=list)
    business_key: bool = False
    description: str | None = None
    config: dict[str, Any]
    target: ReferenceTargetOut | None = None
    reference_snapshot: ReferenceSnapshotOut | None = None
    dictionary: DictionaryRefOut | None = None
    behind: bool | None = None

    @model_serializer(mode="wrap")
    def _omit_type_specific(self, handler: Any) -> dict[str, Any]:
        data = handler(self)
        reads = resolve(str(data.get("type") or "")).reads
        if "target" not in reads:
            data.pop("target", None)
            data.pop("reference_snapshot", None)
        if "dictionary" not in reads:
            data.pop("dictionary", None)
            data.pop("behind", None)
        return data


class InboundReferenceOut(BaseModel):
    entity_id: str
    table_name: str
    attribute_name: str


class AlignmentOut(BaseModel):
    table_present: bool
    latest_job_id: str | None = None
    latest_job_status: str | None = None
    change_log_policy_pending: bool = False
    retry_action: str | None = None
    is_serving_head: bool = False
    can_drop_table: bool = False


class CurrentVersionOut(BaseModel):
    id: str
    version: int
    publish_status: str
    table_name: str | None
    alignment: AlignmentOut
    attribute_count: int = 0


class EntityTagOut(BaseModel):
    id: str
    name: str


class EntityDomainBreadcrumbOut(BaseModel):
    id: str
    name: str


class EntityDomainOut(BaseModel):
    id: str
    name: str
    path: list[EntityDomainBreadcrumbOut] = Field(default_factory=list)


class EntityChannelLinkTargetOut(BaseModel):
    channel_id: str
    name: str | None = None
    inaccessible: bool = False


class EntityChannelLinksOut(BaseModel):
    writer_count: int = 0
    reader_count: int = 0
    writes: list[EntityChannelLinkTargetOut] = Field(default_factory=list)
    reads: list[EntityChannelLinkTargetOut] = Field(default_factory=list)


class EffectiveChangeLogOut(BaseModel):
    """Live recording facts. Present on the entity read only while a draft is current."""

    enabled: bool
    retention_days: int | None = None


class ChangeLogSideOut(BaseModel):
    """One projected side. Absent and unavailable carry no values."""

    state: Literal["absent", "unavailable", "visible"]
    values: dict[str, Any] | None = None

    @model_serializer(mode="wrap")
    def _omit_hidden_values(self, handler: Any) -> dict[str, Any]:
        data = dict(handler(self))
        if self.state != "visible":
            data.pop("values", None)
        return data


class ChangeLogEntryOut(BaseModel):
    """One eligible event. Identity stays on the visible sides."""

    sequence: int
    occurred_at: Instant
    operation: str
    version_id: str
    version_number: int
    source: str | None = None
    subject: str | None = None
    subject_label: str | None = None
    before: ChangeLogSideOut
    after: ChangeLogSideOut


class ChangeFieldCount(BaseModel):
    name: str
    count: int


class ChangeFieldCounts(BaseModel):
    sampled_updates: int
    fields: list[ChangeFieldCount]


class ChangeLogPageOut(BaseModel):
    """Change Log Sequence Page. ``limit`` is 50. No total."""

    items: list[ChangeLogEntryOut]
    limit: int
    next_cursor: str | None = None


class BusinessEntityOut(BaseModel):
    id: str
    table_name: str
    name: str
    description: str
    title_attribute: str | None = None
    deprecated_at: Instant | None = None
    ever_published: bool = False
    current_version: CurrentVersionOut | None = None
    effective_change_log: EffectiveChangeLogOut | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )
    change_log_recording: bool | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )
    inbound_references: list[InboundReferenceOut] | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )
    tags: list[EntityTagOut]
    tag_revision: int
    domain: EntityDomainOut | None = None
    channel_links: EntityChannelLinksOut = Field(default_factory=EntityChannelLinksOut)
    management_capabilities: dict[str, bool] = Field(
        default_factory=lambda: {
            "definition": False,
            "access_policy": False,
            "view_memberships": False,
            "manage_memberships": False,
        }
    )
    created_at: Instant
    updated_at: Instant


class EntityVersionOut(BaseModel):
    id: str
    entity_id: str
    version: int
    publish_status: str
    attributes: list[AttributeOut] | None = None
    attribute_count: int | None = None
    table_name: str | None
    alignment: AlignmentOut
    change_log_enabled: bool = False
    change_log_retention_days: int | None = None
    created_at: Instant
    updated_at: Instant


class ShapeChangeOut(BaseModel):
    field: str
    old_value: Any = None
    new_value: Any = None
    change_class: str = Field(alias="class")

    model_config = ConfigDict(populate_by_name=True)


class ClassificationOut(BaseModel):
    change_class: str = Field(alias="class")
    changes: list[ShapeChangeOut]

    model_config = ConfigDict(populate_by_name=True)


class BusinessEntityListResponse(OffsetPage[BusinessEntityOut]):
    pass


class EntitySummaryOut(BaseModel):
    id: str
    name: str
    table_name: str
    status: EntityListStatus
    change_log_enabled: bool
    management_capabilities: dict[str, bool] = Field(
        default_factory=lambda: {
            "definition": False,
            "access_policy": False,
            "view_memberships": False,
            "manage_memberships": False,
        }
    )


class EntitySummaryListResponse(OffsetPage[EntitySummaryOut]):
    pass


class BusinessEntityResponse(BaseModel):
    entity: BusinessEntityOut


class EntityVersionListResponse(OffsetPage[EntityVersionOut]):
    pass


class EntityVersionResponse(BaseModel):
    version: EntityVersionOut


class EntityTagAssignmentIn(BaseModel):
    """Tags submitted with Entity create. Omitted means an empty set."""

    model_config = ConfigDict(extra="forbid")

    tag_ids: list[str] = Field(default_factory=list)
    names: list[str] = Field(default_factory=list)


class EntityTagsReplaceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_revision: int
    tag_ids: list[str]
    names: list[str]


class EntityTagsReplaceResponse(BaseModel):
    tags: list[EntityTagOut]
    tag_revision: int


class EntityBulkTagsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entity_ids: list[str]
    tag_ids: list[str]


class EntityBulkSubjectOut(BaseModel):
    id: str
    tags: list[EntityTagOut]
    tag_revision: int


class EntityBulkTagsResponse(BaseModel):
    subjects: list[EntityBulkSubjectOut]


class EntityCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    table_name: str = Field(min_length=1)
    name: str = Field(min_length=1, max_length=256)
    description: str = Field(min_length=1)
    title_attribute: str | None = None
    attributes: list[AttributeIn]
    tags: EntityTagAssignmentIn | None = None
    domain_id: str | None = None
    change_log_enabled: bool = False
    change_log_retention_days: int | None = None

    @field_validator("change_log_retention_days", mode="before")
    @classmethod
    def _retention_days(cls, value: Any) -> int | None:
        return _change_log_retention_days(value)


class EntityTitleAttributeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title_attribute: str | None = None


class EntityDomainAssignRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    domain_id: str | None = None


class EntityBulkDomainRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entity_ids: list[str]
    domain_id: str | None = None


class EntityBulkDomainResponse(BaseModel):
    items: list[BusinessEntityOut]


class EntityDomainFacetOut(BaseModel):
    domain_id: str
    count: int


class EntityTagFacetOut(BaseModel):
    id: str
    name: str
    count: int


class EntityFacetsResponse(BaseModel):
    total: int
    by_status: dict[str, int]
    by_publish_status: dict[str, int]
    by_domain: list[EntityDomainFacetOut]
    uncategorized_count: int
    untagged_count: int
    top_tags: list[EntityTagFacetOut]


class EntityPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=256)
    description: str | None = Field(default=None, min_length=1)
    title_attribute: str | None = None
    attributes: list[AttributeIn] | None = None
    change_log_enabled: bool | None = None
    change_log_retention_days: int | None = None

    @field_validator("change_log_retention_days", mode="before")
    @classmethod
    def _retention_days(cls, value: Any) -> int | None:
        return _change_log_retention_days(value)


class ShapeWriteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    attributes: list[AttributeIn] | None = None


class EntityPublishRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    preserve_rows: bool = False


class EntityJobEnqueueResponse(BaseModel):
    job: JobOut | JobReceipt | None = None
    version: EntityVersionOut | None = None


class EntityIndexHealthOut(BaseModel):
    ready: bool
    written: int
    failed: int
    rebuild_owed: bool
