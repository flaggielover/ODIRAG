"""Final stabilization P1-03: one evaluation run measures one corpus.

Before: the run compared corpus versions taken from its own ChatService, but
with concurrency > 1 every case got a fresh ChatService whose retrieval
engine held whatever BM25 index the runtime served at that moment, so a
reindex during the run split the run across two indexes. A change detected
during the run only blocked the final report: the checkpoints already
written stayed reusable. And a title-only change to the corpus was not
detected at all.

The corpus change is made the way the API makes it: the runtime's in-process
BM25 index object is replaced (app/services/document_index.py).
"""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select

from app.api.routes.chat import get_chat_service
from app.api.routes.evaluations import build_evaluation_service
from app.bm25 import BM25Document, BM25Index
from app.models import EvaluationQuestionResult, EvaluationRun
from app.retrieval.engine import RetrievalEngine
from app.schemas.evaluation import EvaluationRunRequest
from app.services.chat import ChatService
from app.services.evaluation import EvaluationConfigMismatchError, EvaluationExecutionOptions

from .test_evaluation_execution_lease import _load, _queued_run
from .test_evaluation_reproducibility import _index_documents, _questions


def _retitled(index: BM25Index) -> BM25Index:
    """Same chunk ids and texts, different titles: ranks differently."""

    changed = BM25Index()
    changed.rebuild(
        [replace(document, title=f"{document.title} (revised)") for document in index._documents]
    )
    return changed


def _with_added_chunk(index: BM25Index) -> BM25Index:
    """A content change: also visible to the previous content-only fingerprint."""

    changed = BM25Index()
    changed.rebuild(
        [
            *index._documents,
            BM25Document(
                "added-chunk", "added-doc", "新增文件", "新增内容", "https://e.invalid/", {}
            ),
        ]
    )
    return changed


REINDEXES = pytest.mark.parametrize(
    "reindex", [_retitled, _with_added_chunk], ids=["title-only", "added-chunk"]
)


