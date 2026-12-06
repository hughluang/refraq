"""Partial indexes for active and dropped channel dataset rows.

Revision ID: 0120_channel_datasets_indexes
Revises: 0119_entity_access_log_surface

The predicate text matches ``CHANNEL_DATASET_ACTIVE_PREDICATE_SQL`` and
``CHANNEL_DATASET_DROPPED_PREDICATE_SQL`` in ``backend.channel.models``.
A migration stays a snapshot and does not import the model.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0120_channel_datasets_indexes"
down_revision: Union[str, None] = "0119_entity_access_log_surface"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

def upgrade() -> None:
    active = sa.text("status IN ('loading', 'ready')")
    op.create_index(
        "ix_channel_datasets_active_size",
        "channel_datasets",
        [
            sa.text("size_bytes DESC"),
            sa.text("created_at DESC"),
            sa.text("id DESC"),
        ],
        unique=False,
        postgresql_where=active,
    )
    op.create_index(
        "ix_channel_datasets_active_expires_at",
        "channel_datasets",
        ["expires_at"],
        unique=False,
        postgresql_where=sa.text("status IN ('loading', 'ready')"),
    )
    op.create_index(
        "ix_channel_datasets_dropped_created_at",
        "channel_datasets",
        ["created_at"],
        unique=False,
        postgresql_where=sa.text("status = 'dropped'"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_channel_datasets_dropped_created_at", table_name="channel_datasets"
    )
    op.drop_index(
        "ix_channel_datasets_active_expires_at", table_name="channel_datasets"
    )
    op.drop_index("ix_channel_datasets_active_size", table_name="channel_datasets")
