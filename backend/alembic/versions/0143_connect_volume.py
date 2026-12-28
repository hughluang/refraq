"""Retire device credentials and require a fresh site check before resuming CDC."""

from alembic import op

revision = "0143_connect_volume"
down_revision = "0142_standard_cdc"
branch_labels = depends_on = None


def upgrade():
    # Retain encrypted settings, bindings, offsets and the separate audit trail.
    op.execute("""
        UPDATE mirror_setup
        SET status = (status::jsonb - ARRAY[
            'pair','until','device','agent_until','installed','staged','files','live',
            'runtime_until','configured'
        ]::text[])::json,
        revision = revision + 1
    """)


def downgrade():
    raise RuntimeError("Restore the pre-upgrade backup to recover device enrollment")
