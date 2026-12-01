"""Add channel_call_refs projection table and backfill from channel graphs.

Revision ID: 0111_channel_call_refs
Revises: 0110_entity_title_attribute
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0111_channel_call_refs"
down_revision: Union[str, None] = "0110_entity_title_attribute"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _extract_call_refs(graph: object) -> list[str]:
    """Return sorted unique target channel ids from action.call_channel nodes."""
    if not isinstance(graph, dict):
        return []
    nodes = graph.get("nodes")
    if not isinstance(nodes, list):
        return []
    targets: set[str] = set()
    for node in nodes:
        if not isinstance(node, dict) or node.get("type") != "action.call_channel":
            continue
        config = node.get("config")
        if not isinstance(config, dict):
            continue
        target_id = config.get("channel_id")
        if isinstance(target_id, str) and target_id:
            targets.add(target_id)
    return sorted(targets)


def upgrade() -> None:
    op.create_table(
        "channel_call_refs",
        sa.Column(
            "channel_id",
            sa.String(length=64),
            sa.ForeignKey("channels.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("scope", sa.String(length=16), primary_key=True),
        sa.Column("target_channel_id", sa.String(length=64), primary_key=True),
        sa.CheckConstraint(
            "scope IN ('published', 'draft')",
            name="ck_channel_call_refs_scope",
        ),
    )
    op.create_index(
        "ix_channel_call_refs_target_scope",
        "channel_call_refs",
        ["target_channel_id", "scope"],
    )

    conn = op.get_bind()
    channels = conn.execute(
        sa.text("SELECT id, draft_graph FROM channels")
    ).fetchall()
    versions = conn.execute(
        sa.text(
            "SELECT DISTINCT ON (channel_id) channel_id, graph "
            "FROM channel_versions ORDER BY channel_id, number DESC"
        )
    ).fetchall()
    latest_by_channel = {row.channel_id: row for row in versions}

    for ch in channels:
        for target_id in _extract_call_refs(ch.draft_graph):
            conn.execute(
                sa.text(
                    "INSERT INTO channel_call_refs (channel_id, scope, target_channel_id) "
                    "VALUES (:cid, 'draft', :tid) ON CONFLICT DO NOTHING"
                ),
                {"cid": ch.id, "tid": target_id},
            )
        latest = latest_by_channel.get(ch.id)
        if latest is not None:
            for target_id in _extract_call_refs(latest.graph):
                conn.execute(
                    sa.text(
                        "INSERT INTO channel_call_refs (channel_id, scope, target_channel_id) "
                        "VALUES (:cid, 'published', :tid) ON CONFLICT DO NOTHING"
                    ),
                    {"cid": ch.id, "tid": target_id},
                )


def downgrade() -> None:
    op.drop_index(
        "ix_channel_call_refs_target_scope", table_name="channel_call_refs"
    )
    op.drop_table("channel_call_refs")
