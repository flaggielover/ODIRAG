"""Durable dispatch for newly submitted evaluations.

Legacy rows have no persisted options. Do not silently schedule those runs.
"""

import sqlalchemy as sa

from alembic import op

revision = "0016_evaluation_dispatch"
down_revision = "0015_evaluation_execution_lease"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("evaluation_runs", sa.Column("dispatch_after", sa.DateTime(timezone=True)))
    op.add_column(
        "evaluation_runs",
        sa.Column("dispatch_generation", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_index("ix_evaluation_runs_dispatch", "evaluation_runs", ["dispatch_after"])


def downgrade() -> None:
    op.drop_index("ix_evaluation_runs_dispatch", table_name="evaluation_runs")
    with op.batch_alter_table("evaluation_runs") as batch:
        batch.drop_column("dispatch_generation")
        batch.drop_column("dispatch_after")
