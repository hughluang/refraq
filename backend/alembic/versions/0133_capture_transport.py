"""Persist the non-secret Kafka setup fields on each Source."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0133_capture_transport"
down_revision = "0132_channel_order"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("sources", sa.Column("capture_transport", JSONB(), nullable=True))


def downgrade():
    op.drop_column("sources", "capture_transport")
