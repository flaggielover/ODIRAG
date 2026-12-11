"""evaluation run execution lease

Revision ID: 0015_evaluation_execution_lease
Revises: 0014_evaluation_reproducibility
Create Date: 2026-12-11

Additive and nullable. ``execution_token`` identifies the worker that owns a
running evaluation: a run is claimed with a compare-and-set update, and every
checkpoint and the final write are conditional on the token, so a redelivered
Celery message or a second resume cannot execute the same run twice.

Code that predates this revision ignores the column. Downgrade drops it;
runs that were running at that moment lose only their owner marker.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0015_evaluation_execution_lease"
down_revision: str | None = "0014_evaluation_reproducibility"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("evaluation_runs") as batch:
        batch.add_column(sa.Column("execution_token", sa.String(length=64), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("evaluation_runs") as batch:
        batch.drop_column("execution_token")
