"""Add project ownership and explicit Site Engineer unit assignments."""
from alembic import op
import sqlalchemy as sa

from app.database.base import GUID


revision = "site_hierarchy_20261214"
down_revision = "20261215_set_rack_slots"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "assembly_project",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("project_code", sa.String(32), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("customer_name", sa.String(160), nullable=True),
        sa.Column("start_date", sa.Date(), nullable=True),
        sa.Column("expected_completion_date", sa.Date(), nullable=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("created_by_account_id", GUID(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["created_by_account_id"], ["user_account.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_code", name="uq_assembly_project_code"),
    )
    op.create_index("ix_assembly_project_project_code", "assembly_project", ["project_code"])
    op.create_index("ix_assembly_project_status", "assembly_project", ["status"])
    op.add_column("assembly_unit", sa.Column("project_id", GUID(), nullable=True))
    op.create_index("ix_assembly_unit_project_id", "assembly_unit", ["project_id"])
    op.create_foreign_key(
        "fk_assembly_unit_project_id_assembly_project", "assembly_unit", "assembly_project",
        ["project_id"], ["id"], ondelete="RESTRICT",
    )
    op.create_table(
        "site_engineer_unit_assignment",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("site_engineer_account_id", GUID(), nullable=False),
        sa.Column("assembly_unit_id", GUID(), nullable=False),
        sa.Column("assigned_by_account_id", GUID(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["site_engineer_account_id"], ["user_account.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["assembly_unit_id"], ["assembly_unit.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["assigned_by_account_id"], ["user_account.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("site_engineer_account_id", "assembly_unit_id", name="uq_engineer_unit_assignment"),
    )
    op.create_index("ix_site_engineer_unit_assignment_site_engineer_account_id", "site_engineer_unit_assignment", ["site_engineer_account_id"])
    op.create_index("ix_site_engineer_unit_assignment_assembly_unit_id", "site_engineer_unit_assignment", ["assembly_unit_id"])
    op.create_index("ix_site_engineer_unit_assignment_is_active", "site_engineer_unit_assignment", ["is_active"])
    op.create_index("ix_engineer_assignment_account_active", "site_engineer_unit_assignment", ["site_engineer_account_id", "is_active"])


def downgrade() -> None:
    op.drop_table("site_engineer_unit_assignment")
    op.drop_constraint("fk_assembly_unit_project_id_assembly_project", "assembly_unit", type_="foreignkey")
    op.drop_index("ix_assembly_unit_project_id", table_name="assembly_unit")
    op.drop_column("assembly_unit", "project_id")
    op.drop_table("assembly_project")
