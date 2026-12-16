"""Register physical DG and AE packages and their permanent QR identities."""
import sqlalchemy as sa
from alembic import op

revision = "20261214_material_packages"
down_revision = "20261213_supplier_delegation"
branch_labels = None
depends_on = None

COMPONENTS = (
    "Radiator",
    "AVM Pads with Base frame",
    "MV/LV Panels",
    "GCP Panel",
    "Fuel Tanks, Fuel Pipelines, Valves, Instruments & Accessories.",
    "Exhaust Silencer, Exhaust Pipes & Bellows.",
    "Fuel Coolers with Flexible Hoses",
    "Busducts with end flange & Flexibles",
    "Cable trays",
    "Power Cables with Adaptor box",
    "Cold shrink termination kits for HT Cables",
    "Control Cables with End termination",
)


def upgrade():
    op.create_table(
        "material_package_template",
        sa.Column("code", sa.String(2), primary_key=True),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("planned", sa.Integer, nullable=False),
        sa.Column("next_number", sa.Integer, nullable=False, server_default="1"),
        sa.Column("provisional", sa.Boolean, nullable=False),
        sa.CheckConstraint("planned >= 0 AND next_number > 0", name="material_package_template_counts"),
    )
    op.create_table(
        "material_component_catalogue",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=False),
        sa.Column("name", sa.String(256), unique=True, nullable=False),
    )
    op.create_table(
        "material_package_bom",
        sa.Column("template_code", sa.String(2), sa.ForeignKey("material_package_template.code", ondelete="RESTRICT"), primary_key=True),
        sa.Column("component_id", sa.Integer, sa.ForeignKey("material_component_catalogue.id", ondelete="RESTRICT"), primary_key=True),
        sa.Column("quantity", sa.Numeric(14, 4)),
        sa.Column("uom", sa.String(16)),
        sa.Column("tracking", sa.String(12)),
    )
    op.create_table(
        "material_package",
        sa.Column("material_id", sa.Uuid, primary_key=True),
        sa.Column("supplier_id", sa.Uuid, nullable=False),
        sa.Column("template_code", sa.String(2), sa.ForeignKey("material_package_template.code", ondelete="RESTRICT"), nullable=False),
        sa.Column("original_image", sa.LargeBinary, nullable=False),
        sa.Column("image_type", sa.String(16), nullable=False),
        sa.ForeignKeyConstraint(["supplier_id", "material_id"],
                                ["supplier_material_link.supplier_id", "supplier_material_link.material_id"],
                                ondelete="RESTRICT"),
    )
    op.create_index("ix_material_package_supplier_id", "material_package", ["supplier_id"])
    op.create_index("ix_material_package_template_code", "material_package", ["template_code"])
    op.create_table(
        "material_package_qr",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("material_id", sa.Uuid, sa.ForeignKey("material_package.material_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("payload", sa.Text, nullable=False),
        sa.Column("payload_hash", sa.String(64), unique=True, nullable=False),
        sa.Column("kind", sa.String(6), nullable=False),
        sa.Column("component_id", sa.Integer, sa.ForeignKey("material_component_catalogue.id", ondelete="RESTRICT")),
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
    op.create_index("ix_material_package_qr_material_id", "material_package_qr", ["material_id"])
    bind = op.get_bind()
    bind.execute(sa.text("INSERT INTO material_package_template (code, name, planned, provisional) "
                         "VALUES ('DG', 'DG Set', 138, true), ('AE', 'Acoustic Enclosure', 138, true)"))
    bind.execute(sa.text("INSERT INTO material_component_catalogue (id, name) VALUES (:id, :name)"),
                 [{"id": index, "name": name} for index, name in enumerate(COMPONENTS, 1)])
    bind.execute(sa.text("INSERT INTO material_package_bom (template_code, component_id) "
                         "SELECT code, id FROM material_package_template CROSS JOIN material_component_catalogue"))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM material_package)")):
        raise RuntimeError("Retain registered material packages before downgrading")
    for table in ("material_package_qr", "material_package", "material_package_bom",
                  "material_component_catalogue", "material_package_template"):
        op.drop_table(table)
