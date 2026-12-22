"""ORM for Entity Membership rows (metadata database)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.db import Base
from backend.core.time import UtcDateTime


class EntityMembershipRow(Base):
    __tablename__ = "entity_memberships"
    __table_args__ = (
        UniqueConstraint(
            "entity_id",
            "subject_type",
            "subject_id",
            name="uq_entity_memberships_entity_subject",
        ),
        CheckConstraint(
            "definition OR access_policy",
            name="ck_entity_memberships_capability",
        ),
        CheckConstraint(
            "subject_type IN ('user', 'role', 'group')",
            name="ck_entity_memberships_subject_type",
        ),
        Index(
            "ix_entity_memberships_subject_entity",
            "subject_type",
            "subject_id",
            "entity_id",
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    entity_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("business_entities.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    subject_type: Mapped[str] = mapped_column(String(16), nullable=False)
    subject_id: Mapped[str] = mapped_column(String(64), nullable=False)
    definition: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    access_policy: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
