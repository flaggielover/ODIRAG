#!/usr/bin/env bash
# Run with a Python 3.12 environment from requirements-dev.lock (or its CI
# 2.1.10 overlay). Failures against the original code are expected.
set -euo pipefail
cd "$(dirname "$0")/../.."
base=f39409401e7d3812a6f7bac15172a961577446d3
mkdir -p backend/.test-data
probe=$(mktemp -d "$PWD/backend/.test-data/wp-eng-before.XXXXXXXX")
git archive "$base" backend/app backend/tests backend/pyproject.toml config | tar -x -C "$probe"
cp backend/tests/integration/{test_wp_eng,test_embedding_cache_faults}.py "$probe/backend/tests/integration/"
cd "$probe/backend"
unset ODIRAG_TEST_POSTGRES_URL ODIRAG_TEST_REDIS_URL
echo "base=$base  probe=$probe"
python -c 'import sqlite3, sqlalchemy; print(sqlite3.sqlite_version, sqlalchemy.__version__)'
cat > observe_wp.py <<'PY'
from sqlalchemy import Engine, event

@event.listens_for(Engine, "handle_error")
def error(ctx):
    print("DB ERROR", type(ctx.original_exception).__name__, str(ctx.original_exception)[:100])

@event.listens_for(Engine, "before_cursor_execute")
def trace(conn, cursor, statement, parameters, context, executemany):
    if statement.startswith(("INSERT INTO query_traces", "UPDATE evaluation_runs")):
        print("SQL", id(conn.connection.driver_connection), statement[:85])
PY
cat > tests/integration/test_broker_gap.py <<'PY'
import pytest
from sqlalchemy import select
from app.models import EvaluationRun
from app.tasks.celery_app import celery_app

async def test_broker_gap(app, client, auth_headers, monkeypatch):
    def down(*args, **kwargs):
        raise ConnectionRefusedError("broker unavailable")

    monkeypatch.setattr(celery_app, "send_task", down)
    payload = dict(run_name="gap", questions=[dict(question_id="a",question="test",query_type="rag")])
    with pytest.raises(ConnectionRefusedError):
        await client.post("/api/evaluations/jobs", headers=auth_headers, json=payload)
    async with app.state.database.session_factory() as session:
        run = (await session.scalars(select(EvaluationRun))).one()
        print("after publish failure:",run.id,run.status,run.heartbeat_at)
        assert run.status == "queued" and run.heartbeat_at is None
PY
python -m pytest -p observe_wp -s -v --tb=short \
    tests/integration/test_broker_gap.py \
    tests/integration/test_evaluation_reproducibility.py::test_concurrent_execution_uses_one_session_per_case \
    tests/integration/test_wp_eng.py::test_independent_sessions_cannot_commit_each_others_work \
    tests/integration/test_wp_eng.py::test_metrics_probe_timeout_preserves_admin_transaction \
    tests/integration/test_wp_eng.py::test_long_case_renews_while_blocked \
    tests/integration/test_embedding_cache_faults.py::test_silent_cache_has_a_deadline
