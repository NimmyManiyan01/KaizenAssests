"""Bind managed supplier accounts to organizations and enforce primary seats."""

import sqlalchemy as sa
from alembic import op

revision = "20261213_supplier_delegation"
down_revision = "20261211_system_admin_scope"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("user_account", sa.Column("supplier_organization_id", sa.Uuid(), nullable=True))
    op.create_foreign_key("fk_user_account_supplier_org", "user_account", "supplier",
                          ["supplier_organization_id"], ["id"], ondelete="RESTRICT")
    op.create_check_constraint(
        "managed_supplier_binding", "user_account",
        "(role IN ('SUPPLIER_ADMIN', 'SUPPLIER_USER')) = (supplier_organization_id IS NOT NULL)",
    )
    op.create_index("ix_user_account_supplier_organization_id", "user_account", ["supplier_organization_id"])
    op.create_index("uq_user_account_primary_supplier_admin", "user_account", ["supplier_organization_id"],
                    unique=True, postgresql_where=sa.text("role = 'SUPPLIER_ADMIN'"))
    op.create_index("uq_user_account_primary_site_manager", "user_account", ["role"],
                    unique=True, postgresql_where=sa.text("role = 'SITE_MANAGER'"))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM user_account WHERE supplier_organization_id IS NOT NULL OR role = 'SITE_MANAGER')")):
        raise RuntimeError("Retain delegated accounts before downgrading")
    op.drop_index("uq_user_account_primary_site_manager", table_name="user_account")
    op.drop_index("uq_user_account_primary_supplier_admin", table_name="user_account")
    op.drop_index("ix_user_account_supplier_organization_id", table_name="user_account")
    op.drop_constraint("managed_supplier_binding", "user_account", type_="check")
    op.drop_constraint("fk_user_account_supplier_org", "user_account", type_="foreignkey")
    op.drop_column("user_account", "supplier_organization_id")
