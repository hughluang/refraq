"""Create service_events table for API and MCP failure/slow telemetry.

Revision ID: 0113_service_events
Revises: 0112_user_dashboard_layouts
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0113_service_events"
down_revision: Union[str, None] = "0112_user_dashboard_layouts"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "service_events",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=False),
        sa.Column("process", sa.String(length=32), nullable=False),
        sa.Column("surface", sa.String(length=32), nullable=False),
        sa.Column("route_or_tool", sa.String(length=256), nullable=False),
        sa.Column("method", sa.String(length=16), nullable=True),
        sa.Column("status_code", sa.Integer(), nullable=True),
        sa.Column("user_id", sa.String(length=64), nullable=True),
        sa.Column("actor_token_id", sa.String(length=64), nullable=True),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
    )
    op.create_index("ix_service_events_created_at", "service_events", ["created_at"])
    op.create_index("ix_service_events_request_id", "service_events", ["request_id"])
    op.create_index(
        "ix_service_events_process_code", "service_events", ["process", "code"]
    )


def downgrade() -> None:
    op.drop_index("ix_service_events_process_code", table_name="service_events")
    op.drop_index("ix_service_events_request_id", table_name="service_events")
    op.drop_index("ix_service_events_created_at", table_name="service_events")
    op.drop_table("service_events")
