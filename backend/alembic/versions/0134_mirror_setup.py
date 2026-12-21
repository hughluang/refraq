"""Console-owned Mirror connections, runtime registrations and Source permissions."""

from alembic import op
import sqlalchemy as sa

revision = "0134_mirror_setup"
down_revision = "0133_capture_transport"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "mirror_setup",
        sa.Column("scope", sa.String(80), primary_key=True),
        sa.Column("source_id", sa.String(64), sa.ForeignKey("sources.id", ondelete="CASCADE"), unique=True),
        sa.Column("revision", sa.Integer, nullable=False),
        sa.Column("ciphertext", sa.Text),
        sa.Column("status", sa.JSON, nullable=False),
    )
    op.execute("""INSERT INTO mirror_setup(scope,revision,status) VALUES ('site',0,'{}')""")
    op.execute("""UPDATE roles SET permissions = permissions - 'mirror:read' - 'mirror:write'
                  WHERE permissions ?| ARRAY['mirror:read','mirror:write']""")


def downgrade():
    op.drop_table("mirror_setup")
