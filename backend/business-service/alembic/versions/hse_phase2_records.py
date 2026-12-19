"""Add independent HSE registers and protected evidence."""

from alembic import op

from app.modules.hse.models import HseAttachment, HseRecord

revision = "hse_phase2_records"
down_revision = "component_consumption_20261215"
branch_labels = None
depends_on = None


def upgrade():
    for model in (HseRecord, HseAttachment):
        model.__table__.create(op.get_bind())


def downgrade():
    raise RuntimeError("Restore the pre-Phase-2 backup to roll back without silently dropping HSE records.")
