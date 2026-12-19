"""Record privileged account creation, recovery ownership and audit details."""

from alembic import op
import sqlalchemy as sa

from app.database.base import GUID

revision = "20261211_system_admin_scope"
down_revision = "20261210_staff_refresh"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("user_account", sa.Column("created_by_account_id", GUID(), nullable=True))
    op.add_column("user_account", sa.Column("system_admin_recovery_id", GUID(), nullable=True))
    op.create_foreign_key(
        "fk_user_account_creator", "user_account", "user_account", ["created_by_account_id"], ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_user_account_sys_recovery", "user_account", "user_account", ["system_admin_recovery_id"], ["id"],
        ondelete="RESTRICT",
    )
    op.add_column("system_audit_log", sa.Column("details", sa.JSON(), nullable=True))


def downgrade():
    bind = op.get_bind()
    if bind.scalar(sa.text("""
        SELECT EXISTS (SELECT 1 FROM user_account
        WHERE created_by_account_id IS NOT NULL OR system_admin_recovery_id IS NOT NULL)
        OR EXISTS (SELECT 1 FROM system_audit_log WHERE details IS NOT NULL)
    """)):
        raise RuntimeError("Retain system administrator account and audit metadata during rollback")
    op.drop_column("system_audit_log", "details")
    op.drop_constraint("fk_user_account_sys_recovery", "user_account", type_="foreignkey")
    op.drop_constraint("fk_user_account_creator", "user_account", type_="foreignkey")
    op.drop_column("user_account", "system_admin_recovery_id")
    op.drop_column("user_account", "created_by_account_id")
