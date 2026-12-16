"""Allow whole SET quantities to consume PCS rack slots.

Rack capacity is a physical unit count. A complete SET package occupies one
piece slot, while fractional SET quantities remain disallowed.
"""
from alembic import op

from app.modules.storage.application.rack_capacity import install_rack_capacity


revision = "20261215_set_rack_slots"
down_revision = "20261214_material_template_defaults"
branch_labels = None
depends_on = None


def upgrade() -> None:
    install_rack_capacity(op.get_bind())


def downgrade() -> None:
    # The existing rack triggers are shared with other capacity protections;
    # keep them installed when reverting this compatibility revision.
    pass
