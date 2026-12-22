"""Preserve site-wide access log visibility when splitting policy management."""

from alembic import op

revision = "0137_entity_access_log_read"
down_revision = "0136_entity_memberships"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        UPDATE roles
        SET permissions = permissions || '["entity:access_log_read"]'::jsonb
        WHERE permissions ? 'entity:access_manage'
          AND NOT (permissions ? 'entity:access_log_read')
          AND key <> 'super_admin'
    """)


def downgrade() -> None:
    op.execute("""
        UPDATE roles SET permissions = permissions - 'entity:access_log_read'
        WHERE permissions ? 'entity:access_log_read'
    """)
