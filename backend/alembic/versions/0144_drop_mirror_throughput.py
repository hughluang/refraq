"""Drop unused CDC throughput samples after progress observations replaced them."""

from alembic import op

revision = "0144_drop_mirror_throughput"
down_revision = "0143_connect_volume"
branch_labels = depends_on = None


def upgrade():
    op.drop_table("source_mirror_throughput")


def downgrade():
    raise RuntimeError("Restore the pre-upgrade backup to recover throughput samples")
