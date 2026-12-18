"""ORM for Data Channel definitions and immutable versions."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    desc,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.channel.query_stats import QueryMetrics
from backend.core.db import Base
from backend.core.time import UtcDateTime


class ChannelRow(Base):
    __tablename__ = "channels"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False)
    draft_graph: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    draft_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    draft_updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    failure_streak: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    domain_id: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("domains.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    draft_trigger_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    published_version_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    published_trigger_type: Mapped[str | None] = mapped_column(
        String(64), nullable=True
    )
    draft_ahead: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    runs_unhealthy: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, index=True
    )


class ChannelEntityRefRow(Base):
    """Write-time materialized entity read/write references for a Channel."""

    __tablename__ = "channel_entity_refs"
    __table_args__ = (
        CheckConstraint(
            "scope IN ('published', 'draft')",
            name="ck_channel_entity_refs_scope",
        ),
        CheckConstraint(
            "role IN ('write', 'read')",
            name="ck_channel_entity_refs_role",
        ),
        Index(
            "ix_channel_entity_refs_entity_scope_role",
            "entity_id",
            "scope",
            "role",
        ),
        Index(
            "ix_channel_entity_refs_channel_scope",
            "channel_id",
            "scope",
        ),
    )

    channel_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("channels.id", ondelete="CASCADE"),
        primary_key=True,
    )
    scope: Mapped[str] = mapped_column(String(16), primary_key=True)
    entity_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    role: Mapped[str] = mapped_column(String(16), primary_key=True)


class ChannelSqlTableRefRow(Base):
    """Write-time SQL relation names. Entity ids are resolved when the refs are read."""

    __tablename__ = "channel_sql_table_refs"
    __table_args__ = (
        CheckConstraint(
            "scope IN ('published', 'draft')",
            name="ck_channel_sql_table_refs_scope",
        ),
        CheckConstraint(
            "role IN ('write', 'read')",
            name="ck_channel_sql_table_refs_role",
        ),
        Index(
            "ix_channel_sql_table_refs_table_scope_role",
            "table_name",
            "scope",
            "role",
        ),
        Index(
            "ix_channel_sql_table_refs_channel_scope",
            "channel_id",
            "scope",
        ),
    )

    channel_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("channels.id", ondelete="CASCADE"),
        primary_key=True,
    )
    scope: Mapped[str] = mapped_column(String(16), primary_key=True)
    table_name: Mapped[str] = mapped_column(String(63), primary_key=True)
    role: Mapped[str] = mapped_column(String(16), primary_key=True)


class ChannelCallRefRow(Base):
    """Write-time materialized channel-to-channel call references for a Channel."""

    __tablename__ = "channel_call_refs"
    __table_args__ = (
        CheckConstraint(
            "scope IN ('published', 'draft')",
            name="ck_channel_call_refs_scope",
        ),
        Index(
            "ix_channel_call_refs_target_scope",
            "target_channel_id",
            "scope",
        ),
    )

    channel_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("channels.id", ondelete="CASCADE"),
        primary_key=True,
    )
    scope: Mapped[str] = mapped_column(String(16), primary_key=True)
    target_channel_id: Mapped[str] = mapped_column(String(64), primary_key=True)


class ChannelVersionRow(Base):
    __tablename__ = "channel_versions"

    channel_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("channels.id", ondelete="CASCADE"),
        primary_key=True,
    )
    number: Mapped[int] = mapped_column(Integer, primary_key=True)
    graph: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    published_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    published_by_user_id: Mapped[str] = mapped_column(String(64), nullable=False)


class ChannelRunRow(Base):
    __tablename__ = "channel_runs"

    job_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    channel_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("channels.id", ondelete="CASCADE"), nullable=False
    )
    target: Mapped[str] = mapped_column(String(16), nullable=False)
    version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    draft_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    graph: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    trigger_input: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    trigger_node_id: Mapped[str] = mapped_column(String(64), nullable=False)
    ignore_checkpoints: Mapped[bool] = mapped_column(Boolean, nullable=False)
    outcome: Mapped[str | None] = mapped_column(String(16), nullable=True)
    failed_node_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    stopped_node_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    stop_at_node_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    skipped_node_ids: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    context: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    checkpoint_proposals: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB, nullable=True
    )
    parent_job_id: Mapped[str | None] = mapped_column(
        String(64), nullable=True, index=True
    )
    root_job_id: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        index=True,
        default=lambda ctx: ctx.get_current_parameters()["job_id"],
    )
    return_value: Mapped[Any] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class ChannelCheckpointRow(Base):
    """Durable cursor for one checkpoint-owning node and one stream."""

    __tablename__ = "channel_checkpoints"

    channel_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("channels.id", ondelete="CASCADE"), primary_key=True
    )
    node_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    stream: Mapped[str] = mapped_column(String(64), primary_key=True)
    position_xact: Mapped[int] = mapped_column(BigInteger, nullable=False)
    position_seq: Mapped[int] = mapped_column(BigInteger, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class WebhookRow(Base):
    __tablename__ = "webhooks"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    secret_ciphertext: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_delivery_at: Mapped[datetime | None] = mapped_column(
        UtcDateTime, nullable=True
    )
    last_delivery_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    last_delivery_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class EmailAccountRow(Base):
    __tablename__ = "email_accounts"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    host: Mapped[str] = mapped_column(String(255), nullable=False)
    port: Mapped[int] = mapped_column(Integer, nullable=False)
    encryption: Mapped[str] = mapped_column(String(16), nullable=False)
    username: Mapped[str | None] = mapped_column(String(200), nullable=True)
    password_ciphertext: Mapped[str | None] = mapped_column(Text, nullable=True)
    from_address: Mapped[str] = mapped_column(String(254), nullable=False)
    tls_skip_verify: Mapped[bool] = mapped_column(Boolean, nullable=False)
    last_delivery_at: Mapped[datetime | None] = mapped_column(
        UtcDateTime, nullable=True
    )
    last_delivery_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    last_delivery_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class HttpAccountRow(Base):
    __tablename__ = "http_accounts"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    auth_type: Mapped[str] = mapped_column(String(16), nullable=False)
    username: Mapped[str | None] = mapped_column(String(256), nullable=True)
    secret_ciphertext: Mapped[str | None] = mapped_column(Text, nullable=True)
    headers_ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
    query_ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
    allowed_origins: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class InboundPathRow(Base):
    """One published inbound path. The path is unique across the site."""

    __tablename__ = "channel_inbound_paths"

    path: Mapped[str] = mapped_column(String(64), primary_key=True)
    channel_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("channels.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    node_id: Mapped[str] = mapped_column(String(64), nullable=False)


class InboundCredentialRow(Base):
    __tablename__ = "inbound_credentials"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    credential_type: Mapped[str] = mapped_column(String(32), nullable=False)
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    secret_ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class InboundRejectionRow(Base):
    """One refused call to a published inbound path."""

    __tablename__ = "channel_inbound_rejections"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    channel_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("channels.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    node_id: Mapped[str] = mapped_column(String(64), nullable=False)
    path: Mapped[str] = mapped_column(String(64), nullable=False)
    received_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, index=True)
    reason: Mapped[str] = mapped_column(String(32), nullable=False)
    method: Mapped[str] = mapped_column(String(16), nullable=False)
    headers: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    query: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    body: Mapped[str | None] = mapped_column(Text, nullable=True)


class InboundDedupRow(Base):
    """One in-flight or answered event id for a published inbound path."""

    __tablename__ = "channel_inbound_dedup"

    channel_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("channels.id", ondelete="CASCADE"),
        primary_key=True,
    )
    path: Mapped[str] = mapped_column(String(64), primary_key=True)
    event_id: Mapped[str] = mapped_column(Text, primary_key=True)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    headers: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    body: Mapped[Any] = mapped_column(JSONB, nullable=True)
    received_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, index=True)
    job_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)


class InboundDedupHitRow(Base):
    """How many dedup replays a channel's inbound trigger has served."""

    __tablename__ = "channel_inbound_dedup_hits"

    channel_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("channels.id", ondelete="CASCADE"),
        primary_key=True,
    )
    hit_count: Mapped[int] = mapped_column(Integer, nullable=False)


