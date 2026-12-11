"""A failing case in a sequential run must be recorded, not abort the run.

Sequential evaluation shares one session between the run bookkeeping and
ChatService. When a case raises, ChatService._persist_failure rolls that
session back (DECISION_LOG DL-04), which expires every loaded object -
including the EvaluationRun. The checkpoint and the lease renewal then read
run.id; on an expired instance that is implicit IO (MissingGreenlet).
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.routes.evaluations import build_evaluation_service
from app.retrieval import RetrievalEngine
from app.schemas.evaluation import EvaluationRunRequest

from .test_evaluation_reproducibility import _index_documents, _questions


async def test_sequential_run_records_a_failing_case_after_the_session_rollback(
    app: FastAPI,
    client: httpx.AsyncClient,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    questions = _questions(await _index_documents(app, client, auth_headers))
    failing = next(q for q in questions if not q.get("should_refuse"))
    original = RetrievalEngine.search

    async def search(self: RetrievalEngine, query: str, **kwargs: Any) -> Any:
        if query == failing["question"]:
            raise RuntimeError("retrieval backend failed")
        return await original(self, query, **kwargs)

    monkeypatch.setattr(RetrievalEngine, "search", search)
    async with app.state.database.session_factory() as session:
        service = build_evaluation_service(session, app.state.settings, app.state.runtime)
        run = await service.run(
            EvaluationRunRequest.model_validate({"run_name": "rollback", "questions": questions})
        )
        report = await service.report(run)

    assert run.status == "completed"
    assert run.question_count == len(questions)
    assert run.failed_question_count == 1
    assert run.completed_question_count == len(questions) - 1
    failed = [q for q in report["questions"] if q.get("error")]
    assert [q["question_id"] for q in failed] == [failing["question_id"]]
