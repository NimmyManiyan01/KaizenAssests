"""Store private supplier attachments with their ASN."""

from alembic import op
import sqlalchemy as sa

revision = "asn_attachments_20261215"
down_revision = "preassembly_qc_20261215"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("asn_document", sa.Column("content", sa.LargeBinary(), nullable=True))


def downgrade():
    op.drop_column("asn_document", "content")
