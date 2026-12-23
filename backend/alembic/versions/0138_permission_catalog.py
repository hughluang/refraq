"""Preserve previously bundled operations exactly once and version Role writes."""

import uuid

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0138_permission_catalog"
down_revision = "0137_entity_access_log_read"
branch_labels = None
depends_on = None

# Frozen upgrade contract. Future catalog edits must not change historical grants.
SPLITS = {
    "entity:read": "dictionary:read",
    "entity:write": "dictionary:write",
    "metadata:read": "type_mapping:read",
    "metadata:write": "type_mapping:write",
    "jobs:run": "jobs:read",
}


def expanded(keys: list[str]) -> list[str]:
    result = dict.fromkeys(keys)
    for old, new in SPLITS.items():
        if old in result:
            result[new] = None
    return list(result)


def _backfill(conn, table, column, eligible):
    counts = dict.fromkeys(SPLITS.values(), 0)
    scanned = changed = 0
    rows = conn.execute(sa.select(table.c.id, column, eligible).with_for_update())
    for record_id, original, applies in rows:
        scanned += 1
        expected = expanded(original) if applies else original
        if expected == original:
            continue
        updated = conn.scalar(
            sa.update(table)
            .where(table.c.id == record_id)
            .values({column: expected})
            .returning(column)
        )
        additions = {new for old, new in SPLITS.items() if old in original}
        if (
            updated != expected
            or len(updated) != len(set(updated))
            or set(updated) != set(original) | additions
        ):
            raise RuntimeError(
                f"Permission migration mismatch for {table.name} {record_id}"
            )
        changed += 1
        for key in additions.difference(original):
            counts[key] += 1
    return {"scanned": scanned, "changed": changed, "added": counts}


def migrate(conn):
    roles = sa.table(
        "roles", sa.column("id"), sa.column("key"), sa.column("permissions", JSONB)
    )
    clients = sa.table(
        "oauth_clients",
        sa.column("id"),
        sa.column("allowed_surfaces", JSONB),
        sa.column("allowed_scopes", JSONB),
    )
    detail = {
        "roles": _backfill(
            conn, roles, roles.c.permissions, roles.c.key != "super_admin"
        ),
        "oauth_clients": _backfill(
            conn,
            clients,
            clients.c.allowed_scopes,
            clients.c.allowed_surfaces.contains(["api"]),
        ),
    }
    conn.execute(
        sa.text("""
        INSERT INTO audit_events (id, created_at, resource_type, resource_id, action, result, detail)
        VALUES (:id, CURRENT_TIMESTAMP, 'permission_catalog', :revision,
                'permission_catalog.migrate', 'success', :detail)
    """).bindparams(sa.bindparam("detail", type_=JSONB)),
        {"id": f"aud_{uuid.uuid4().hex[:12]}", "revision": revision, "detail": detail},
    )


def upgrade() -> None:
    op.add_column(
        "roles", sa.Column("revision", sa.Integer, server_default="1", nullable=False)
    )
    migrate(op.get_bind())


def downgrade() -> None:
    raise RuntimeError(
        "Independent grants cannot be merged. Restore the pre-upgrade backup."
    )
