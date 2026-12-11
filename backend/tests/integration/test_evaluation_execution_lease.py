"""Phase 1.5 reverse review: one evaluation run, one owner.

Against the Phase 1 code these scenarios executed a run twice: ``resume`` read
the status, then set it to ``running`` in a separate statement, and no write
checked who owned the run. Celery is configured with ``task_acks_late`` and
``task_reject_on_worker_lost``, so a redelivered message is an expected event,
not a hypothetical one.

Real ChatService/RetrievalEngine on the SQLite test deployment; only the
point at which a competing actor acts is injected.
"""

from __future__ import annotations

import asyncio
import os
from collections import Counter
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import update

import app.services.evaluation as evaluation_module
from app.api.routes.evaluations import build_evaluation_service
from app.models import EvaluationRun
from app.schemas.evaluation import EvaluationRunRequest
from app.services.evaluation import (
    EvaluationExecutionOptions,
    EvaluationLeaseLostError,
    EvaluationNotClaimableError,
)

from .test_evaluation_reproducibility import _index_documents, _questions


async def _queued_run(app: FastAPI, questions: list[dict[str, object]], name: str) -> int:
    async with app.state.database.session_factory() as session:
        service = build_evaluation_service(session, app.state.settings, app.state.runtime)
        run = await service.create_run(
            EvaluationRunRequest.model_validate({"run_name": name, "questions": questions})
        )
        assert run.status == "queued"
        return run.id


async def _load(app: FastAPI, run_id: int) -> EvaluationRun:
    async with app.state.database.session_factory() as session:
        run = await session.get(EvaluationRun, run_id)
        assert run is not None
        return run


def _count_chat_calls(monkeypatch: pytest.MonkeyPatch) -> Counter[str]:
    calls: Counter[str] = Counter()
    original = evaluation_module._ChatEvaluationAdapter.chat

    async def counting(self, case, retrieval):  # type: ignore[no-untyped-def]
        calls[case.question_id] += 1
        await asyncio.sleep(0)  # let a competing execution interleave
        return await original(self, case, retrieval)

    monkeypatch.setattr(evaluation_module._ChatEvaluationAdapter, "chat", counting)
    return calls