def _report(result_path: str) -> dict[str, Any]:
    payload = json.loads(Path(result_path).read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    return payload


@pytest.fixture
def restore_index(app: FastAPI) -> Iterator[None]:
    original = app.state.runtime.bm25_index
    yield
    app.state.runtime.bm25_index = original


def _record_searched_indexes(monkeypatch: pytest.MonkeyPatch) -> list[BM25Index]:
    searched: list[BM25Index] = []
    original = RetrievalEngine.search

    async def recording(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        searched.append(self.bm25_index)
        return await original(self, *args, **kwargs)

    monkeypatch.setattr(RetrievalEngine, "search", recording)
    return searched


async def _completed_checkpoints(app: FastAPI, run_id: int) -> list[str]:
    async with app.state.database.session_factory() as session:
        rows = await session.execute(
            select(EvaluationQuestionResult.question_id).where(
                EvaluationQuestionResult.evaluation_run_id == run_id,
                EvaluationQuestionResult.status == "completed",
            )
        )
        return list(rows.scalars())


@pytest.mark.skipif(
    not os.environ.get("ODIRAG_TEST_POSTGRES_URL"),
    reason=(
        "needs a real database: stopping the run cancels the sibling case mid-query, and "
        "in-memory SQLite replaces the invalidated connection with an empty database"
    ),
)
@REINDEXES
async def test_concurrent_cases_search_the_index_pinned_when_the_run_started(
    app: FastAPI,
    client: httpx.AsyncClient,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    restore_index: None,
    reindex: Callable[[BM25Index], BM25Index],
) -> None:
    questions = _questions(await _index_documents(app, client, auth_headers))
    run_id = await _queued_run(app, questions, "snapshot-concurrent")
    pinned = app.state.runtime.bm25_index
    searched = _record_searched_indexes(monkeypatch)
    runtime = app.state.runtime

    @asynccontextmanager
    async def per_case() -> AsyncIterator[ChatService]:
        # A reindex lands after the run started, before this case's service
        # is built: the case must still search the run's index.
        runtime.bm25_index = reindex(pinned)
        async with app.state.database.session_factory() as case_session:
            yield get_chat_service(case_session, app.state.settings, runtime)

    async with app.state.database.session_factory() as session:
        service = build_evaluation_service(
            session, app.state.settings, runtime, chat_service_factory=per_case
        )
        with pytest.raises(EvaluationConfigMismatchError, match="corpus changed"):
            await service.resume(
                run_id,
                options=EvaluationExecutionOptions(concurrency=2, case_timeout_seconds=30),
            )

    assert searched and all(index is pinned for index in searched)
    # The corpus changed during the run: nothing measured in it is reusable.
    assert await _completed_checkpoints(app, run_id) == []
    assert (await _load(app, run_id)).status == "failed"


@REINDEXES
async def test_reindex_during_a_run_invalidates_its_checkpoints(
    app: FastAPI,
    client: httpx.AsyncClient,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    restore_index: None,
    reindex: Callable[[BM25Index], BM25Index],
) -> None:
    questions = _questions(await _index_documents(app, client, auth_headers))
    run_id = await _queued_run(app, questions, "snapshot-midrun")
    runtime = app.state.runtime
    pinned = runtime.bm25_index
    searched = _record_searched_indexes(monkeypatch)
    original_search = RetrievalEngine.search

    async def reindex_before_the_second_case(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        if searched and runtime.bm25_index is pinned:  # first case checkpointed
            runtime.bm25_index = reindex(pinned)
        return await original_search(self, *args, **kwargs)

    monkeypatch.setattr(RetrievalEngine, "search", reindex_before_the_second_case)

    async with app.state.database.session_factory() as session:
        service = build_evaluation_service(session, app.state.settings, runtime)
        with pytest.raises(EvaluationConfigMismatchError, match="corpus changed"):
            await service.resume(run_id)
    assert await _completed_checkpoints(app, run_id) == []
    assert (await _load(app, run_id)).status == "failed"

    # Resuming on the new corpus measures every question again on it alone.
    async with app.state.database.session_factory() as session:
        service = build_evaluation_service(session, app.state.settings, runtime)
        run = await service.resume(run_id)
        assert run.status == "completed"
        new_version = run.corpus_version
        result_path = run.result_path
    stored = await _load(app, run_id)
    assert stored.corpus_version == new_version
    assert stored.completed_question_count == len(questions)
    assert result_path
    payload = _report(result_path)
    assert payload["metadata"]["resumed_question_count"] == 0
    assert payload["metadata"]["corpus_version"] == new_version
    # The version covers the BM25 retrieval fields only; the vector store was
    # not compared, and the report must not claim it was.
    assert payload["metadata"]["vector_store_verified"] is False


async def test_resume_after_a_title_only_reindex_is_rejected(
    app: FastAPI, client: httpx.AsyncClient, auth_headers: dict[str, str], restore_index: None
) -> None:
    questions = _questions(await _index_documents(app, client, auth_headers))
    async with app.state.database.session_factory() as session:
        service = build_evaluation_service(session, app.state.settings, app.state.runtime)
        finished = await service.run(
            EvaluationRunRequest.model_validate({"run_name": "donor", "questions": questions})
        )
        donor = (
            (
                await session.execute(
                    select(EvaluationQuestionResult).where(
                        EvaluationQuestionResult.evaluation_run_id == finished.id
                    )
                )
            )
            .scalars()
            .first()
        )
        assert donor is not None
        run = await service.create_run(
            EvaluationRunRequest.model_validate({"run_name": "partial", "questions": questions})
        )
        # Checkpointed on the current corpus, as by an interrupted worker.
        await service.repository.save_question_result(
            run,
            question_id=donor.question_id,
            status="completed",
            attempts=1,
            error_type=None,
            result_json=dict(donor.result_json),
        )
        await session.commit()
        run_id = run.id

    app.state.runtime.bm25_index = _retitled(app.state.runtime.bm25_index)
    async with app.state.database.session_factory() as session:
        service = build_evaluation_service(session, app.state.settings, app.state.runtime)
        with pytest.raises(EvaluationConfigMismatchError, match="corpus changed"):
            await service.resume(run_id)
    stored = await _load(app, run_id)
    assert isinstance(stored, EvaluationRun) and stored.status == "failed"
    # Refused, not discarded: the operator decides (new run, or explicit override).
    assert await _completed_checkpoints(app, run_id) == [donor.question_id]
