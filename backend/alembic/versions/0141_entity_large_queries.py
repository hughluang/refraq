"""Private metadata and reservations for asynchronous Entity queries."""

import sqlalchemy as sa
from alembic import op

revision = "0141_entity_large_queries"
down_revision = "0140_view_generations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "entity_large_queries",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("job_id", sa.String(64), unique=True, nullable=False),
        sa.Column("user_id", sa.String(128), nullable=False),
        sa.Column("token_id", sa.String(128), nullable=False),
        sa.Column("client_id", sa.Text()),
        sa.Column("request_id", sa.Text()),
        sa.Column("request_hash", sa.String(64)),
        sa.Column("sql_hash", sa.String(64), nullable=False),
        sa.Column("encrypted_sql", sa.Text()),
        sa.Column("access_hash", sa.String(64), nullable=False),
        sa.Column("entities", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("reserved_bytes", sa.BigInteger(), nullable=False),
        sa.Column("manifest", sa.JSON()),
        sa.UniqueConstraint(
            "user_id", "request_hash", name="uq_entity_large_query_request"
        ),
    )
    op.create_index(
        "ix_entity_large_query_expiry", "entity_large_queries", ["expires_at"]
    )


def downgrade() -> None:
    op.drop_table("entity_large_queries")
