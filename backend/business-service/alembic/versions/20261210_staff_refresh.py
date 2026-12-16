"""Persist staff refresh-token hashes and rotation history."""

import sqlalchemy as sa
from alembic import op

from app.database.base import GUID

revision = "20261210_staff_refresh"
down_revision = "f8c2452d24bd"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "staff_refresh_token",
        sa.Column("token_hash", sa.String(64), primary_key=True),
        sa.Column("session_id", GUID(), sa.ForeignKey("user_session.id", ondelete="CASCADE"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_staff_refresh_token_session_id", "staff_refresh_token", ["session_id"])


def downgrade():
    op.drop_table("staff_refresh_token")
