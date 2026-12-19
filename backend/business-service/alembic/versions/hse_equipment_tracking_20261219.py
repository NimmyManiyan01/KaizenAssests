"""Running numbers for HSE equipment tracking IDs.

Equipment already registered keeps the tracking ID it was given.
"""

import sqlalchemy as sa
from alembic import op

revision = "hse_equipment_tracking_20261219"
down_revision = "hse_permit_board_20261218"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "hse_equipment_counter",
        sa.Column("category", sa.String(12), primary_key=True),
        sa.Column("last_number", sa.Integer(), nullable=False),
    )


def downgrade():
    # Dropping the counters would let issued tracking IDs be used again.
    raise RuntimeError("Equipment tracking numbers cannot be downgraded without reusing issued IDs")
