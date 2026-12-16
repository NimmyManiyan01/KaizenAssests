"""Bind a physical package to its receipt and retain exact putaway scan identity."""
import sqlalchemy as sa
from alembic import op

revision = "20261214_single_material_qr"
down_revision = "20261214_material_packages"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("grn_line", sa.Column("material_package_id", sa.Uuid(), nullable=True))
    op.create_foreign_key("fk_grn_line_material_package", "grn_line", "material_package",
                          ["material_package_id"], ["material_id"], ondelete="RESTRICT")
    op.create_unique_constraint("uq_grn_line_material_package", "grn_line", ["material_package_id"])
    op.add_column("putaway_movement", sa.Column("material_package_qr_id", sa.Uuid(), nullable=True))
    op.create_foreign_key("fk_putaway_movement_material_package_qr", "putaway_movement", "material_package_qr",
                          ["material_package_qr_id"], ["id"], ondelete="RESTRICT")
    op.create_index("ix_putaway_movement_material_package_qr_id", "putaway_movement", ["material_package_qr_id"])


def downgrade():
    bind = op.get_bind()
    if bind.scalar(sa.text("SELECT EXISTS (SELECT 1 FROM grn_line WHERE material_package_id IS NOT NULL) "
                           "OR EXISTS (SELECT 1 FROM putaway_movement WHERE material_package_qr_id IS NOT NULL)")):
        raise RuntimeError("Preserve package receipts and putaway scan references before downgrading")
    op.drop_index("ix_putaway_movement_material_package_qr_id", table_name="putaway_movement")
    op.drop_constraint("fk_putaway_movement_material_package_qr", "putaway_movement", type_="foreignkey")
    op.drop_column("putaway_movement", "material_package_qr_id")
    op.drop_constraint("uq_grn_line_material_package", "grn_line", type_="unique")
    op.drop_constraint("fk_grn_line_material_package", "grn_line", type_="foreignkey")
    op.drop_column("grn_line", "material_package_id")
