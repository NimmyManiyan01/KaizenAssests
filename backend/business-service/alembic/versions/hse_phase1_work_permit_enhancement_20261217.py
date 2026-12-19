"""Add versioned HSE permit metadata, history, and common form fields.

All additions are nullable or have safe defaults so existing demonstration
permits and unrelated WMS records remain readable during rollout.
"""

import sqlalchemy as sa
from alembic import op

revision = "hse_phase1_work_permit_enhancement_20261217"
down_revision = "hse_phase2_records"
branch_labels = None
depends_on = None

FIELD_SCHEMAS = {
    "COLD_WORK": [{"id": "equipment", "label": "Tools / equipment", "kind": "text"}],
    "WORK_AT_HEIGHT": [{"id": "access_equipment", "label": "Access and fall protection equipment", "kind": "text"}, {"id": "rescue_plan", "label": "Rescue plan reference", "kind": "text"}],
    "HOT_WORK": [{"id": "fire_watch", "label": "Fire watch", "kind": "text"}, {"id": "fire_controls", "label": "Fire controls", "kind": "text"}],
    "LIFTING": [{"id": "lifting_equipment", "label": "Lifting equipment", "kind": "text"}, {"id": "lifting_personnel", "label": "Lifting personnel and roles", "kind": "text"}],
    "LOTO": [{"id": "isolation_references", "label": "Isolation references", "kind": "text"}, {"id": "zero_energy_verification", "label": "Zero-energy verification", "kind": "text"}],
    "ENERGIZED_ELECTRICAL": [{"id": "qualified_personnel", "label": "Qualified personnel", "kind": "text"}, {"id": "circuit_information", "label": "Circuit information", "kind": "text"}],
}


def upgrade():
    bind = op.get_bind()
    for table, columns in {
        "hse_permit_template": [
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("demo_only", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("approved_by", sa.String(128), nullable=True),
            sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("field_schema", sa.JSON(), nullable=False, server_default="{}"),
        ],
        "hse_work_permit": [
            sa.Column("template_version", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("requester_name", sa.String(180), nullable=True),
            sa.Column("requester_designation", sa.String(180), nullable=True),
            sa.Column("contractor_company", sa.String(180), nullable=True),
            sa.Column("supervisor_name", sa.String(180), nullable=True),
            sa.Column("plant", sa.String(120), nullable=True),
            sa.Column("area", sa.String(120), nullable=True),
            sa.Column("zone", sa.String(120), nullable=True),
            sa.Column("work_location", sa.String(180), nullable=True),
            sa.Column("project_reference", sa.String(120), nullable=True),
            sa.Column("risk_assessment_reference", sa.String(180), nullable=True),
            sa.Column("associated_equipment", sa.Text(), nullable=True),
            sa.Column("required_ppe", sa.Text(), nullable=True),
            sa.Column("supporting_files", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("requester_declaration", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("requester_signed_by", sa.String(128), nullable=True),
            sa.Column("requester_signed_at", sa.DateTime(timezone=True), nullable=True),
        ],
    }.items():
        for column in columns:
            op.add_column(table, column)
    op.create_table(
        "hse_work_permit_history",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("permit_id", sa.Uuid(), sa.ForeignKey("hse_work_permit.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("from_status", sa.String(32), nullable=True),
        sa.Column("to_status", sa.String(32), nullable=False),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("actor", sa.String(128), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_hse_work_permit_history_permit_id", "hse_work_permit_history", ["permit_id"])
    for code, fields in FIELD_SCHEMAS.items():
        op.execute(sa.text("UPDATE hse_permit_template SET field_schema = CAST(:schema AS json) WHERE code = :code").bindparams(schema=__import__("json").dumps({"fields": fields}), code=code))


def downgrade():
    op.drop_index("ix_hse_work_permit_history_permit_id", table_name="hse_work_permit_history")
    op.drop_table("hse_work_permit_history")
    for table, names in {
        "hse_work_permit": ["template_version", "requester_name", "requester_designation", "contractor_company", "supervisor_name", "plant", "area", "zone", "work_location", "project_reference", "risk_assessment_reference", "associated_equipment", "required_ppe", "supporting_files", "requester_declaration", "requester_signed_by", "requester_signed_at"],
        "hse_permit_template": ["version", "demo_only", "approved_by", "approved_at", "field_schema"],
    }.items():
        for name in names:
            op.drop_column(table, name)
