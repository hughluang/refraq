"""Create entity_volume_daily table and entity_access_logs monitoring indexes.

Revision ID: 0115_entity_monitoring
Revises: 0114_call_usage_hourly
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0115_entity_monitoring"
down_revision: Union[str, None] = "0114_call_usage_hourly"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "entity_volume_daily",
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("entity_id", sa.String(length=64), primary_key=True),
        sa.Column("row_estimate", sa.BigInteger(), nullable=False),
        sa.Column(
            "exact",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.create_index(
        "ix_entity_volume_daily_entity_day",
        "entity_volume_daily",
        ["entity_id", "day"],
    )
    op.create_index(
        "ix_entity_access_logs_entity_created_at",
        "entity_access_logs",
        ["entity_id", "created_at"],
    )
    op.create_index(
        "ix_entity_access_logs_outcome_created_at",
        "entity_access_logs",
        ["outcome_code", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_entity_access_logs_outcome_created_at",
        table_name="entity_access_logs",
    )
    op.drop_index(
        "ix_entity_access_logs_entity_created_at",
        table_name="entity_access_logs",
    )
    op.drop_index(
        "ix_entity_volume_daily_entity_day",
        table_name="entity_volume_daily",
    )
    op.drop_table("entity_volume_daily")
