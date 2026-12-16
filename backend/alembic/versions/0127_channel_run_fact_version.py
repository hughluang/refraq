"""Keep the executed Channel version when run details expire."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0127_channel_run_fact_version"
down_revision = "0126_entity_access_hourly"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("channel_run_facts", sa.Column("version", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("channel_run_facts", "version")
