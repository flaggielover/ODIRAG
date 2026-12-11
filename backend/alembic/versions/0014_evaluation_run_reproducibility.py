"""evaluation run protocol, config fingerprint, status and per-question checkpoints

Revision ID: 0014_evaluation_reproducibility
Revises: 0013_query_trace_outcomes
Create Date: 2026-12-11

Additive. Historical runs are backfilled with protocol=legacy_oracle_filters
because every run before this revision injected Gold expected_filters into
retrieval (docs/v2/TECHNICAL_AUDIT.md D-02).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0014_evaluation_reproducibility"
down_revision: str | None = "0013_query_trace_outcomes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _json_type() -> sa.types.TypeEngine[object]:
    return sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    with op.batch_alter_table("evaluation_runs") as batch:
        batch.add_column(
            sa.Column("status", sa.String(length=16), nullable=False, server_default="completed")
        )
        batch.add_column(sa.Column("protocol", sa.String(length=32), nullable=True))
        batch.add_column(
            sa.Column("config_json", _json_type(), nullable=False, server_default=sa.text("'{}'"))
        )
        batch.add_column(sa.Column("config_fingerprint", sa.String(length=64), nullable=True))
        batch.add_column(sa.Column("dataset_version", sa.String(length=64), nullable=True))
        batch.add_column(sa.Column("corpus_version", sa.String(length=96), nullable=True))
        batch.add_column(sa.Column("code_version", sa.String(length=64), nullable=True))
        batch.add_column(
            sa.Column("completed_question_count", sa.Integer(), nullable=False, server_default="0")
        )
        batch.add_column(
            sa.Column("failed_question_count", sa.Integer(), nullable=False, server_default="0")
        )
        batch.add_column(sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("error_summary", sa.String(length=512), nullable=True))
    op.create_index(
        "ix_evaluation_runs_status_created", "evaluation_runs", ["status", "created_at"]
    )
    op.create_index(
        "ix_evaluation_runs_config_fingerprint", "evaluation_runs", ["config_fingerprint"]
    )
    op.execute(
        "UPDATE evaluation_runs SET protocol = 'legacy_oracle_filters' WHERE protocol IS NULL"
    )
    op.execute(
        "UPDATE evaluation_runs SET status = 'interrupted' "
        "WHERE finished_at IS NULL AND started_at IS NOT NULL"
    )
    op.create_table(
        "evaluation_question_results",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "evaluation_run_id",
            sa.Integer(),
            sa.ForeignKey("evaluation_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("question_id", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_type", sa.String(length=128), nullable=True),
        sa.Column("result_json", _json_type(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "attempts >= 0", name="ck_evaluation_question_results_attempts_nonnegative"
        ),
    )
    op.create_index(
        "ix_evaluation_question_results_evaluation_run_id",
        "evaluation_question_results",
        ["evaluation_run_id"],
    )
    op.create_index(
        "uq_evaluation_question_results_run_question",
        "evaluation_question_results",
        ["evaluation_run_id", "question_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index(
        "uq_evaluation_question_results_run_question", table_name="evaluation_question_results"
    )
    op.drop_index(
        "ix_evaluation_question_results_evaluation_run_id",
        table_name="evaluation_question_results",
    )
    op.drop_table("evaluation_question_results")
    op.drop_index("ix_evaluation_runs_config_fingerprint", table_name="evaluation_runs")
    op.drop_index("ix_evaluation_runs_status_created", table_name="evaluation_runs")
    with op.batch_alter_table("evaluation_runs") as batch:
        for column in (
            "error_summary",
            "heartbeat_at",
            "failed_question_count",
            "completed_question_count",
            "code_version",
            "corpus_version",
            "dataset_version",
            "config_fingerprint",
            "config_json",
            "protocol",
            "status",
        ):
            batch.drop_column(column)
