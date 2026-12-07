"""Add dispatched_at and active-admission partial index on jobs.

Revision ID: 0121_jobs_admission_dispatched_at
Revises: 0120_channel_datasets_indexes
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0121_jobs_admission_dispatched_at"
down_revision: Union[str, None] = "0120_channel_datasets_indexes"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "jobs",
        sa.Column("dispatched_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_jobs_active_admission",
        "jobs",
        ["kind", "status", "created_at", "id"],
        unique=False,
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )


def downgrade() -> None:
    op.drop_index("ix_jobs_active_admission", table_name="jobs")
    op.drop_column("jobs", "dispatched_at")
