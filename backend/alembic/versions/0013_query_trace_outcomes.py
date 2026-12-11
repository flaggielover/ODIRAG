"""persist request outcome, failure classification and stage status on traces

Revision ID: 0013_query_trace_outcomes
Revises: 0012_attachment_processing_audit
Create Date: 2026-12-11

Additive only: every new column is nullable or has a server default, so the
previous application release can still write traces against this schema.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0013_query_trace_outcomes"
down_revision: str | None = "0012_attachment_processing_audit"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _json_type() -> sa.types.TypeEngine[object]:
    return sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.add_column("query_traces", sa.Column("outcome", sa.String(length=16), nullable=True))
    op.add_column("query_traces", sa.Column("failure_stage", sa.String(length=64), nullable=True))
    op.add_column(
        "query_traces", sa.Column("failure_category", sa.String(length=64), nullable=True)
    )
    op.add_column("query_traces", sa.Column("failure_reason", sa.String(length=128), nullable=True))
    op.add_column("query_traces", sa.Column("request_id", sa.String(length=64), nullable=True))
    op.add_column(
        "query_traces",
        sa.Column(
            "stage_status_json",
            _json_type(),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
    )
    op.create_index("ix_query_traces_outcome_created", "query_traces", ["outcome", "created_at"])
    op.create_index(
        "ix_query_traces_failure_category_created",
        "query_traces",
        ["failure_category", "created_at"],
    )
    op.create_index("ix_query_traces_request_id", "query_traces", ["request_id"])
    # Historical traces were only written for completed requests, so their
    # outcome is fully determined by the refusal flag. Failure stage/category
    # stay NULL because they were never recorded.
    op.execute(
        "UPDATE query_traces SET outcome = CASE WHEN refusal THEN 'refused' ELSE 'answered' END "
        "WHERE outcome IS NULL"
    )


def downgrade() -> None:
    op.drop_index("ix_query_traces_request_id", table_name="query_traces")
    op.drop_index("ix_query_traces_failure_category_created", table_name="query_traces")
    op.drop_index("ix_query_traces_outcome_created", table_name="query_traces")
    op.drop_column("query_traces", "stage_status_json")
    op.drop_column("query_traces", "request_id")
    op.drop_column("query_traces", "failure_reason")
    op.drop_column("query_traces", "failure_category")
    op.drop_column("query_traces", "failure_stage")
    op.drop_column("query_traces", "outcome")
