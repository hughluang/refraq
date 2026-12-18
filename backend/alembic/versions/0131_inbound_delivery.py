"""Freeze trigger inputs and persist short-lived inbound response decisions."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0131_inbound_delivery"
down_revision = "0130_channel_query_facts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("channel_runs", sa.Column("trigger_input", JSONB()))
    # Follow explicit retry ancestry only. A pinned manual run alone proves no origin.
    op.execute("""
        WITH RECURSIVE inputs(id, channel_id, request) AS (
            SELECT id, input->>'channel_id', COALESCE(NULLIF(input->'request', 'null'::jsonb), '{}'::jsonb)
            FROM jobs WHERE kind = 'channel_run' AND trigger_kind = 'inbound'
            UNION ALL
            SELECT j.id, i.channel_id, i.request FROM jobs j JOIN inputs i
              ON j.trigger_ref = i.id AND j.input->>'retry_of_job_id' = i.id
             AND j.input->>'channel_id' = i.channel_id
            WHERE j.kind = 'channel_run' AND j.trigger_kind = 'retry'
        )
        UPDATE channel_runs r SET trigger_input = i.request
        FROM inputs i WHERE r.job_id = i.id AND r.channel_id = i.channel_id
    """)
    op.create_table(
        "channel_inbound_responses",
        sa.Column("job_id", sa.String(64), primary_key=True),
        sa.Column("deadline", sa.DateTime(timezone=True), nullable=False),
        sa.Column("closed", sa.Boolean(), nullable=False),
        sa.Column("payload", JSONB()),
    )
    op.create_index(
        "ix_channel_inbound_responses_deadline",
        "channel_inbound_responses",
        ["deadline"],
    )


def downgrade() -> None:
    op.drop_table("channel_inbound_responses")
    op.drop_column("channel_runs", "trigger_input")
