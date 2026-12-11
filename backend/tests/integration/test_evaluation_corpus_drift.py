"""Checkpoints measured on one corpus must not be mixed with results on another.

The run's config fingerprint covers the answer pipeline, not the indexed
corpus. Before this check, a run resumed after a reindex combined old
checkpoints with new results while still reporting the original
corpus_version. The corpus change is made the way the API makes it: the
runtime's in-process BM25 index is replaced.
"""

from __future__ import annotations

from collections.abc import Iterator

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select

from app.api.routes.evaluations import build_evaluation_service
from app.bm25 import BM25Document, BM25Index
from app.evaluation.protocol import corpus_version
from app.models import EvaluationQuestionResult, EvaluationRun
from app.schemas.evaluation import EvaluationRunRequest
from app.services.evaluation import EvaluationConfigMismatchError

from .test_evaluation_reproducibility import _index_documents, _questions


def _reindexed(index: BM25Index) -> BM25Index:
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


@pytest.fixture
def restore_index(app: FastAPI) -> Iterator[None]:
    original = app.state.runtime.bm25_index
    yield
    app.state.runtime.bm25_index = original


async def test_queued_run_records_the_corpus_it_actually_evaluates(
    app: FastAPI, client: httpx.AsyncClient, auth_headers: dict[str, str], restore_index: None
) -> None:
    questions = _questions(await _index_documents(app, client, auth_headers))
    async with app.state.database.session_factory() as session:
        service = build_evaluation_service(session, app.state.settings, app.state.runtime)
        run = await service.create_run(
            EvaluationRunRequest.model_validate({"run_name": "queued", "questions": questions})
        )
        submitted_corpus = run.corpus_version
        run_id = run.id

    app.state.runtime.bm25_index = _reindexed(app.state.runtime.bm25_index)
    async with app.state.database.session_factory() as session:
        service = build_evaluation_service(session, app.state.settings, app.state.runtime)
        run = await service.resume(run_id)
        assert run.status == "completed"
        assert run.corpus_version != submitted_corpus
        assert run.corpus_version == corpus_version(service.chat_service)[:96]


async def test_resume_with_checkpoints_from_another_corpus_is_rejected(
    app: FastAPI, client: httpx.AsyncClient, auth_headers: dict[str, str], restore_index: None
) -> None:
    questions = _questions(await _index_documents(app, client, auth_headers))
    async with app.state.database.session_factory() as session:
        service = build_evaluation_service(session, app.state.settings, app.state.runtime)
        finished = await service.run(
            EvaluationRunRequest.model_validate({"run_name": "source", "questions": questions})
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
            EvaluationRunRequest.model_validate({"run_name": "interrupted", "questions": questions})
        )
        # A checkpoint written on the current corpus, as by an interrupted worker.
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

    app.state.runtime.bm25_index = _reindexed(app.state.runtime.bm25_index)
    async with app.state.database.session_factory() as session:
        service = build_evaluation_service(session, app.state.settings, app.state.runtime)
        with pytest.raises(EvaluationConfigMismatchError, match="corpus changed"):
            await service.resume(run_id)
        session.expire_all()
        stored = await session.get(EvaluationRun, run_id)
        assert stored is not None
        assert stored.status == "failed"
        checkpoints = (
            (
                await session.execute(
                    select(EvaluationQuestionResult).where(
                        EvaluationQuestionResult.evaluation_run_id == run_id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert [row.question_id for row in checkpoints] == [donor.question_id]
