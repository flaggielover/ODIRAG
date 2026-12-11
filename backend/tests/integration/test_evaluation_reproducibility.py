"""P1-6: protocol isolation, configuration snapshots, checkpoint/resume, paired comparison.

These run the real ChatService/RetrievalEngine against an indexed SQLite +
local-vector test deployment (no model mocks). Only the Celery broker call is
replaced, because no broker runs in the test environment.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select

import app.services.evaluation as evaluation_module
from app.api.routes.evaluations import build_evaluation_service
from app.models import Document, EvaluationQuestionResult, EvaluationRun, Source, SourceColumn
from app.services.chat import ChatService
from app.services.evaluation import EvaluationConfigMismatchError
from app.tasks.celery_app import celery_app


async def _index_documents(
    app: FastAPI, client: httpx.AsyncClient, auth_headers: dict[str, str]
) -> list[tuple[str, str]]:
    """Index two documents; return [(public_document_id, first_chunk_id), ...]."""

    contents = [
        ("Software research support policy", "Software companies can apply for research funding."),
        (
            "Factory equipment upgrade policy",
            "Manufacturers can apply for equipment upgrade grants.",
        ),
    ]
    created: list[tuple[int, str]] = []
    async with app.state.database.session_factory() as session:
        source = Source(
            source_key=f"repro-source-{uuid.uuid4()}",
            name="Reproducibility Government",
            domain="repro.gov",
            homepage_url="https://repro.gov/",
            official_status="official",
        )
        column = SourceColumn(
            source=source,
            column_key="policies",
            column_name="Policies",
            column_url="https://repro.gov/policies",
            request_interval_seconds=0,
        )
        for index, (title, body) in enumerate(contents):
            document = Document(
                document_id=str(uuid.uuid4()),
                source=source,
                source_column=column,
                title=title,
                source_url=f"https://repro.gov/policies/{index}",
                publish_date=date(2026, 2, 1),
                content=f"# {title}\n\n{body}",
                word_count=len(body.split()),
                final_status="approved",
                index_status="pending",
                version=1,
                document_type="industry_policy",
            )
            session.add(document)
            await session.flush()
            created.append((document.id, document.document_id))
        await session.commit()
    result: list[tuple[str, str]] = []
    for database_id, public_id in created:
        indexed = await client.post(f"/api/documents/{database_id}/reindex", headers=auth_headers)
        assert indexed.status_code == 200, indexed.text
        result.append((public_id, indexed.json()["vector_point_ids"][0]))
    return result


def _questions(documents: list[tuple[str, str]]) -> list[dict[str, Any]]:
    (software_doc, software_chunk), _ = documents
    suffix = uuid.uuid4().hex[:8]
    return [
        {
            "question_id": f"repro-answer-{suffix}",
            "question": "What research support can software companies apply for?",
            "query_type": "rag",
            "expected_document_ids": [software_doc],
            "expected_chunk_ids": [software_chunk],
            "expected_answer_points": ["Software companies can apply for research funding"],
            # A Gold label that names the answer document: exactly the oracle
            # leakage the production protocol must not pass into retrieval.
            "expected_filters": {"document_id": software_doc},
            "created_by": "integration-test",
            "verified": True,
        },
        {
            "question_id": f"repro-refusal-{suffix}",
            "question": "What is the current weather on Mars?",
            "query_type": "rag",
            "should_refuse": True,
            "created_by": "integration-test",
            "verified": True,
        },
    ]


async def test_production_protocol_never_passes_gold_filters_into_retrieval(
    app: FastAPI, client: httpx.AsyncClient, auth_headers: dict[str, str]
) -> None:
    documents = await _index_documents(app, client, auth_headers)
    questions = _questions(documents)
    software_doc = documents[0][0]

    production = await client.post(
        "/api/evaluations/run",
        headers=auth_headers,
        json={"run_name": "repro-production", "questions": questions},
    )
    assert production.status_code == 200, production.text
    production_body = production.json()
    assert production_body["protocol"] == "production"
    assert production_body["status"] == "completed"
    assert production_body["completed_question_count"] == 2
    assert production_body["failed_question_count"] == 0
    assert len(production_body["config_fingerprint"]) == 64
    assert len(production_body["dataset_version"]) == 64
    assert production_body["corpus_version"].startswith("bm25-retrieval-v2:")
    assert production_body["code_version"]
    # top_k defaults to the deployment's final_top_k, not the historical 10.
    assert production_body["top_k"] == app.state.runtime.retrieval_config.final_top_k

    legacy = await client.post(
        "/api/evaluations/run",
        headers=auth_headers,
        json={
            "run_name": "repro-legacy",
            "question_ids": [question["question_id"] for question in questions],
            "protocol": "legacy_oracle_filters",
        },
    )
    assert legacy.status_code == 200, legacy.text
    legacy_body = legacy.json()
    assert legacy_body["protocol"] == "legacy_oracle_filters"
    assert legacy_body["top_k"] == 10
    assert legacy_body["dataset_version"] == production_body["dataset_version"]
    assert legacy_body["config_fingerprint"] != production_body["config_fingerprint"]

    production_report = (
        await client.get(f"/api/evaluations/{production_body['id']}/report", headers=auth_headers)
    ).json()
    legacy_report = (
        await client.get(f"/api/evaluations/{legacy_body['id']}/report", headers=auth_headers)
    ).json()
    production_answer = production_report["questions"][0]
    legacy_answer = legacy_report["questions"][0]
    assert "document_id" not in production_answer["expected_filters"]
    assert "document_id" not in production_answer["retrieval_trace"]["filters"]
    assert legacy_answer["retrieval_trace"]["filters"]["document_id"] == software_doc
    assert production_report["metadata"]["protocol"] == "production"
    assert legacy_report["metadata"]["protocol_description"].startswith("ORACLE")

    # Label-aware outcome taxonomy and Wilson intervals are in the report.
    assert production_report["questions"][1]["outcome"] == "correct_refusal"
    assert production_report["outcome_breakdown"]["outcomes"]["correct_refusal"] == 1
    refusal_ci = production_report["confidence_intervals"]["refusal_miss_rate"]
    assert refusal_ci["n"] == 1 and refusal_ci["successes"] == 0
    assert production_report["aggregate"]["retrieval_assessed_questions"] == 1

    # Mismatched protocols are refused for paired comparison.
    refused = await client.get(
        "/api/evaluations/compare",
        headers=auth_headers,
        params={"baseline": legacy_body["id"], "candidate": production_body["id"]},
    )
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "EVALUATIONS_NOT_COMPARABLE"

    rerun = await client.post(
        "/api/evaluations/run",
        headers=auth_headers,
        json={
            "run_name": "repro-production-2",
            "question_ids": [question["question_id"] for question in questions],
        },
    )
    assert rerun.status_code == 200, rerun.text
    assert rerun.json()["config_fingerprint"] == production_body["config_fingerprint"]
    comparison = await client.get(
        "/api/evaluations/compare",
        headers=auth_headers,
        params={"baseline": production_body["id"], "candidate": rerun.json()["id"]},
    )
    assert comparison.status_code == 200, comparison.text
    compared = comparison.json()
    assert compared["shared_question_count"] == 2
    assert compared["config_differences"] == []
    assert compared["paired"]["refusal_correct"]["n"] == 2
    assert compared["paired"]["refusal_correct"]["mcnemar_p"] == 1.0

    diff = await client.get(
        f"/api/evaluations/{production_body['id']}/config-diff", headers=auth_headers
    )
    assert diff.status_code == 200
    assert diff.json()["comparable"] is True

    deployment = await client.get("/api/evaluations/deployment-config", headers=auth_headers)
    assert deployment.status_code == 200
    deployment_body = deployment.json()
    assert deployment_body["pipeline"]["output_safety"]["policy"] == "output-safety-v2"
    serialized = str(deployment_body).lower()
    for secret_marker in ("api_key", "password", "secret", "authorization"):
        assert secret_marker not in serialized


async def test_interrupted_run_resumes_from_checkpoints_without_rerunning_questions(
    app: FastAPI,
    client: httpx.AsyncClient,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    documents = await _index_documents(app, client, auth_headers)
    questions = _questions(documents)
    queued: list[tuple[str, list[Any], dict[str, Any]]] = []
    monkeypatch.setattr(
        celery_app,
        "send_task",
        lambda name, args=None, kwargs=None: queued.append((name, args or [], kwargs or {})),
    )

    submitted = await client.post(
        "/api/evaluations/jobs",
        headers=auth_headers,
        json={"run_name": "repro-job", "questions": questions, "max_attempts": 1},
    )
    assert submitted.status_code == 202, submitted.text
    job = submitted.json()
    assert job["status"] == "queued"
    assert queued == [
        (
            "odirag.evaluation.execute",
            [job["id"]],
            {"concurrency": 1, "case_timeout_seconds": 120.0, "max_attempts": 1},
        )
    ]

    calls = 0
    original_answer = ChatService.answer

    async def counting_answer(self: ChatService, *args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        return await original_answer(self, *args, **kwargs)

    monkeypatch.setattr(ChatService, "answer", counting_answer)

    # Simulate a worker crash after every question was checkpointed but before
    # the report was written.
    def crash(*_args: Any, **_kwargs: Any) -> Any:
        raise OSError("disk full")

    monkeypatch.setattr(evaluation_module, "write_evaluation_reports", crash)
    async with app.state.database.session_factory() as session:
        service = build_evaluation_service(session, app.state.settings, app.state.runtime)
        with pytest.raises(OSError):
            await service.resume(job["id"])
    assert calls == 2

    failed = (await client.get(f"/api/evaluations/{job['id']}", headers=auth_headers)).json()
    assert failed["status"] == "failed"
    assert failed["error_summary"] == "OSError:unexpected"
    assert failed["completed_question_count"] == 2

    monkeypatch.undo()
    monkeypatch.setattr(ChatService, "answer", counting_answer)
    async with app.state.database.session_factory() as session:
        service = build_evaluation_service(session, app.state.settings, app.state.runtime)
        resumed = await service.resume(job["id"])
        assert resumed.status == "completed"
    assert calls == 2, "checkpointed questions must not be executed again"

    report = (await client.get(f"/api/evaluations/{job['id']}/report", headers=auth_headers)).json()
    assert report["metadata"]["resumed_question_count"] == 2
    assert report["questions"][1]["outcome"] == "correct_refusal"

    async with app.state.database.session_factory() as session:
        rows = (
            await session.execute(
                select(EvaluationQuestionResult).where(
                    EvaluationQuestionResult.evaluation_run_id == job["id"]
                )
            )
        ).scalars()
        assert sorted(row.status for row in rows) == ["completed", "completed"]

    not_resumable = await client.post(
        f"/api/evaluations/{job['id']}/resume", headers=auth_headers, json={}
    )
    assert not_resumable.status_code == 409


async def test_resume_refuses_when_pipeline_configuration_changed(
    app: FastAPI, client: httpx.AsyncClient, auth_headers: dict[str, str]
) -> None:
    documents = await _index_documents(app, client, auth_headers)
    questions = _questions(documents)
    async with app.state.database.session_factory() as session:
        service = build_evaluation_service(session, app.state.settings, app.state.runtime)
        from app.schemas.evaluation import EvaluationRunRequest

        run = await service.create_run(
            EvaluationRunRequest.model_validate(
                {"run_name": "repro-config", "questions": questions}
            ),
            status="queued",
        )
        stored = await session.get(EvaluationRun, run.id)
        assert stored is not None
        stored.config_fingerprint = "0" * 64
        await session.commit()
        with pytest.raises(EvaluationConfigMismatchError):
            await service.resume(run.id)


async def test_stale_running_runs_are_marked_interrupted(
    app: FastAPI, client: httpx.AsyncClient, auth_headers: dict[str, str]
) -> None:
    from datetime import UTC, datetime, timedelta

    documents = await _index_documents(app, client, auth_headers)
    questions = _questions(documents)
    async with app.state.database.session_factory() as session:
        service = build_evaluation_service(session, app.state.settings, app.state.runtime)
        from app.schemas.evaluation import EvaluationRunRequest

        run = await service.create_run(
            EvaluationRunRequest.model_validate(
                {"run_name": "repro-stale", "questions": questions}
            ),
            status="running",  # a run whose worker died without a final write
        )
        run.heartbeat_at = datetime.now(UTC) - timedelta(hours=2)
        await session.commit()
        interrupted = await service.mark_stale_runs_interrupted(
            stale_before=datetime.now(UTC) - timedelta(minutes=15)
        )
        assert run.id in interrupted
        refreshed = await session.get(EvaluationRun, run.id)
        assert refreshed is not None and refreshed.status == "interrupted"


async def test_concurrent_execution_uses_one_session_per_case(
    app: FastAPI, client: httpx.AsyncClient, auth_headers: dict[str, str]
) -> None:
    from collections.abc import AsyncIterator
    from contextlib import asynccontextmanager

    from app.api.routes.chat import get_chat_service
    from app.schemas.evaluation import EvaluationRunRequest
    from app.services.evaluation import EvaluationExecutionOptions

    documents = await _index_documents(app, client, auth_headers)
    questions = _questions(documents)
    opened = 0

    @asynccontextmanager
    async def per_case() -> AsyncIterator[ChatService]:
        nonlocal opened
        opened += 1
        async with app.state.database.session_factory() as case_session:
            yield get_chat_service(case_session, app.state.settings, app.state.runtime)

    async with app.state.database.session_factory() as session:
        sequential_only = build_evaluation_service(session, app.state.settings, app.state.runtime)
        with pytest.raises(ValueError, match="per-case chat service factory"):
            await sequential_only.run(
                EvaluationRunRequest.model_validate(
                    {"run_name": "repro-no-factory", "questions": questions}
                ),
                options=EvaluationExecutionOptions(concurrency=2),
            )
        service = build_evaluation_service(
            session, app.state.settings, app.state.runtime, chat_service_factory=per_case
        )
        run = await service.run(
            EvaluationRunRequest.model_validate(
                {"run_name": "repro-concurrent", "questions": questions}
            ),
            options=EvaluationExecutionOptions(concurrency=2, case_timeout_seconds=30),
        )
        assert run.status == "completed"
        assert run.completed_question_count == 2
    assert opened == 2


async def test_failure_inside_an_open_transaction_marks_the_run_failed(
    app: FastAPI,
    client: httpx.AsyncClient,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Phase 1.5 regression: the failure handler read ``run.id`` after a rollback.

    Rolling back expires the ORM object; reading it again needs implicit IO,
    which raised MissingGreenlet inside the handler, was swallowed, and left
    the run "running" with no error summary.
    """

    from app.repositories.evaluation import EvaluationRepository
    from app.schemas.evaluation import EvaluationRunRequest

    questions = _questions(await _index_documents(app, client, auth_headers))

    async def broken_checkpoint(self, run, **_: Any) -> None:  # type: ignore[no-untyped-def]
        await self.session.execute(select(EvaluationRun.id).limit(1))  # opens a transaction
        raise RuntimeError("checkpoint write failed")

    monkeypatch.setattr(EvaluationRepository, "save_question_result", broken_checkpoint)
    async with app.state.database.session_factory() as session:
        service = build_evaluation_service(session, app.state.settings, app.state.runtime)
        run = await service.create_run(
            EvaluationRunRequest.model_validate(
                {"run_name": "repro-midtx-failure", "questions": questions}
            ),
            status="queued",
        )
        run_id = run.id
        with pytest.raises(RuntimeError, match="checkpoint write failed"):
            await service.resume(run_id)
        session.expire_all()
        stored = await session.get(EvaluationRun, run_id)
        assert stored is not None
        assert stored.status == "failed"
        assert stored.error_summary is not None
        assert stored.error_summary.startswith("RuntimeError:")
