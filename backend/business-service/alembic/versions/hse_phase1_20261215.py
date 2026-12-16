"""Add demo-only HSE permits and provision example checklist templates."""

from alembic import op

from app.modules.hse.models import PermitTemplate, WorkPermit

revision = "hse_phase1_20261215"
down_revision = "asn_attachments_20261215"
branch_labels = None
depends_on = None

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
    PermitTemplate.__table__.create(op.get_bind())
    WorkPermit.__table__.create(op.get_bind())
    op.bulk_insert(PermitTemplate.__table__, [
        {"code": code, "name": name, "checks": [
            {"id": str(index), "question": question, "mandatory": index != 7}
            for index, question in enumerate(
                COMMON + checks + ["Are any additional review notes documented?"], start=1,
            )
        ]}
        for code, (name, checks) in EXAMPLES.items()
    ])


def downgrade():
    WorkPermit.__table__.drop(op.get_bind())
    PermitTemplate.__table__.drop(op.get_bind())
