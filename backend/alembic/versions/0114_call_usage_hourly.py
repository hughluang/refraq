"""Create call_usage_hourly table for aggregated HTTP and MCP call usage.

Revision ID: 0114_call_usage_hourly
Revises: 0113_service_events
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0114_call_usage_hourly"
down_revision: Union[str, None] = "0113_service_events"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "call_usage_hourly",
        sa.Column("hour", sa.DateTime(timezone=True), primary_key=True),
        sa.Column("surface", sa.String(length=32), primary_key=True),
        sa.Column("target", sa.String(length=256), primary_key=True),
        sa.Column("outcome", sa.String(length=64), primary_key=True),
        sa.Column("credential_kind", sa.String(length=32), primary_key=True),
        sa.Column("actor_token_id", sa.String(length=64), primary_key=True),
        sa.Column("user_id", sa.String(length=64), primary_key=True),
        sa.Column("call_count", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("error_count", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column(
            "duration_buckets",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_call_usage_hourly_hour_surface",
        "call_usage_hourly",
        ["hour", "surface"],
    )


def downgrade() -> None:
    op.drop_index("ix_call_usage_hourly_hour_surface", table_name="call_usage_hourly")
    op.drop_table("call_usage_hourly")
