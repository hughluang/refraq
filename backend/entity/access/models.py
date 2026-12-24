"""ORM for Entity access policy in the metadata database."""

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
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.db import Base
from backend.core.time import UtcDateTime


class PresentationLadderRow(Base):
    __tablename__ = "entity_presentation_ladders"

    entity_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("business_entities.id", ondelete="CASCADE"), primary_key=True
    )
    attribute_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    levels: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class AccessProfileRow(Base):
    __tablename__ = "entity_access_profiles"
    __table_args__ = (
        UniqueConstraint("entity_id", "key", name="uq_entity_access_profiles_key"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    entity_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("business_entities.id", ondelete="CASCADE"), nullable=False
    )
    key: Mapped[str] = mapped_column(String(63), nullable=False)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    columns: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class AccessGrantRow(Base):
    __tablename__ = "entity_access_grants"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    entity_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("business_entities.id", ondelete="CASCADE"), nullable=False
    )
    subject_type: Mapped[str] = mapped_column(String(16), nullable=False)
    subject_id: Mapped[str] = mapped_column(String(64), nullable=False)
    profile_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("entity_access_profiles.id", ondelete="RESTRICT"),
        nullable=False,
    )
    row_rule: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    actions: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    locked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    valid_until: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class AccessRestrictionRow(Base):
    __tablename__ = "entity_access_restrictions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    entity_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("business_entities.id", ondelete="CASCADE"), nullable=False
    )
    applies_to: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    row_rule: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    deny_columns: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    ceilings: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    actions: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class PolicyRevisionRow(Base):
    __tablename__ = "entity_access_revisions"
    __table_args__ = (
        CheckConstraint(
            "requested_generation >= applied_generation AND applied_generation >= 0",
            name="ck_entity_access_generations",
        ),
    )
    requested_generation: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    applied_generation: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")

    entity_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("business_entities.id", ondelete="CASCADE"),
        primary_key=True,
    )
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    views_revision: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class ProfileViewBindingRow(Base):
    __tablename__ = "entity_profile_view_bindings"

    entity_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("business_entities.id", ondelete="CASCADE"), primary_key=True
    )
    shape_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    head_version_id: Mapped[str] = mapped_column(String(64), nullable=False)
    policy_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    combo_key: Mapped[str] = mapped_column(Text, nullable=False)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    view_name: Mapped[str] = mapped_column(String(63), nullable=False)
    columns: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    ddl_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    sql: Mapped[str] = mapped_column(Text, nullable=False)


# Keep the predicate literal so prepared queries can use the same partial index.
LAST_SUCCESSFUL_WRITE_PREDICATE_SQL = """
    outcome_code = 'ok'
    AND verb IN (
        'channel-write', 'create', 'create-many', 'update', 'update-where',
        'upsert', 'delete', 'delete-where'
    )
    AND (row_count > 0 OR (verb = 'channel-write' AND unchanged_rows > 0))
"""


class EntityAccessLogRow(Base):
    __tablename__ = "entity_access_logs"
    __table_args__ = (
        Index(
            "ix_entity_access_logs_last_write",
            "entity_id",
            text("created_at DESC"),
            postgresql_where=text(LAST_SUCCESSFUL_WRITE_PREDICATE_SQL),
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, index=True)
    user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    pat_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    verb: Mapped[str] = mapped_column(String(32), nullable=False)
    effective_grant_ids: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    narrowing: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    view_name: Mapped[str | None] = mapped_column(String(63), nullable=True)
    policy_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    row_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    unchanged_rows: Mapped[int | None] = mapped_column(Integer, nullable=True)
    outcome_code: Mapped[str] = mapped_column(String(64), nullable=False)
    preview_subject_user_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sql_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    statement_summary: Mapped[str | None] = mapped_column(String(200), nullable=True)
    surface: Mapped[str] = mapped_column(String(16), nullable=False, default="data_api")
    query_shape: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)


class EntityAccessHourlyRow(Base):
    __tablename__ = "entity_access_hourly"
    __table_args__ = (
        Index("ix_entity_access_hourly_hour_entity", "hour", "entity_id"),
    )

    entity_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    hour: Mapped[datetime] = mapped_column(UtcDateTime, primary_key=True)
    surface: Mapped[str] = mapped_column(String(16), primary_key=True)
    verb: Mapped[str] = mapped_column(String(32), primary_key=True)
    outcome_code: Mapped[str] = mapped_column(String(64), primary_key=True)
    calls: Mapped[int] = mapped_column(BigInteger, nullable=False)


class EntityAccessRollupStateRow(Base):
    __tablename__ = "entity_access_rollup_state"

    key: Mapped[str] = mapped_column(String(32), primary_key=True)
    rolled_through: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
