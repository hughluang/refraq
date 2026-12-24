"""Track coalesced requests for Profile View regeneration."""

import sqlalchemy as sa
from alembic import op

revision = "0140_view_generations"
down_revision = "0139_user_roles"
branch_labels = None
depends_on = None

_TABLE = "entity_access_revisions"


def upgrade() -> None:
    # Zero is the baseline. Startup verifies the actual shapes of existing bindings.
    for column in ("requested_generation", "applied_generation"):
        op.add_column(
            _TABLE,
            sa.Column(column, sa.BigInteger(), nullable=False, server_default="0"),
        )
    op.create_check_constraint(
        "ck_entity_access_generations",
        _TABLE,
        "requested_generation >= applied_generation AND applied_generation >= 0",
    )


def downgrade() -> None:
    op.drop_constraint("ck_entity_access_generations", _TABLE, type_="check")
    op.drop_column(_TABLE, "applied_generation")
    op.drop_column(_TABLE, "requested_generation")
