"""Site trust anchors and per-Source transport selections."""

from alembic import op
import sqlalchemy as sa

revision = "0135_mirror_ca"
down_revision = "0134_mirror_setup"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "mirror_ca",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("enabled", sa.Boolean, nullable=False),
        sa.Column("revision", sa.Integer, nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("certificates", sa.JSON, nullable=False),
        sa.Column("ciphertext", sa.Text, nullable=False),
    )
    op.create_table(
        "mirror_ca_binding",
        sa.Column(
            "source_id", sa.String(64), sa.ForeignKey("sources.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("role", sa.String(16), primary_key=True),
        sa.Column("ca_id", sa.String(64), sa.ForeignKey("mirror_ca.id"), nullable=False),
    )
    op.create_index("ix_mirror_ca_binding_ca_id", "mirror_ca_binding", ["ca_id"])


def downgrade():
    op.drop_table("mirror_ca_binding")
    op.drop_table("mirror_ca")
