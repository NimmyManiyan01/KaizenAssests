"""Permit actioner, images, HSE master data, and version 2 checklists.

Columns are nullable or have safe defaults. Version 2 checklists follow common
industry practice and stay DEMO ONLY until an authorised person approves them.
Permits already saved keep the checklist they were created with.
"""

import json

import sqlalchemy as sa
from alembic import op

from app.database.base import GUID
from app.modules.hse.checklists import CHECKLISTS

revision = "hse_permit_board_20261218"
down_revision = "hse_phase1_work_permit_enhancement_20261217"
branch_labels = None
depends_on = None

COLUMNS = [
    sa.Column("demo_only", sa.Boolean(), nullable=False, server_default=sa.true()),
    sa.Column("actioner_id", GUID(), nullable=True),
    sa.Column("actioner_name", sa.String(180), nullable=True),
    sa.Column("high_risk_activity", sa.String(180), nullable=True),
    sa.Column("additional_controls", sa.Text(), nullable=True),
]


def upgrade():
    for column in COLUMNS:
        op.add_column("hse_work_permit", column.copy())
    op.create_index("ix_hse_work_permit_actioner_id", "hse_work_permit", ["actioner_id"])
    op.create_table(
        "hse_permit_image",
        sa.Column("id", GUID(), primary_key=True),
        sa.Column("permit_id", GUID(), sa.ForeignKey("hse_work_permit.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("purpose", sa.String(16), nullable=False),
        sa.Column("name", sa.String(256), nullable=False),
        sa.Column("media_type", sa.String(32), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_hse_permit_image_permit_id", "hse_permit_image", ["permit_id"])
    master = op.create_table(
        "hse_master_data",
        sa.Column("id", GUID(), primary_key=True),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("name_key", sa.String(120), nullable=False),
        sa.Column("parent", sa.String(120), nullable=False, server_default=""),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_by", sa.String(128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("kind", "parent", "name_key", name="uq_hse_master_data_entry"),
    )
    op.create_index("ix_hse_master_data_kind", "hse_master_data", ["kind"])

    # Contractors, zones and areas are plant facts, so they are entered by the HSE team.
    from datetime import datetime, timezone
    from uuid import uuid4

    activities = ["None", "Work at height", "Confined space entry", "Hot work", "Excavation", "Lifting operations",
                  "Electrical work", "Energy isolation", "Hazardous substances", "Demolition"]
    op.bulk_insert(master, [
        dict(id=uuid4(), kind=kind, name=name, name_key=name.casefold(), parent="", active=True,
             created_by="migration", created_at=datetime.now(timezone.utc))
        for kind, name in [("site", "Chakan Plant"), *(("high_risk_activity", item) for item in activities)]
    ])
    # An approved template is never overwritten by these provisional checklists.
    update = sa.text("UPDATE hse_permit_template SET version = 2, checks = CAST(:checks AS json), "
                     "field_schema = CAST(:fields AS json) WHERE code = :code AND version = 1 AND demo_only")
    if op.get_bind().dialect.name == "sqlite":
        update = sa.text("UPDATE hse_permit_template SET version = 2, checks = :checks, field_schema = :fields "
                         "WHERE code = :code AND version = 1 AND demo_only")
    for code, template in CHECKLISTS.items():
        op.execute(update.bindparams(code=code, checks=json.dumps(template["checks"]),
                                     fields=json.dumps(template["field_schema"])))


def downgrade():
    raise RuntimeError("Restore the pre-upgrade backup. A downgrade would delete permit signatures and photographs.")