async def test_two_concurrent_executions_of_one_run_execute_it_once(
    app: FastAPI,
    client: httpx.AsyncClient,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    questions = _questions(await _index_documents(app, client, auth_headers))
    run_id = await _queued_run(app, questions, "lease-duplicate")
    calls = _count_chat_calls(monkeypatch)

    async def worker() -> str:
        async with app.state.database.session_factory() as session:
            service = build_evaluation_service(session, app.state.settings, app.state.runtime)
            try:
                await service.resume(run_id)
            except EvaluationNotClaimableError:
                return "skipped"
            return "executed"

    outcomes = sorted(await asyncio.gather(worker(), worker()))
    assert outcomes == ["executed", "skipped"]
    assert all(count == 1 for count in calls.values())
    assert len(calls) == len(questions)
    stored = await _load(app, run_id)
    assert stored.status == "completed"
    assert stored.completed_question_count == len(questions)


async def test_completed_run_cannot_be_executed_again(
    app: FastAPI, client: httpx.AsyncClient, auth_headers: dict[str, str]
) -> None:
    questions = _questions(await _index_documents(app, client, auth_headers))
    run_id = await _queued_run(app, questions, "lease-completed")
    async with app.state.database.session_factory() as session:
        service = build_evaluation_service(session, app.state.settings, app.state.runtime)
        await service.resume(run_id)
        run = await service.get_run(run_id)
        assert run is not None and run.status == "completed"
        with pytest.raises(EvaluationNotClaimableError):
            await service.execute(run)
    assert (await _load(app, run_id)).status == "completed"


async def test_worker_that_lost_its_run_stops_and_does_not_overwrite_state(
    app: FastAPI,
    client: httpx.AsyncClient,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The stale sweep (or a new owner) takes the run while a slow worker is mid-run."""

    questions = _questions(await _index_documents(app, client, auth_headers))
    run_id = await _queued_run(app, questions, "lease-lost")
    original = evaluation_module._ChatEvaluationAdapter.chat
    calls: list[str] = []

    async def chat_then_lose_lease(self, case, retrieval):  # type: ignore[no-untyped-def]
        calls.append(case.question_id)
        async with app.state.database.session_factory() as other:
            await other.execute(
                update(EvaluationRun)
                .where(EvaluationRun.id == run_id)
                .values(status="interrupted", error_summary="heartbeat lost; resumable")
            )
            await other.commit()
        return await original(self, case, retrieval)

    monkeypatch.setattr(evaluation_module._ChatEvaluationAdapter, "chat", chat_then_lose_lease)
    async with app.state.database.session_factory() as session:
        service = build_evaluation_service(session, app.state.settings, app.state.runtime)
        with pytest.raises(EvaluationLeaseLostError):
            await service.resume(run_id)
    # It stopped at the first checkpoint instead of running every question,
    # and left the state written by the other actor untouched.
    assert len(calls) == 1
    stored = await _load(app, run_id)
    assert stored.status == "interrupted"
    assert stored.error_summary == "heartbeat lost; resumable"
    assert stored.completed_question_count == 0


async def test_running_run_with_stale_heartbeat_can_be_claimed(
    app: FastAPI, client: httpx.AsyncClient, auth_headers: dict[str, str]
) -> None:
    questions = _questions(await _index_documents(app, client, auth_headers))
    run_id = await _queued_run(app, questions, "lease-stale")
    async with app.state.database.session_factory() as session:
        await session.execute(
            update(EvaluationRun)
            .where(EvaluationRun.id == run_id)
            .values(
                status="running",
                execution_token="dead-worker",
                heartbeat_at=datetime.now(UTC) - timedelta(hours=1),
            )
        )
        await session.commit()
        service = build_evaluation_service(session, app.state.settings, app.state.runtime)
        run = await service.get_run(run_id)
        assert run is not None
        await service.execute(run)
    stored = await _load(app, run_id)
    assert stored.status == "completed"
    assert stored.execution_token not in (None, "dead-worker")


async def test_running_run_with_fresh_heartbeat_is_not_claimable(
    app: FastAPI, client: httpx.AsyncClient, auth_headers: dict[str, str]
) -> None:
    questions = _questions(await _index_documents(app, client, auth_headers))
    run_id = await _queued_run(app, questions, "lease-fresh")
    async with app.state.database.session_factory() as session:
        await session.execute(
            update(EvaluationRun)
            .where(EvaluationRun.id == run_id)
            .values(
                status="running",
                execution_token="live-worker",
                heartbeat_at=datetime.now(UTC),
            )
        )
        await session.commit()
        service = build_evaluation_service(session, app.state.settings, app.state.runtime)
        run = await service.get_run(run_id)
        assert run is not None
        with pytest.raises(EvaluationNotClaimableError):
            await service.execute(run)
    stored = await _load(app, run_id)
    assert stored.status == "running"
    assert stored.execution_token == "live-worker"


async def test_cancelled_execution_is_resumable_not_failed(
    app: FastAPI,
    client: httpx.AsyncClient,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    questions = _questions(await _index_documents(app, client, auth_headers))
    run_id = await _queued_run(app, questions, "lease-cancel")

    # Cancellation is raised from inside the pipeline call (as when the
    # worker's event loop is shut down). The state is read in the same session:
    # SQLAlchemy invalidates a connection returned to the pool while a
    # CancelledError is propagating, and with in-memory SQLite that drops the
    # whole test database (with PostgreSQL it only closes one connection).
    async def cancelled(self, case, retrieval):  # type: ignore[no-untyped-def]
        raise asyncio.CancelledError()

    monkeypatch.setattr(evaluation_module._ChatEvaluationAdapter, "chat", cancelled)
    async with app.state.database.session_factory() as session:
        service = build_evaluation_service(session, app.state.settings, app.state.runtime)
        with pytest.raises(asyncio.CancelledError):
            await service.resume(run_id)
        session.expire_all()
        stored = await session.get(EvaluationRun, run_id)
        assert stored is not None
        assert stored.status == "interrupted"
        assert stored.error_summary is not None
        assert stored.error_summary.startswith("CancelledError:")


async def test_case_timeout_must_fit_inside_the_stale_window(
    app: FastAPI, client: httpx.AsyncClient, auth_headers: dict[str, str]
) -> None:
    async with app.state.database.session_factory() as session:
        service = build_evaluation_service(session, app.state.settings, app.state.runtime)
        window = service.stale_after_seconds
        with pytest.raises(ValueError, match="stale-run window"):
            service._check_options(
                EvaluationExecutionOptions(case_timeout_seconds=window, max_attempts=1)
            )
        service._check_options(
            EvaluationExecutionOptions(case_timeout_seconds=window / 4, max_attempts=2)
        )


@pytest.mark.skipif(
    not os.environ.get("ODIRAG_TEST_POSTGRES_URL"),
    reason="needs PostgreSQL: with in-memory SQLite, cancelling mid-session drops the database",
)
async def test_cancelling_the_worker_task_leaves_the_run_resumable(
    app: FastAPI,
    client: httpx.AsyncClient,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    questions = _questions(await _index_documents(app, client, auth_headers))
    run_id = await _queued_run(app, questions, "lease-task-cancel")
    entered = asyncio.Event()

    async def hang(self, case, retrieval):  # type: ignore[no-untyped-def]
        entered.set()
        await asyncio.sleep(30)

    monkeypatch.setattr(evaluation_module._ChatEvaluationAdapter, "chat", hang)

    async def worker() -> None:
        async with app.state.database.session_factory() as session:
            service = build_evaluation_service(session, app.state.settings, app.state.runtime)
            await service.resume(run_id)

    task = asyncio.create_task(worker())
    await asyncio.wait_for(entered.wait(), timeout=10)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    stored = await _load(app, run_id)
    assert stored.status == "interrupted"
    assert stored.error_summary is not None and stored.error_summary.startswith("CancelledError")