class ChannelVariableRow(Base):
    __tablename__ = "channel_variables"

    name: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB, nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class ChannelOwnedVariableRow(Base):
    __tablename__ = "channel_owned_variables"

    channel_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("channels.id", ondelete="CASCADE"),
        primary_key=True,
    )
    name: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB, nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class ChannelNodeExecutionRow(Base):
    __tablename__ = "channel_node_executions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    job_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("channel_runs.job_id", ondelete="CASCADE"),
        nullable=False,
    )
    node_id: Mapped[str] = mapped_column(String(64), nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    container_seq: Mapped[int | None] = mapped_column(Integer, nullable=True)
    round: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    output: Mapped[Any] = mapped_column(JSONB, nullable=True)
    output_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_detail: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    input: Mapped[Any] = mapped_column(JSONB, nullable=True)
    query_metrics: Mapped[QueryMetrics | None] = mapped_column(JSONB(none_as_null=True))
    input_totals: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)


class ChannelContainerRoundRow(Base):
    """One container round: the step the body read, clipped for storage."""

    __tablename__ = "channel_container_rounds"

    job_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("channel_runs.job_id", ondelete="CASCADE"),
        primary_key=True,
    )
    container_seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    round: Mapped[int] = mapped_column(Integer, primary_key=True)
    step: Mapped[Any] = mapped_column(JSONB, nullable=False)
    step_totals: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)


