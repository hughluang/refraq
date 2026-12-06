"""Persist the access surface on entity_access_logs.

Revision ID: 0119_entity_access_log_surface
Revises: 0118_channel_dataset_external_storage
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0119_entity_access_log_surface"
down_revision: Union[str, None] = "0118_channel_dataset_external_storage"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "entity_access_logs",
        sa.Column(
            "surface",
            sa.String(length=16),
            nullable=False,
            server_default="data_api",
        ),
    )
    op.execute(
        """
        UPDATE entity_access_logs
        SET surface = CASE
            WHEN verb = 'sql' THEN 'entity_mcp'
            WHEN verb IN ('channel-read', 'channel-write') THEN 'channel'
            WHEN verb = 'preview' THEN 'console'
        END
        WHERE verb IN ('sql', 'channel-read', 'channel-write', 'preview')
        """
    )
    op.alter_column("entity_access_logs", "surface", server_default=None)


def downgrade() -> None:
    op.drop_column("entity_access_logs", "surface")
