"""Drop draft columns from channel run statistics.

An earlier form of 0116 created ``target`` and ``queue_ms``. The model does
not keep them. Databases created from the current 0116 already match.

Revision ID: 0117_channel_run_stats_shape
Revises: 0116_channel_run_stats
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0117_channel_run_stats_shape"
down_revision: Union[str, None] = "0116_channel_run_stats"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    fact_columns = {column["name"] for column in inspector.get_columns("channel_run_facts")}
    if "queue_ms" in fact_columns:
        op.drop_column("channel_run_facts", "queue_ms")
    if "target" in fact_columns:
        op.drop_column("channel_run_facts", "target")

    hourly_columns = {
        column["name"] for column in inspector.get_columns("channel_run_stats_hourly")
    }
    if "target" not in hourly_columns:
        return
    primary_key = inspector.get_pk_constraint("channel_run_stats_hourly")
    primary_name = primary_key.get("name")
    if primary_name:
        op.drop_constraint(primary_name, "channel_run_stats_hourly", type_="primary")
    op.drop_column("channel_run_stats_hourly", "target")
    op.create_primary_key(
        "channel_run_stats_hourly_pkey",
        "channel_run_stats_hourly",
        ["hour", "channel_id", "trigger_kind"],
    )


def downgrade() -> None:
    """The supported 0116 shape has neither column, so there is nothing to restore."""
