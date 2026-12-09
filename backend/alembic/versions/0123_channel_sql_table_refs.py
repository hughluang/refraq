"""Store entity-database SQL relation names separately from entity ids.

``channel_sql_table_refs`` keeps the table name written in a channel graph.
Readers bind that name to a Business Entity that exists at read time.
Existing drafts and the latest published version are backfilled.

Revision ID: 0123_channel_sql_table_refs
Revises: 0122_channel_monitoring_stats
"""

from __future__ import annotations

import json
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0123_channel_sql_table_refs"
down_revision: Union[str, None] = "0122_channel_monitoring_stats"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "channel_sql_table_refs",
        sa.Column(
            "channel_id",
            sa.String(length=64),
            sa.ForeignKey("channels.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("scope", sa.String(length=16), primary_key=True),
        sa.Column("table_name", sa.String(length=63), primary_key=True),
        sa.Column("role", sa.String(length=16), primary_key=True),
        sa.CheckConstraint(
            "scope IN ('published', 'draft')",
            name="ck_channel_sql_table_refs_scope",
        ),
        sa.CheckConstraint(
            "role IN ('write', 'read')",
            name="ck_channel_sql_table_refs_role",
        ),
    )
    op.create_index(
        "ix_channel_sql_table_refs_table_scope_role",
        "channel_sql_table_refs",
        ["table_name", "scope", "role"],
    )
    op.create_index(
        "ix_channel_sql_table_refs_channel_scope",
        "channel_sql_table_refs",
        ["channel_id", "scope"],
    )
    _backfill()


def downgrade() -> None:
    op.drop_index(
        "ix_channel_sql_table_refs_channel_scope",
        table_name="channel_sql_table_refs",
    )
    op.drop_index(
        "ix_channel_sql_table_refs_table_scope_role",
        table_name="channel_sql_table_refs",
    )
    op.drop_table("channel_sql_table_refs")


def _backfill() -> None:
    from backend.channel.entity_refs import project_graph

    conn = op.get_bind()
    insert_sql = sa.text(
        "INSERT INTO channel_sql_table_refs (channel_id, scope, table_name, role) "
        "VALUES (:cid, :scope, :table_name, :role) ON CONFLICT DO NOTHING"
    )
    drafts = conn.execute(sa.text("SELECT id, draft_graph FROM channels")).fetchall()
    for row in drafts:
        _insert_sql_refs(conn, insert_sql, row.id, "draft", row.draft_graph, project_graph)
    published = conn.execute(
        sa.text(
            "SELECT DISTINCT ON (channel_id) channel_id, graph "
            "FROM channel_versions ORDER BY channel_id, number DESC"
        )
    ).fetchall()
    for row in published:
        _insert_sql_refs(
            conn, insert_sql, row.channel_id, "published", row.graph, project_graph
        )


def _graph_dict(value: object) -> dict | None:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return None
    if isinstance(value, dict):
        return value
    return None


def _insert_sql_refs(conn, insert_sql, channel_id: str, scope: str, graph, project_graph) -> None:
    parsed = _graph_dict(graph)
    if parsed is None:
        return
    graph = parsed
    for table_name, role in sorted(project_graph(graph).sql):
        conn.execute(
            insert_sql,
            {
                "cid": channel_id,
                "scope": scope,
                "table_name": table_name,
                "role": role,
            },
        )
