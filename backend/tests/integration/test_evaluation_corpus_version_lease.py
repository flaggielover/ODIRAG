"""Final stabilization P1-03-R: only the lease owner records a run's corpus version.

Before: a worker that found no completed checkpoint recorded the corpus it
was about to evaluate with a plain ORM write (``UPDATE ... WHERE id``) and
committed it without checking its lease. Worker A could read zero
checkpoints, stall, lose the run to worker B, which completed it on another
corpus and published its report, and then overwrite the corpus version of
B's completed run: the database then named a corpus the published report was
not measured on.

Two real sessions on the test deployment (real ChatService/RetrievalEngine);
only the point at which worker A stalls is injected, and the takeover is a
real second execution. The corpus changes are made the way the API makes
them: the runtime's BM25 index object is replaced.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import inspect

from app.api.routes.evaluations import build_evaluation_service
from app.evaluation.protocol import corpus_version_of
from app.models import EvaluationRun
from app.repositories.evaluation import EvaluationRepository
from app.services.evaluation import EvaluationLeaseLostError

from .test_evaluation_corpus_snapshot import _retitled, _with_added_chunk
from .test_evaluation_execution_lease import _load, _queued_run
from .test_evaluation_reproducibility import _index_documents, _questions
from .test_evaluation_stale_sweep import _set

pytestmark = pytest.mark.skipif(
    not os.environ.get("ODIRAG_TEST_POSTGRES_URL"),
    reason="two concurrent sessions on one run need a real database (PostgreSQL)",
)


def _row(run: EvaluationRun) -> dict[str, Any]:
    return {column.key: getattr(run, column.key) for column in inspect(EvaluationRun).columns}


def _report_metadata(result_path: str) -> dict[str, Any]:
    payload = json.loads(Path(result_path).read_text(encoding="utf-8"))
    metadata = payload["metadata"]
    assert isinstance(metadata, dict)
    return metadata


@pytest.fixture
def restore_index(app: FastAPI) -> Iterator[None]:
    original = app.state.runtime.bm25_index
    yield
    app.state.runtime.bm25_index = original


async def test_worker_that_lost_its_lease_cannot_record_the_corpus_version(
    app: FastAPI,
    client: httpx.AsyncClient,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    restore_index: None,
) -> None:
    questions = _questions(await _index_documents(app, client, auth_headers))
    runtime = app.state.runtime
    created_on = runtime.bm25_index
    run_id = await _queued_run(app, questions, "corpus-version-lease")
    assert (await _load(app, run_id)).corpus_version == corpus_version_of(created_on)[:96]

    # Worker A starts after a reindex: it will evaluate corpus A, so it must
    # record corpus A on the run (nothing measured yet).
    runtime.bm25_index = _retitled(created_on)
    corpus_a = corpus_version_of(runtime.bm25_index)[:96]
    corpus_b_index = _with_added_chunk(created_on)
    corpus_b = corpus_version_of(corpus_b_index)[:96]
    assert len({corpus_version_of(created_on)[:96], corpus_a, corpus_b}) == 3

    factory = app.state.database.session_factory
    original_list = EvaluationRepository.list_question_results
    after_b: dict[str, Any] = {}

    async def stall_after_reading_checkpoints(self, evaluation_run_id):  # type: ignore[no-untyped-def]
        rows = await original_list(self, evaluation_run_id)
        if not after_b:  # worker A only; worker B passes straight through
            after_b["a_read"] = [row.question_id for row in rows if row.status == "completed"]
            # 2. Worker A stalls here. Its lease expires; another reindex lands
            # and worker B takes the run over on corpus B.
            await _set(app, run_id, heartbeat_at=datetime.now(UTC) - timedelta(hours=1))
            runtime.bm25_index = corpus_b_index
            # 3./4. Worker B completes the run on corpus B and publishes it.
            async with factory() as session_b:
                service_b = build_evaluation_service(session_b, app.state.settings, runtime)
                completed = await service_b.resume(run_id)
                assert completed.status == "completed"
            stored = await _load(app, run_id)
            assert stored.corpus_version == corpus_b
            assert stored.result_path
            after_b["row"] = _row(stored)
        return rows

    monkeypatch.setattr(
        EvaluationRepository, "list_question_results", stall_after_reading_checkpoints
    )

    # 1. Worker A claims the run and reads zero completed checkpoints.
    # 5./6. It resumes and tries to record corpus A: the write is rejected.
    async with factory() as session_a:
        service_a = build_evaluation_service(session_a, app.state.settings, runtime)
        with pytest.raises(EvaluationLeaseLostError):
            await service_a.resume(run_id)
    assert after_b["a_read"] == []

    # 7. The corpus version, the status, every other column and the
    # published report are still worker B's.
    stored = await _load(app, run_id)
    assert stored.corpus_version == corpus_b
    assert stored.status == "completed"
    assert _row(stored) == after_b["row"]
    assert _report_metadata(after_b["row"]["result_path"])["corpus_version"] == corpus_b
