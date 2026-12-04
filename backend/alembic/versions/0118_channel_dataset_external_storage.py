"""External Parquet/Arrow IPC storage metadata for channel_datasets.

Revision ID: 0118_channel_dataset_external_storage
Revises: 0117_channel_run_stats_shape
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0118_channel_dataset_external_storage"
down_revision: Union[str, None] = "0117_channel_run_stats_shape"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "channel_datasets",
        sa.Column(
            "storage_kind",
            sa.String(length=32),
            nullable=False,
            server_default="pg_unlogged",
        ),
    )
    op.add_column(
        "channel_datasets",
        sa.Column("storage_uri", sa.Text(), nullable=True),
    )
    op.alter_column(
        "channel_datasets",
        "relation",
        existing_type=sa.Text(),
        nullable=True,
    )
    op.create_check_constraint(
        "ck_channel_datasets_storage_kind",
        "channel_datasets",
        "storage_kind IN ('pg_unlogged', 'parquet', 'arrow_ipc')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_channel_datasets_storage_kind",
        "channel_datasets",
        type_="check",
    )
    op.alter_column(
        "channel_datasets",
        "relation",
        existing_type=sa.Text(),
        nullable=False,
    )
    op.drop_column("channel_datasets", "storage_uri")
    op.drop_column("channel_datasets", "storage_kind")
