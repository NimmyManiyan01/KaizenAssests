"""Ensure system admin user_account row has role = 'SYSTEM_ADMIN' at current migration head.

Revision ID: 20261231_system_admin_role_fix
Revises: hse_equipment_categories_20261220
"""

from alembic import op
import sqlalchemy as sa


revision = "20261231_system_admin_role_fix"
down_revision = "hse_equipment_categories_20261220"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("user_account"):
        return

    op.execute(
        sa.text(
            """
            UPDATE user_account
               SET role = 'SYSTEM_ADMIN'
             WHERE upper(role) IN ('ADMIN', 'SUPER_ADMIN')
               AND (employee_id = 'EMP-ADMIN-001' OR lower(username) = 'admin' OR lower(username) = 'system administrator')
            """
        )
    )


def downgrade() -> None:
    pass
