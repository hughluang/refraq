"""Replace the single User Role column with a many-to-many assignment table."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0139_user_roles"
down_revision: Union[str, None] = "0138_permission_catalog"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "user_roles",
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("role_id", sa.String(length=64), nullable=False),
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("assigned_by", sa.String(length=64), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["role_id"], ["roles.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("user_id", "role_id"),
    )
    op.create_index("ix_user_roles_role_id", "user_roles", ["role_id"])
    op.create_index("ix_user_roles_user_id", "user_roles", ["user_id"])
    op.add_column(
        "users",
        sa.Column("roles_revision", sa.Integer(), nullable=False, server_default="1"),
    )

    conn = op.get_bind()
    assigned_at = datetime.now(timezone.utc)
    source_rows = conn.execute(
        sa.text(
            "SELECT id, role_id FROM users WHERE role_id IS NOT NULL ORDER BY id"
        )
    ).mappings().all()
    for row in source_rows:
        conn.execute(
            sa.text(
                "INSERT INTO user_roles (user_id, role_id, assigned_at, assigned_by) "
                "VALUES (:user_id, :role_id, :assigned_at, NULL)"
            ),
            {
                "user_id": row["id"],
                "role_id": row["role_id"],
                "assigned_at": assigned_at,
            },
        )

    copied = conn.execute(sa.text("SELECT COUNT(*) FROM user_roles")).scalar_one()
    expected = conn.execute(
        sa.text("SELECT COUNT(*) FROM users WHERE role_id IS NOT NULL")
    ).scalar_one()
    if int(copied) != int(expected):
        raise RuntimeError("user_roles migration assignment count mismatch")

    mismatched = conn.execute(
        sa.text(
            "SELECT COUNT(*) FROM users u "
            "WHERE u.role_id IS NOT NULL AND NOT EXISTS ("
            "SELECT 1 FROM user_roles ur "
            "WHERE ur.user_id = u.id AND ur.role_id = u.role_id)"
        )
    ).scalar_one()
    if int(mismatched) != 0:
        raise RuntimeError("user_roles migration per-user assignment mismatch")

    holder_mismatch = conn.execute(
        sa.text(
            "SELECT COUNT(*) FROM ("
            "SELECT r.id FROM roles r "
            "LEFT JOIN users u ON u.role_id = r.id "
            "LEFT JOIN user_roles ur ON ur.role_id = r.id "
            "GROUP BY r.id "
            "HAVING COUNT(DISTINCT u.id) <> COUNT(DISTINCT ur.user_id)"
            ") AS drift"
        )
    ).scalar_one()
    if int(holder_mismatch) != 0:
        raise RuntimeError("user_roles migration Role holder count mismatch")

    conn.execute(
        sa.text(
            "INSERT INTO audit_events (id, created_at, resource_type, resource_id, "
            "action, result, detail) VALUES ("
            ":id, CURRENT_TIMESTAMP, 'user_roles', :revision, "
            "'user_roles.migrate', 'success', :detail)"
        ).bindparams(sa.bindparam("detail", type_=JSONB)),
        {
            "id": f"aud_{uuid.uuid4().hex[:12]}",
            "revision": revision,
            "detail": {"source": "0139_user_roles", "copied": int(copied)},
        },
    )

    inspector = sa.inspect(conn)
    for fk in inspector.get_foreign_keys("users"):
        if fk.get("constrained_columns") == ["role_id"] and fk.get("name"):
            op.drop_constraint(fk["name"], "users", type_="foreignkey")
            break
    op.drop_column("users", "role_id")


def downgrade() -> None:
    raise RuntimeError(
        "Multi-Role assignments cannot be collapsed. Restore the pre-upgrade backup."
    )
