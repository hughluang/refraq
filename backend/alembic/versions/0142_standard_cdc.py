"""Retire per-source transport, protecting legacy enrollment and progress."""

import json

import sqlalchemy as sa
from alembic import op

from backend.core.secrets import decrypt_secret, encrypt_secret

revision = "0142_standard_cdc"
down_revision = "0141_entity_large_queries"
branch_labels = depends_on = None


def upgrade():
    conn = op.get_bind()
    # Never transfer one source's authority to the whole site.
    setup = sa.table("mirror_setup", sa.column("scope"), sa.column("revision"),
                     sa.column("status", sa.JSON), sa.column("ciphertext"))
    for row in conn.execute(sa.select(setup)).mappings().all():
        value = {}
        if row["scope"] != "site" and row["ciphertext"]:
            old = json.loads(decrypt_secret(row["ciphertext"]))
            ca = old.get("identities", {}).get("source", {}).get("ca")
            if ca:
                value = {"identities": {"source": {"ca": ca}}}
        conn.execute(setup.update().where(setup.c.scope == row["scope"]).values(
            status={}, revision=row["revision"] + 1,
            ciphertext=encrypt_secret(json.dumps(value)) if value else None))
    op.execute("DELETE FROM mirror_ca_binding")
    op.drop_column("sources", "capture_transport")


def downgrade():
    raise RuntimeError("Restore the pre-upgrade backup to recover retired transport credentials")
