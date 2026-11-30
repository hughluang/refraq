"""Add title_attribute column to business_entities.

Revision ID: 0110_entity_title_attribute
Revises: 0109_domains_and_channel_projections
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0110_entity_title_attribute"
down_revision: Union[str, None] = "0109_domains_and_channel_projections"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "business_entities",
        sa.Column("title_attribute", sa.String(length=63), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("business_entities", "title_attribute")
