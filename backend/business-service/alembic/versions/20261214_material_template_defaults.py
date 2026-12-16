"""Add provisional, template-owned defaults for standard material components.

These local testing values are not client-confirmed BOM specifications.
Existing non-null component configuration and all registered packages stay intact.
"""
from alembic import op
import sqlalchemy as sa


revision = "20261214_material_template_defaults"
down_revision = "20261214_single_material_qr"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    incomplete = connection.execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM material_package_bom "
        "WHERE quantity IS NULL OR uom IS NULL OR tracking IS NULL)"
    )).scalar()
    if incomplete:
        connection.execute(sa.text(
            "UPDATE material_package_bom SET quantity = COALESCE(quantity, 1), "
            "uom = COALESCE(uom, 'PCS'), tracking = COALESCE(tracking, 'INDIVIDUAL') "
            "WHERE quantity IS NULL OR uom IS NULL OR tracking IS NULL"
        ))
        connection.execute(sa.text(
            "UPDATE material_package_template SET provisional = true "
            "WHERE code IN (SELECT DISTINCT template_code FROM material_package_bom)"
        ))


def downgrade():
    # Do not erase template configuration that may have been reviewed or used
    # to register packages after this migration.
    pass
