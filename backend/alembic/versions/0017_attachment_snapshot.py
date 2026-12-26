"""Leave existing attachment chunks unverified until reindexing."""

import sqlalchemy as sa

from alembic import op

revision = "0017_attachment_snapshot"
down_revision = "0016_evaluation_dispatch"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("chunks", sa.Column("attachment_snapshot", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("chunks", "attachment_snapshot")
