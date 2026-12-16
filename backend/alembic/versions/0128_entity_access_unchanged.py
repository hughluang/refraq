"""Keep matched unchanged Channel rows separate from mutations."""

import sqlalchemy as sa
from alembic import op

revision = "0128_entity_access_unchanged"
down_revision = "0127_channel_run_fact_version"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "entity_access_logs", sa.Column("unchanged_rows", sa.Integer(), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("entity_access_logs", "unchanged_rows")
