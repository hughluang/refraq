"""Create entity_access_hourly rollup table and watermark state.

Revision ID: 0126_entity_access_hourly
Revises: 0125_catalog_embeddings_hnsw
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0126_entity_access_hourly"
down_revision: Union[str, None] = "0125_catalog_embeddings_hnsw"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "entity_access_hourly",
        sa.Column("entity_id", sa.String(length=64), nullable=False),
        sa.Column("hour", sa.DateTime(timezone=True), nullable=False),
        sa.Column("surface", sa.String(length=16), nullable=False),
        sa.Column("verb", sa.String(length=32), nullable=False),
        sa.Column("outcome_code", sa.String(length=64), nullable=False),
        sa.Column("calls", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint(
            "entity_id",
            "hour",
            "surface",
            "verb",
            "outcome_code",
            name="pk_entity_access_hourly",
        ),
    )
    op.create_index(
        "ix_entity_access_hourly_hour_entity",
        "entity_access_hourly",
        ["hour", "entity_id"],
    )
    op.create_table(
        "entity_access_rollup_state",
        sa.Column("key", sa.String(length=32), nullable=False),
        sa.Column("rolled_through", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("key", name="pk_entity_access_rollup_state"),
    )


def downgrade() -> None:
    op.drop_table("entity_access_rollup_state")
    op.drop_index(
        "ix_entity_access_hourly_hour_entity",
        table_name="entity_access_hourly",
    )
    op.drop_table("entity_access_hourly")
