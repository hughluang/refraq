"""Create channel run statistics tables.

Revision ID: 0116_channel_run_stats
Revises: 0115_entity_monitoring
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0116_channel_run_stats"
down_revision: Union[str, None] = "0115_entity_monitoring"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "channel_run_facts",
        sa.Column("job_id", sa.String(length=64), primary_key=True),
        sa.Column("channel_id", sa.String(length=64), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("trigger_kind", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("outcome", sa.String(length=16), nullable=True),
        sa.Column("duration_ms", sa.BigInteger(), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("failed_node_id", sa.String(length=64), nullable=True),
        sa.Column("rows_inserted", sa.BigInteger(), nullable=False),
        sa.Column("rows_updated", sa.BigInteger(), nullable=False),
        sa.Column("rows_deleted", sa.BigInteger(), nullable=False),
        sa.Column("rows_unchanged", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(
            ["channel_id"], ["channels.id"], ondelete="CASCADE"
        ),
    )
    op.create_index(
        "ix_channel_run_facts_channel_finished",
        "channel_run_facts",
        ["channel_id", "finished_at"],
    )
    op.create_index(
        "ix_channel_run_facts_finished",
        "channel_run_facts",
        ["finished_at"],
    )
    op.create_table(
        "channel_run_stats_hourly",
        sa.Column("hour", sa.DateTime(timezone=True), primary_key=True),
        sa.Column("channel_id", sa.String(length=64), primary_key=True),
        sa.Column("trigger_kind", sa.String(length=32), primary_key=True),
        sa.Column("succeeded_count", sa.BigInteger(), nullable=False),
        sa.Column("failed_count", sa.BigInteger(), nullable=False),
        sa.Column("cancelled_count", sa.BigInteger(), nullable=False),
        sa.Column("skipped_count", sa.BigInteger(), nullable=False),
        sa.Column(
            "duration_buckets",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("rows_inserted", sa.BigInteger(), nullable=False),
        sa.Column("rows_updated", sa.BigInteger(), nullable=False),
        sa.Column("rows_deleted", sa.BigInteger(), nullable=False),
        sa.Column("rows_unchanged", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(
            ["channel_id"], ["channels.id"], ondelete="CASCADE"
        ),
    )
    op.create_index(
        "ix_channel_run_stats_hourly_hour",
        "channel_run_stats_hourly",
        ["hour"],
    )
    op.create_table(
        "channel_inbound_stats_hourly",
        sa.Column("hour", sa.DateTime(timezone=True), primary_key=True),
        sa.Column("channel_id", sa.String(length=64), primary_key=True),
        sa.Column("outcome", sa.String(length=64), primary_key=True),
        sa.Column("count", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(
            ["channel_id"], ["channels.id"], ondelete="CASCADE"
        ),
    )
    op.create_index(
        "ix_channel_inbound_stats_hourly_hour",
        "channel_inbound_stats_hourly",
        ["hour"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_channel_inbound_stats_hourly_hour",
        table_name="channel_inbound_stats_hourly",
    )
    op.drop_table("channel_inbound_stats_hourly")
    op.drop_index(
        "ix_channel_run_stats_hourly_hour", table_name="channel_run_stats_hourly"
    )
    op.drop_table("channel_run_stats_hourly")
    op.drop_index("ix_channel_run_facts_finished", table_name="channel_run_facts")
    op.drop_index(
        "ix_channel_run_facts_channel_finished", table_name="channel_run_facts"
    )
    op.drop_table("channel_run_facts")