# Shared with SqlDatasetStore so a partial index predicate and its queries
# cannot drift. Alembic 0120 snapshots the same text.
CHANNEL_DATASET_ACTIVE_PREDICATE_SQL = "status IN ('loading', 'ready')"
CHANNEL_DATASET_DROPPED_PREDICATE_SQL = "status = 'dropped'"


class ChannelDatasetRow(Base):
    """Registry fact for one run-scoped dataset table.

    ``job_id`` is not a foreign key. The physical table is in the entity
    database, so deleting a run cannot drop it, and a cascade would erase the
    relation name first.
    """

    __tablename__ = "channel_datasets"
    __table_args__ = (
        Index("ix_channel_datasets_job_id", "job_id"),
        Index(
            "ix_channel_datasets_active_size",
            desc("size_bytes"),
            desc("created_at"),
            desc("id"),
            postgresql_where=text(CHANNEL_DATASET_ACTIVE_PREDICATE_SQL),
        ),
        Index(
            "ix_channel_datasets_active_expires_at",
            "expires_at",
            postgresql_where=text(CHANNEL_DATASET_ACTIVE_PREDICATE_SQL),
        ),
        Index(
            "ix_channel_datasets_dropped_created_at",
            "created_at",
            postgresql_where=text(CHANNEL_DATASET_DROPPED_PREDICATE_SQL),
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    job_id: Mapped[str] = mapped_column(String(64), nullable=False)
    root_job_id: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        index=True,
        default=lambda ctx: ctx.get_current_parameters()["job_id"],
    )
    node_id: Mapped[str] = mapped_column(String(64), nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    relation: Mapped[str | None] = mapped_column(Text, nullable=True)
    storage_kind: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pg_unlogged"
    )
    storage_uri: Mapped[str | None] = mapped_column(Text, nullable=True)
    columns: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    row_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)


