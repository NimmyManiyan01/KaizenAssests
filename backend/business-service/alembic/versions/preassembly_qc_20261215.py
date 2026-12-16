"""Persist pre-assembly receipt inspections and private evidence."""
from alembic import op
import sqlalchemy as sa

from app.database.base import GUID

revision = "preassembly_qc_20261215"
down_revision = "site_hierarchy_20261214"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "assembly_receipt_inspection",
        sa.Column("id", GUID(), primary_key=True),
        sa.Column("order_id", GUID(), sa.ForeignKey("assembly_order.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("request_id", GUID(), sa.ForeignKey("material_request.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("issue_id", GUID(), sa.ForeignKey("material_issue.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("inspector_id", GUID(), sa.ForeignKey("user_account.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("inspector", sa.String(128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("project_unit", sa.JSON(), nullable=False),
        sa.Column("results", sa.JSON(), nullable=False),
    )
    op.create_index("ix_assembly_receipt_inspection_order_id", "assembly_receipt_inspection", ["order_id"])


def downgrade():
    op.drop_table("assembly_receipt_inspection")
