"""Add demo-only HSE permits and provision example checklist templates."""

import sqlalchemy as sa
from alembic import op

from app.database.base import GUID, NAMING_CONVENTION

revision = "hse_phase1_20261215"
down_revision = "asn_attachments_20261215"
branch_labels = None
depends_on = None

# Frozen copy of the tables as first released. Later revisions add columns, so
# this must not follow the live models.
metadata = sa.MetaData(naming_convention=NAMING_CONVENTION)
permit_template = sa.Table(
    "hse_permit_template", metadata,
    sa.Column("code", sa.String(32), primary_key=True),
    sa.Column("name", sa.String(100), nullable=False),
    sa.Column("checks", sa.JSON(), nullable=False),
)
work_permit = sa.Table(
    "hse_work_permit", metadata,
    sa.Column("id", GUID(), primary_key=True),
    sa.Column("number", sa.String(40), nullable=False, unique=True),
    sa.Column("permit_type", sa.String(32),
              sa.ForeignKey("hse_permit_template.code", ondelete="RESTRICT"), nullable=False),
    sa.Column("template_name", sa.String(100), nullable=False),
    sa.Column("checks", sa.JSON(), nullable=False),
    sa.Column("responses", sa.JSON(), nullable=False),
    sa.Column("status", sa.String(24), nullable=False, index=True),
    sa.Column("description", sa.Text(), nullable=False),
    sa.Column("location", sa.String(180), nullable=False),
    sa.Column("responsible_person", sa.String(180), nullable=False),
    sa.Column("worker_count", sa.Integer(), nullable=False),
    sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("remarks", sa.Text(), nullable=False),
    sa.Column("created_by_id", GUID(), nullable=False),
    sa.Column("created_by", sa.String(128), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("approved_by", sa.String(128)),
    sa.Column("decision_note", sa.Text()),
    sa.Column("attachment_name", sa.String(256)),
    sa.Column("attachment", sa.LargeBinary()),
)

COMMON = [
    "Is the demo work scope and location recorded?",
    "Is a responsible person named for the demo work?",
    "Has the demo team recorded its briefing?",
]
EXAMPLES = {
    "COLD_WORK": ("Cold Work Permit", [
        "Is the cold-work scope identified in the demo record?",
        "Is the work area and access review documented?",
        "Are the tools and supporting evidence listed?",
    ]),
    "WORK_AT_HEIGHT": ("Work at Height Permit", [
        "Is the access equipment review reference recorded?",
        "Is the fall protection review evidence identified?",
        "Is the rescue plan review reference recorded?",
    ]),
    "HOT_WORK": ("Hot Work Permit", [
        "Is the hot-work hazard review reference recorded?",
        "Is the designated fire watch identified in the demo?",
        "Is the fire protection review evidence referenced?",
    ]),
    "LIFTING": ("Lifting Work Permit", [
        "Is the lift plan review reference recorded?",
        "Is the lifting equipment evidence identified?",
        "Are the assigned lifting team roles documented?",
    ]),
    "LOTO": ("Energy Isolation / LOTO Permit", [
        "Is the isolation plan review reference recorded?",
        "Are the demo energy sources and isolation references documented?",
        "Is the verification evidence reference recorded?",
    ]),
    "ENERGIZED_ELECTRICAL": ("Energized Electrical Work Permit", [
        "Is the demo justification for energized work recorded?",
        "Is the electrical hazard review reference recorded?",
        "Are the competency and authorization records identified?",
    ]),
}


def upgrade():
    permit_template.create(op.get_bind())
    work_permit.create(op.get_bind())
    op.bulk_insert(permit_template, [
        {"code": code, "name": name, "checks": [
            {"id": str(index), "question": question, "mandatory": index != 7}
            for index, question in enumerate(
                COMMON + checks + ["Are any additional review notes documented?"], start=1,
            )
        ]}
        for code, (name, checks) in EXAMPLES.items()
    ])


def downgrade():
    work_permit.drop(op.get_bind())
    permit_template.drop(op.get_bind())
