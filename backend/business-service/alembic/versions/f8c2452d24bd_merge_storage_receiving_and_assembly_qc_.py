"""merge storage receiving and assembly QC migration heads

Revision ID: f8c2452d24bd
Revises: 20261115_align_storage_and_receiving_tables, 20261126_assembly_qc_checklist
Create Date: 2026-12-09 15:03:53.011435
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'f8c2452d24bd'
down_revision: Union[str, None] = ('20261115_align_storage_and_receiving_tables', '20261126_assembly_qc_checklist')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
