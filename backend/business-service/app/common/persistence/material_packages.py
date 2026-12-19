"""Physical package extensions to the existing material master."""
import sqlalchemy as sa

from app.common.persistence.models import supplier_material_link
from app.database.base import GUID

metadata = supplier_material_link.metadata
templates = sa.Table(
    "material_package_template", metadata,
    sa.Column("code", sa.String(2), primary_key=True),
    sa.Column("name", sa.String(64), nullable=False),
    sa.Column("planned", sa.Integer, nullable=False),
    sa.Column("next_number", sa.Integer, nullable=False, server_default="1"),
    sa.Column("provisional", sa.Boolean, nullable=False),
    sa.CheckConstraint("planned >= 0 AND next_number > 0", name="material_package_template_counts"),
)
catalogue = sa.Table(
    "material_component_catalogue", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=False),
    sa.Column("name", sa.String(256), unique=True, nullable=False),
)
bom = sa.Table(
    "material_package_bom", metadata,
    sa.Column("template_code", sa.ForeignKey(templates.c.code, ondelete="RESTRICT"), primary_key=True),
    sa.Column("component_id", sa.ForeignKey(catalogue.c.id, ondelete="RESTRICT"), primary_key=True),
    sa.Column("quantity", sa.Numeric(14, 4)),
    sa.Column("uom", sa.String(16)),
    sa.Column("tracking", sa.String(12)),
)
packages = sa.Table(
    "material_package", metadata,
    sa.Column("material_id", GUID, primary_key=True),
    sa.Column("supplier_id", GUID, nullable=False, index=True),
    sa.Column("template_code", sa.ForeignKey(templates.c.code, ondelete="RESTRICT"), nullable=False, index=True),
    sa.Column("original_image", sa.LargeBinary, nullable=False),
    sa.Column("image_type", sa.String(16), nullable=False),
    sa.ForeignKeyConstraint(["supplier_id", "material_id"],
                            ["supplier_material_link.supplier_id", "supplier_material_link.material_id"],
                            ondelete="RESTRICT"),
)
identities = sa.Table(
    "material_package_qr", metadata,
    sa.Column("id", GUID, primary_key=True),
    sa.Column("material_id", sa.ForeignKey(packages.c.material_id, ondelete="RESTRICT"), nullable=False, index=True),
    sa.Column("payload", sa.Text, nullable=False),
    sa.Column("payload_hash", sa.String(64), unique=True, nullable=False),
    sa.Column("kind", sa.String(6), nullable=False),
    sa.Column("component_id", sa.ForeignKey(catalogue.c.id, ondelete="RESTRICT")),
    sa.Column("name", sa.String(256)),
    sa.Column("quantity", sa.Numeric(14, 4)),
    sa.Column("uom", sa.String(16)),
    sa.Column("tracking", sa.String(12)),
    sa.Column("position", sa.Integer, nullable=False),
    sa.UniqueConstraint("material_id", "position"),
    sa.CheckConstraint(
        "(kind = 'PARENT' AND position = 0 AND name IS NULL AND quantity IS NULL AND uom IS NULL "
        "AND tracking IS NULL AND component_id IS NULL) OR "
        "(kind = 'CHILD' AND position > 0 AND name IS NOT NULL AND quantity IS NOT NULL AND quantity > 0 "
        "AND uom IS NOT NULL AND tracking IS NOT NULL AND tracking IN ('INDIVIDUAL', 'BATCH') "
        "AND (tracking <> 'INDIVIDUAL' OR quantity = 1))",
        name="material_package_qr_shape",
    ),
)
