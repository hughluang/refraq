"""Retain per-node Dataset Query measurements with terminal run facts."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0130_channel_query_facts"
down_revision = "0129_entity_last_write"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("channel_node_executions", sa.Column("query_metrics", JSONB()))
    op.create_table(
        "channel_query_facts",
        sa.Column("job_id", sa.String(64),
                  sa.ForeignKey("channel_run_facts.job_id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("node_id", sa.String(64), primary_key=True),
        sa.Column("query_count", sa.BigInteger(), nullable=False),
        sa.Column("query_duration_ms", sa.BigInteger(), nullable=False),
        sa.Column("max_query_duration_ms", sa.BigInteger(), nullable=False),
        sa.Column("slow_query_count", sa.BigInteger(), nullable=False),
        sa.Column("rows_returned", sa.BigInteger(), nullable=False),
        sa.Column("measured_count", sa.BigInteger(), nullable=False),
        sa.Column("temp_read_bytes", sa.BigInteger(), nullable=False),
        sa.Column("temp_written_bytes", sa.BigInteger(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("channel_query_facts")
    op.drop_column("channel_node_executions", "query_metrics")
