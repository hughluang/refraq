"""Entity Membership rows.

Revision ID: 0136_entity_memberships
Revises: 0135_mirror_ca
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0136_entity_memberships"
down_revision: Union[str, None] = "0135_mirror_ca"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "entity_memberships",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("entity_id", sa.String(length=64), nullable=False),
        sa.Column("subject_type", sa.String(length=16), nullable=False),
        sa.Column("subject_id", sa.String(length=64), nullable=False),
        sa.Column("definition", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("access_policy", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(
            ["entity_id"],
            ["business_entities.id"],
            name="fk_entity_memberships_entity_id",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "entity_id",
            "subject_type",
            "subject_id",
            name="uq_entity_memberships_entity_subject",
        ),
        sa.CheckConstraint(
            "definition OR access_policy",
            name="ck_entity_memberships_capability",
        ),
        sa.CheckConstraint(
            "subject_type IN ('user', 'role', 'group')",
            name="ck_entity_memberships_subject_type",
        ),
    )
    op.create_index(
        "ix_entity_memberships_entity_id",
        "entity_memberships",
        ["entity_id"],
    )
    op.create_index(
        "ix_entity_memberships_subject_entity",
        "entity_memberships",
        ["subject_type", "subject_id", "entity_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_entity_memberships_subject_entity", table_name="entity_memberships"
    )
    op.drop_index("ix_entity_memberships_entity_id", table_name="entity_memberships")
    op.drop_table("entity_memberships")
