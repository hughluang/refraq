"""Add Business Domains, native domain_id FKs, channel projections, and channel_entity_refs.

Revision ID: 0109_domains_and_channel_projections
Revises: 0108_oauth_delegation_and_scim
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0109_domains_and_channel_projections"
down_revision: Union[str, None] = "0108_oauth_delegation_and_scim"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _graph_trigger_type(graph: object) -> str | None:
    if not isinstance(graph, dict):
        return None
    nodes = graph.get("nodes")
    if not isinstance(nodes, list):
        return None
    found: str | None = None
    for node in nodes:
        if not isinstance(node, dict):
            continue
        node_type = node.get("type")
        if isinstance(node_type, str) and node_type.startswith("trigger."):
            if found is not None:
                return None
            found = node_type
    return found


def _extract_entity_refs(graph: object) -> list[tuple[str, str]]:
    if not isinstance(graph, dict):
        return []
    nodes = graph.get("nodes")
    if not isinstance(nodes, list):
        return []
    refs: set[tuple[str, str]] = set()
    for node in nodes:
        if not isinstance(node, dict):
            continue
        node_type = node.get("type")
        config = node.get("config")
        if not isinstance(config, dict):
            continue
        entity_id = config.get("entity_id")
        if not isinstance(entity_id, str) or not entity_id:
            continue
        if node_type == "write.entity":
            refs.add((entity_id, "write"))
        elif node_type in ("read.entity", "read.changes", "volume.changes_dataset"):
            refs.add((entity_id, "read"))
    return sorted(refs)


def upgrade() -> None:
    op.create_table(
        "domains",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("name_key", sa.String(length=512), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "parent_id",
            sa.String(length=64),
            sa.ForeignKey("domains.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_domains_parent_id", "domains", ["parent_id"])
    op.execute(
        "CREATE UNIQUE INDEX uq_domains_parent_name_key "
        "ON domains (COALESCE(parent_id, ''), name_key)"
    )

    op.add_column(
        "business_entities",
        sa.Column(
            "domain_id",
            sa.String(length=64),
            sa.ForeignKey("domains.id", ondelete="RESTRICT"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_business_entities_domain_id", "business_entities", ["domain_id"]
    )

    op.add_column(
        "channels",
        sa.Column(
            "domain_id",
            sa.String(length=64),
            sa.ForeignKey("domains.id", ondelete="RESTRICT"),
            nullable=True,
        ),
    )
    op.create_index("ix_channels_domain_id", "channels", ["domain_id"])
    op.add_column(
        "channels",
        sa.Column("draft_trigger_type", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "channels",
        sa.Column("published_version_number", sa.Integer(), nullable=True),
    )
    op.add_column(
        "channels",
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "channels",
        sa.Column("published_trigger_type", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "channels",
        sa.Column(
            "draft_ahead",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
    )

    op.create_table(
        "channel_entity_refs",
        sa.Column(
            "channel_id",
            sa.String(length=64),
            sa.ForeignKey("channels.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("scope", sa.String(length=16), primary_key=True),
        sa.Column("entity_id", sa.String(length=64), primary_key=True),
        sa.Column("role", sa.String(length=16), primary_key=True),
        sa.CheckConstraint(
            "scope IN ('published', 'draft')",
            name="ck_channel_entity_refs_scope",
        ),
        sa.CheckConstraint(
            "role IN ('write', 'read')",
            name="ck_channel_entity_refs_role",
        ),
    )
    op.create_index(
        "ix_channel_entity_refs_entity_scope_role",
        "channel_entity_refs",
        ["entity_id", "scope", "role"],
    )
    op.create_index(
        "ix_channel_entity_refs_channel_scope",
        "channel_entity_refs",
        ["channel_id", "scope"],
    )

    # Backfill existing channels and channel_entity_refs.
    conn = op.get_bind()
    channels = conn.execute(
        sa.text("SELECT id, draft_graph, draft_updated_at FROM channels")
    ).fetchall()
    versions = conn.execute(
        sa.text(
            "SELECT DISTINCT ON (channel_id) channel_id, number, graph, published_at "
            "FROM channel_versions ORDER BY channel_id, number DESC"
        )
    ).fetchall()
    latest_by_channel = {row.channel_id: row for row in versions}

    for ch in channels:
        draft_trigger = _graph_trigger_type(ch.draft_graph)
        latest = latest_by_channel.get(ch.id)
        if latest is not None:
            pub_num = latest.number
            pub_at = latest.published_at
            pub_trigger = _graph_trigger_type(latest.graph)
            draft_ahead = bool(ch.draft_updated_at > pub_at)
        else:
            pub_num = None
            pub_at = None
            pub_trigger = None
            draft_ahead = True

        conn.execute(
            sa.text(
                "UPDATE channels SET "
                "draft_trigger_type = :dt, "
                "published_version_number = :pn, "
                "published_at = :pa, "
                "published_trigger_type = :pt, "
                "draft_ahead = :da "
                "WHERE id = :cid"
            ),
            {
                "dt": draft_trigger,
                "pn": pub_num,
                "pa": pub_at,
                "pt": pub_trigger,
                "da": draft_ahead,
                "cid": ch.id,
            },
        )
        for entity_id, role in _extract_entity_refs(ch.draft_graph):
            conn.execute(
                sa.text(
                    "INSERT INTO channel_entity_refs (channel_id, scope, entity_id, role) "
                    "VALUES (:cid, 'draft', :eid, :role) ON CONFLICT DO NOTHING"
                ),
                {"cid": ch.id, "eid": entity_id, "role": role},
            )
        if latest is not None:
            for entity_id, role in _extract_entity_refs(latest.graph):
                conn.execute(
                    sa.text(
                        "INSERT INTO channel_entity_refs (channel_id, scope, entity_id, role) "
                        "VALUES (:cid, 'published', :eid, :role) ON CONFLICT DO NOTHING"
                    ),
                    {"cid": ch.id, "eid": entity_id, "role": role},
                )


def downgrade() -> None:
    op.drop_index("ix_channel_entity_refs_channel_scope", table_name="channel_entity_refs")
    op.drop_index("ix_channel_entity_refs_entity_scope_role", table_name="channel_entity_refs")
    op.drop_table("channel_entity_refs")

    op.drop_column("channels", "draft_ahead")
    op.drop_column("channels", "published_trigger_type")
    op.drop_column("channels", "published_at")
    op.drop_column("channels", "published_version_number")
    op.drop_column("channels", "draft_trigger_type")
    op.drop_index("ix_channels_domain_id", table_name="channels")
    op.drop_column("channels", "domain_id")

    op.drop_index("ix_business_entities_domain_id", table_name="business_entities")
    op.drop_column("business_entities", "domain_id")

    op.execute("DROP INDEX IF EXISTS uq_domains_parent_name_key")
    op.drop_index("ix_domains_parent_id", table_name="domains")
    op.drop_table("domains")
