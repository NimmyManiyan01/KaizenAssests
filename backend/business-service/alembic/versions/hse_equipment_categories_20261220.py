"""Managed equipment categories with the short code used in tracking IDs.

Free-text categories already saved are mapped to this list. Their original text
is kept in the record, and issued tracking IDs do not change.
"""

from datetime import datetime, timezone
from uuid import uuid4

import sqlalchemy as sa
from alembic import op

from app.database.base import GUID

revision = "hse_equipment_categories_20261220"
down_revision = "hse_equipment_tracking_20261219"
branch_labels = None
depends_on = None

CATEGORIES = {
    "LFT": "Lifting Equipment", "PRV": "Pressure Vessels", "ELE": "Electrical Equipment", "FFE": "Fire Fighting Equipment",
    "MHE": "Material Handling", "MCH": "Machinery", "PTL": "Power Tools", "ACC": "Access Equipment", "OTH": "Other",
}
# The first match wins, so "forklift" is material handling and "electric drill" is a power tool.
KEYWORDS = (
    ("FFE", ("fire", "extinguisher", "hydrant")),
    ("MHE", ("material handling", "forklift", "fork lift", "pallet", "stacker", "trolley", "conveyor", "vehicle")),
    ("ACC", ("access", "ladder", "scaffold")),
    ("LFT", ("lift", "crane", "hoist", "sling", "shackle", "chain block")),
    ("PRV", ("pressure", "boiler", "compressor", "air receiver", "autoclave")),
    ("PTL", ("power tool", "drill", "grinder")),
    ("ELE", ("electric", "transformer", "switchgear", "generator")),
    ("MCH", ("machin", "lathe", "cnc", "press")),
)


def managed_category(text):
    value = " ".join(str(text or "").casefold().split())
    for code, name in CATEGORIES.items():
        if value in (code.casefold(), name.casefold()):
            return name
    return CATEGORIES[next((code for code, words in KEYWORDS if any(word in value for word in words)), "OTH")]


def upgrade():
    table = op.create_table(
        "hse_equipment_category",
        sa.Column("id", GUID(), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("name_key", sa.String(120), nullable=False),
        sa.Column("code", sa.String(6), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_by", sa.String(128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("name_key", name="uq_hse_equipment_category_name"),
        sa.UniqueConstraint("code", name="uq_hse_equipment_category_code"),
    )
    now = datetime.now(timezone.utc)
    op.bulk_insert(table, [dict(id=uuid4(), name=name, name_key=name.casefold(), code=code, active=True,
                                created_by="system", created_at=now) for code, name in CATEGORIES.items()])

    records = sa.table("hse_record", sa.column("id", GUID()), sa.column("module", sa.String()), sa.column("data", sa.JSON()))
    connection = op.get_bind()
    for row in connection.execute(sa.select(records.c.id, records.c.data).where(records.c.module == "equipment")).all():
        original = row.data.get("category")
        name = managed_category(original)
        if name != original:
            connection.execute(records.update().where(records.c.id == row.id).values(
                data={**row.data, "category": name, "_original_category": original}))


def downgrade():
    # Dropping the codes would break the link between categories and issued tracking IDs.
    raise RuntimeError("Equipment categories cannot be downgraded without losing issued category codes")
