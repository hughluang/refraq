"""Record the query shape, planner estimate, and read lane on entity access logs.

Values from the filter are not stored. The column is nullable so older rows stay valid.

Revision ID: 0124_entity_access_log_query_shape
Revises: 0123_channel_sql_table_refs
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0124_entity_access_log_query_shape"
down_revision: Union[str, None] = "0123_channel_sql_table_refs"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "entity_access_logs",
        sa.Column("query_shape", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("entity_access_logs", "query_shape")
