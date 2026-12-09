"""Split published run statistics from draft runs and retries.

``channels.runs_unhealthy`` is the settled Runs pillar flag. Facts record
``target`` and ``retry_pending``. Hour rows keep ``retried`` and ``error_counts``
after the facts they were built from are purged.

Revision ID: 0122_channel_monitoring_stats
Revises: 0121_jobs_admission_dispatched_at
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0122_channel_monitoring_stats"
down_revision: Union[str, None] = "0121_jobs_admission_dispatched_at"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "channels",
        sa.Column(
            "runs_unhealthy",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.execute("UPDATE channels SET runs_unhealthy = failure_streak >= 3")
    op.alter_column("channels", "runs_unhealthy", server_default=None)
    op.create_index("ix_channels_runs_unhealthy", "channels", ["runs_unhealthy"])

    op.add_column(
        "channel_run_facts",
        sa.Column(
            "target",
            sa.String(length=16),
            nullable=False,
            server_default="published",
        ),
    )
    op.add_column(
        "channel_run_facts",
        sa.Column(
            "retry_pending",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.alter_column("channel_run_facts", "target", server_default=None)
    op.alter_column("channel_run_facts", "retry_pending", server_default=None)
    op.drop_index(
        "ix_channel_run_facts_channel_finished", table_name="channel_run_facts"
    )
    op.create_index(
        "ix_channel_run_facts_channel_target_finished",
        "channel_run_facts",
        ["channel_id", "target", "finished_at"],
    )

    op.add_column(
        "channel_run_stats_hourly",
        sa.Column(
            "target",
            sa.String(length=16),
            nullable=False,
            server_default="published",
        ),
    )
    op.add_column(
        "channel_run_stats_hourly",
        sa.Column(
            "retried_count",
            sa.BigInteger(),
            nullable=False,
            server_default="0",
        ),
    )
    op.add_column(
        "channel_run_stats_hourly",
        sa.Column(
            "error_counts",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.alter_column("channel_run_stats_hourly", "target", server_default=None)
    op.alter_column("channel_run_stats_hourly", "retried_count", server_default=None)
    op.alter_column("channel_run_stats_hourly", "error_counts", server_default=None)
    op.drop_constraint(
        "channel_run_stats_hourly_pkey", "channel_run_stats_hourly", type_="primary"
    )
    op.create_primary_key(
        "channel_run_stats_hourly_pkey",
        "channel_run_stats_hourly",
        ["hour", "channel_id", "target", "trigger_kind"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "channel_run_stats_hourly_pkey", "channel_run_stats_hourly", type_="primary"
    )
    op.drop_column("channel_run_stats_hourly", "error_counts")
    op.drop_column("channel_run_stats_hourly", "retried_count")
    op.drop_column("channel_run_stats_hourly", "target")
    op.create_primary_key(
        "channel_run_stats_hourly_pkey",
        "channel_run_stats_hourly",
        ["hour", "channel_id", "trigger_kind"],
    )
    op.drop_index(
        "ix_channel_run_facts_channel_target_finished",
        table_name="channel_run_facts",
    )
    op.create_index(
        "ix_channel_run_facts_channel_finished",
        "channel_run_facts",
        ["channel_id", "finished_at"],
    )
    op.drop_column("channel_run_facts", "retry_pending")
    op.drop_column("channel_run_facts", "target")
    op.drop_index("ix_channels_runs_unhealthy", table_name="channels")
    op.drop_column("channels", "runs_unhealthy")