class ChannelQueryFactRow(Base):
    __tablename__ = "channel_query_facts"

    job_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("channel_run_facts.job_id", ondelete="CASCADE"), primary_key=True
    )
    node_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    query_count: Mapped[int] = mapped_column(BigInteger)
    query_duration_ms: Mapped[int] = mapped_column(BigInteger)
    max_query_duration_ms: Mapped[int] = mapped_column(BigInteger)
    slow_query_count: Mapped[int] = mapped_column(BigInteger)
    rows_returned: Mapped[int] = mapped_column(BigInteger)
    measured_count: Mapped[int] = mapped_column(BigInteger)
    temp_read_bytes: Mapped[int] = mapped_column(BigInteger)
    temp_written_bytes: Mapped[int] = mapped_column(BigInteger)


class ChannelRunFactRow(Base):
    """One terminal channel_run Job. Kept after the run record and the Job are deleted."""

    __tablename__ = "channel_run_facts"
    __table_args__ = (
        Index(
            "ix_channel_run_facts_channel_target_finished",
            "channel_id",
            "target",
            "finished_at",
        ),
        Index("ix_channel_run_facts_finished", "finished_at"),
    )

    job_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    channel_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("channels.id", ondelete="CASCADE"),
        nullable=False,
    )
    finished_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    target: Mapped[str] = mapped_column(String(16), nullable=False, default="published")
    version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    retry_pending: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    trigger_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    outcome: Mapped[str | None] = mapped_column(String(16), nullable=True)
    duration_ms: Mapped[int] = mapped_column(BigInteger, nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    failed_node_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    rows_inserted: Mapped[int] = mapped_column(BigInteger, nullable=False)
    rows_updated: Mapped[int] = mapped_column(BigInteger, nullable=False)
    rows_deleted: Mapped[int] = mapped_column(BigInteger, nullable=False)
    rows_unchanged: Mapped[int] = mapped_column(BigInteger, nullable=False)


class ChannelRunStatsHourlyRow(Base):
    """Hour rollup rebuilt from channel_run_facts. Outlives the facts."""

    __tablename__ = "channel_run_stats_hourly"
    __table_args__ = (
        Index("ix_channel_run_stats_hourly_hour", "hour"),
    )

    hour: Mapped[datetime] = mapped_column(UtcDateTime, primary_key=True)
    channel_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("channels.id", ondelete="CASCADE"),
        primary_key=True,
    )
    target: Mapped[str] = mapped_column(
        String(16), primary_key=True, default="published"
    )
    trigger_kind: Mapped[str] = mapped_column(String(32), primary_key=True)
    succeeded_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    failed_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    retried_count: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    cancelled_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    skipped_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    duration_buckets: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    rows_inserted: Mapped[int] = mapped_column(BigInteger, nullable=False)
    rows_updated: Mapped[int] = mapped_column(BigInteger, nullable=False)
    rows_deleted: Mapped[int] = mapped_column(BigInteger, nullable=False)
    rows_unchanged: Mapped[int] = mapped_column(BigInteger, nullable=False)
    error_counts: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
    )


class ChannelInboundStatsHourlyRow(Base):
    """Hourly inbound admission counts. One row per outcome."""

    __tablename__ = "channel_inbound_stats_hourly"
    __table_args__ = (
        Index("ix_channel_inbound_stats_hourly_hour", "hour"),
    )

    hour: Mapped[datetime] = mapped_column(UtcDateTime, primary_key=True)
    channel_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("channels.id", ondelete="CASCADE"),
        primary_key=True,
    )
    outcome: Mapped[str] = mapped_column(String(64), primary_key=True)
    count: Mapped[int] = mapped_column(BigInteger, nullable=False)


class InboundResponseRow(Base):
    """An HTTP wait can outlive a discarded run and its Job."""

    __tablename__ = "channel_inbound_responses"

    job_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    deadline: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, index=True)
    closed: Mapped[bool] = mapped_column(Boolean, nullable=False)
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
