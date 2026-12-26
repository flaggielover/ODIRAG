"""WP-ENG fault injection. Use disposable services via ODIRAG_TEST_*."""

from __future__ import annotations

import asyncio
from collections import Counter
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text

from app.api.routes.chat import get_chat_service
from app.api.routes.evaluations import build_evaluation_service
from app.models import EvaluationQuestionResult, EvaluationRun
from app.services import health
from app.services.chat import ChatService
from app.services.evaluation import (
    EvaluationExecutionOptions,
    EvaluationLeaseLostError,
    EvaluationNotClaimableError,
)

from .lease_clock import lease_clock
from .test_evaluation_execution_lease import _load, _queued_run
from .test_evaluation_reproducibility import _index_documents, _questions
from .test_evaluation_stale_sweep import _set


async def test_metrics_probe_timeout_preserves_admin_transaction(
    app, client, auth_headers, monkeypatch
):
    engine = app.state.database.async_engine
    if engine.dialect.name == "sqlite":
        # A real query still in progress when the probe is cancelled.
        query = """WITH RECURSIVE slow(x) AS
        (VALUES(0) UNION ALL SELECT x+1 FROM slow WHERE x<500000)
        SELECT sum(x) FROM slow"""
    else:
        query = "SELECT pg_sleep(0.25)"
    monkeypatch.setattr(health, "text", lambda _: text(query))
    monkeypatch.setattr(app.state.settings, "dependency_timeout_seconds", 0.02)
    response = await client.get("/api/system/metrics", headers=auth_headers)
    assert response.status_code == 200
    assert response.json()["dependencies"]["database"]["status"] == "unavailable"
    async with app.state.database.session_factory() as session:
        assert (await session.execute(select(EvaluationRun))).all() == []


async def test_independent_sessions_cannot_commit_each_others_work(app):
    factory = app.state.database.session_factory
    async with factory() as writer, factory() as reader:
        await reader.execute(text("SELECT 1"))
        writer.add(EvaluationRun(run_name="uncommitted"))
        await writer.flush()
        await reader.commit()
        # A SQLite reader can wait behind the writer. Release it concurrently.
        rows, _ = await asyncio.gather(reader.execute(select(EvaluationRun)), writer.rollback())
        assert rows.all() == []
    async with factory() as session:
        assert (await session.execute(select(EvaluationRun))).all() == []


async def test_workers_retries_and_concurrent_checkpoints(app, client, auth_headers, monkeypatch):
    questions = _questions(await _index_documents(app, client, auth_headers))
    run_id = await _queued_run(app, questions, "workers")
    factory = app.state.database.session_factory
    settings, runtime = app.state.settings, app.state.runtime
    seen = Counter()
    original = ChatService.answer
    barrier = asyncio.Barrier(2)

    async def attempt(self, question, **kwargs):
        seen[question] += 1
        if seen[question] == 1:
            raise ConnectionError("retry")
        await asyncio.wait_for(barrier.wait(), 5)
        return await original(self, question, **kwargs)

    monkeypatch.setattr(ChatService, "answer", attempt)

    @asynccontextmanager
    async def per_case():
        async with factory() as session:
            yield get_chat_service(session, settings, runtime)

    async def worker():
        async with factory() as session:
            service = build_evaluation_service(
                session, settings, runtime, chat_service_factory=per_case
            )
            try:
                await service.resume(
                    run_id,
                    options=EvaluationExecutionOptions(
                        concurrency=2, max_attempts=2, retry_backoff_seconds=0
                    ),
                )
            except EvaluationNotClaimableError:
                return 0
            return 1

    assert sum(await asyncio.gather(*(worker() for _ in range(4)))) == 1
    assert seen == Counter({q["question"]: 2 for q in questions})
    run = await _load(app, run_id)
    assert (run.status, run.completed_question_count, run.failed_question_count) == (
        "completed",
        2,
        0,
    )
    async with factory() as session:
        rows = (await session.scalars(select(EvaluationQuestionResult))).all()
        assert {r.question_id: (r.status, r.attempts) for r in rows} == {
            q["question_id"]: ("completed", 2) for q in questions
        }


async def test_long_case_renews_while_blocked(app, client, auth_headers, monkeypatch):
    questions = _questions(await _index_documents(app, client, auth_headers))
    run_id = await _queued_run(app, questions, "slow")
    started = asyncio.Event()
    finish = asyncio.Event()
    original = ChatService.answer

    async def blocked(self, *args, **kwargs):
        started.set()
        await finish.wait()
        return await original(self, *args, **kwargs)

    monkeypatch.setattr(ChatService, "answer", blocked)
    async with app.state.database.session_factory() as session:
        service = build_evaluation_service(session, app.state.settings, app.state.runtime)
        service.stale_after_seconds = 1
        worker = asyncio.create_task(service.resume(run_id))
        try:
            await asyncio.wait_for(started.wait(), 5)
            await asyncio.sleep(1.2)
            async with app.state.database.session_factory() as other:
                sweep = build_evaluation_service(other, app.state.settings, app.state.runtime)
                cutoff = datetime.now(UTC) - timedelta(seconds=1)
                assert await sweep.mark_stale_runs_interrupted(stale_before=cutoff) == []
        finally:
            finish.set()
            await asyncio.gather(worker, return_exceptions=True)
        assert worker.result().completed_question_count == 2


async def test_heartbeat_lost_cancels_inflight_work(app, client, auth_headers, monkeypatch):
    questions = _questions(await _index_documents(app, client, auth_headers))
    run_id = await _queued_run(app, questions, "lost")
    stopped = asyncio.Event()

    async def lose_ownership(*args, **kwargs):
        await _set(app, run_id, execution_token="successor")
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    monkeypatch.setattr(ChatService, "answer", lose_ownership)
    async with app.state.database.session_factory() as session:
        service = build_evaluation_service(session, app.state.settings, app.state.runtime)
        service.stale_after_seconds = 1
        with pytest.raises(EvaluationLeaseLostError):
            await asyncio.wait_for(service.resume(run_id), 5)
    assert stopped.is_set()
    run = await _load(app, run_id)
    assert (run.execution_token, run.completed_question_count) == ("successor", 0)


async def test_failure_between_progress_flush_and_commit_rolls_back_both(
    app, client, auth_headers, monkeypatch
):
    from app.repositories.evaluation import EvaluationRepository

    questions = _questions(await _index_documents(app, client, auth_headers))
    run_id = await _queued_run(app, questions, "rollback")
    save = EvaluationRepository.save_question_result

    async def crash(self, run, **kwargs):
        await save(self, run, **kwargs)
        assert run.completed_question_count == 1
        raise OSError("simulated pre-commit failure")

    monkeypatch.setattr(EvaluationRepository, "save_question_result", crash)
    async with app.state.database.session_factory() as session:
        service = build_evaluation_service(session, app.state.settings, app.state.runtime)
        with pytest.raises(OSError, match="pre-commit"):
            await service.resume(run_id)
    run = await _load(app, run_id)
    assert (run.status, run.completed_question_count, run.failed_question_count) == ("failed", 0, 0)
    async with app.state.database.session_factory() as session:
        assert (await session.scalars(select(EvaluationQuestionResult))).all() == []


@pytest.mark.parametrize("failure", ["once", "offline", "hang"])
async def test_heartbeat_database_fault_is_bounded_by_lease(
    app, client, auth_headers, monkeypatch, failure
):
    from sqlalchemy.exc import OperationalError

    from app.repositories.evaluation import EvaluationRepository

    questions = _questions(await _index_documents(app, client, auth_headers))
    run_id = await _queued_run(app, questions, "heartbeat-db")
    started, restored, cancelled = asyncio.Event(), asyncio.Event(), asyncio.Event()
    renew = EvaluationRepository.renew_lease
    answer = ChatService.answer
    attempts = []

    async def inject(self, *args, **kwargs):
        if started.is_set() and not restored.is_set():
            attempts.append(asyncio.get_running_loop().time())
            if failure == "hang":
                await asyncio.Event().wait()
            if failure == "offline" or len(attempts) == 1:
                raise OperationalError("renew", {}, ConnectionResetError())
            ok = await renew(self, *args, **kwargs)
            restored.set()
            return ok
        return await renew(self, *args, **kwargs)

    async def block(self, *args, **kwargs):
        started.set()
        try:
            await restored.wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise
        return await answer(self, *args, **kwargs)

    monkeypatch.setattr(EvaluationRepository, "renew_lease", inject)
    monkeypatch.setattr(ChatService, "answer", block)
    async with app.state.database.session_factory() as session, asyncio.timeout(5):
        service = build_evaluation_service(session, app.state.settings, app.state.runtime)
        service.stale_after_seconds = 1
        if failure == "once":
            result = await service.resume(run_id)
            assert result.completed_question_count == 2 and not cancelled.is_set()
            assert len(attempts) == 2
        else:
            with pytest.raises(EvaluationLeaseLostError):
                await service.resume(run_id)
            assert cancelled.is_set()
            assert len(attempts) == 1 if failure == "hang" else 2 <= len(attempts) <= 5
            assert (await _load(app, run_id)).completed_question_count == 0


@pytest.mark.parametrize("memory", [True, False])
async def test_cancel_during_sqlite_insert_releases_writer(tmp_path, memory):
    import threading

    from app.config import Settings
    from app.database.session import DatabaseManager

    url = "sqlite+aiosqlite:///" + (":memory:" if memory else str(tmp_path / "cancel.db"))
    db = DatabaseManager(Settings(_env_file=None, environment="test", database_url=url))
    loop = asyncio.get_running_loop()
    entered = asyncio.Event()
    release = threading.Event()

    def pause():
        loop.call_soon_threadsafe(entered.set)
        assert release.wait(5)
        return 2

    async def write():
        async with db.async_engine.begin() as conn:
            raw = await conn.get_raw_connection()
            await raw.driver_connection.create_function("pause", 0, pause)
            await conn.execute(text("INSERT INTO cancel_probe VALUES (1)"))
            await conn.execute(text("INSERT INTO cancel_probe VALUES (pause()) RETURNING i"))

    try:
        async with db.async_engine.begin() as conn:
            await conn.execute(text("CREATE TABLE cancel_probe (i INTEGER)"))
        worker = asyncio.create_task(write())
        await asyncio.wait_for(entered.wait(), 5)
        worker.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await worker
        async with db.async_engine.begin() as conn:
            await conn.execute(text("INSERT INTO cancel_probe VALUES (3)"))
            assert (await conn.execute(text("SELECT i FROM cancel_probe"))).scalars().all() == [3]
    finally:
        release.set()
        await db.dispose()


async def test_parent_cancellation_does_not_interrupt_a_sibling_rollback():
    from app.evaluation import EvaluationCase, EvaluationRunner

    entered = asyncio.Barrier(3)
    finished = asyncio.Event()

    async def retrieve(case):
        await entered.wait()
        try:
            await asyncio.Event().wait()
        finally:
            if case.question_id == "slow":
                # One sibling propagates cancellation immediately. Its peer
                # must still be able to finish asynchronous driver cleanup.
                await asyncio.sleep(0.05)
                finished.set()

    async def unexpected(*args):
        pytest.fail("no case should reach chat")

    runner = EvaluationRunner(retrieve, unexpected, concurrency=2)
    cases = [EvaluationCase(question_id=name, question=name) for name in ("first", "slow")]
    async with asyncio.timeout(3):
        work = asyncio.create_task(runner.run(cases, run_name="cancel"))
        await entered.wait()
        await asyncio.sleep(0)
        work.cancel()
        with pytest.raises(asyncio.CancelledError):
            await work
    assert finished.is_set()


@pytest.mark.parametrize("wrapped", [False, True], ids=["asyncpg", "sqlalchemy"])
@pytest.mark.parametrize(
    ("error", "retry"),
    [
        ("CannotConnectNowError", True),
        ("TooManyConnectionsError", True),
        ("InvalidPasswordError", False),
        ("InvalidCatalogNameError", False),
    ],
)
async def test_heartbeat_postgres_startup_sqlstate(app, monkeypatch, error, retry, wrapped):
    """2.0 may expose raw driver errors during connect, 2.1 wraps them."""
    import asyncpg
    from sqlalchemy.exc import OperationalError

    from app.services.evaluation import EvaluationApplicationService

    # Check SQLSTATE classification with time left for one retry. A late
    # first wakeup is a separate outcome, even for a retryable error.
    elapsed = lease_clock(monkeypatch)
    times = []
    lost = EvaluationLeaseLostError("owner changed")
    attempts = []
    fault = getattr(asyncpg, error)()
    if wrapped:
        fault = OperationalError(None, None, fault)

    async def renew(self, run_id, token):
        times.append(elapsed())
        attempts.append((run_id, token))
        if len(attempts) == 1:
            raise fault
        raise lost

    monkeypatch.setattr(EvaluationApplicationService, "_renew_heartbeat", renew)
    async with app.state.database.session_factory() as session, asyncio.timeout(3):
        service = build_evaluation_service(session, app.state.settings, app.state.runtime)
        service.stale_after_seconds = 1
        with pytest.raises(EvaluationLeaseLostError if retry else type(fault)) as caught:
            await service._heartbeat(42, "holder")
        assert attempts == [(42, "holder")] * (2 if retry else 1)
        assert times == pytest.approx([1 / 3, 1 / 2] if retry else [1 / 3])
        if retry:
            assert caught.value is lost
        if not retry:
            assert caught.value is fault


@pytest.mark.parametrize("wrapped", [False, True], ids=["asyncpg", "sqlalchemy"])
@pytest.mark.parametrize("error", ["CannotConnectNowError", "TooManyConnectionsError"])
@pytest.mark.parametrize("wakeup", [0.91, 1.01])
async def test_heartbeat_startup_fault_cannot_extend_lease(
    app, monkeypatch, error, wrapped, wakeup
):
    import asyncpg
    from sqlalchemy.exc import OperationalError

    from app.services.evaluation import EvaluationApplicationService

    elapsed = lease_clock(monkeypatch, first_wakeup=wakeup)
    fault = getattr(asyncpg, error)()
    if wrapped:
        fault = OperationalError(None, None, fault)
    attempts = []

    async def renew(self, run_id, token):
        attempts.append((run_id, token, elapsed()))
        raise fault

    monkeypatch.setattr(EvaluationApplicationService, "_renew_heartbeat", renew)
    async with app.state.database.session_factory() as session, asyncio.timeout(3):
        service = build_evaluation_service(session, app.state.settings, app.state.runtime)
        service.stale_after_seconds = 1
        with pytest.raises(EvaluationLeaseLostError, match="deadline elapsed"):
            await service._heartbeat(42, "holder")
        assert attempts == ([(42, "holder", wakeup)] if wakeup < 1 else [])
        assert 1 <= elapsed() < 1.1


async def test_http_error_returns_session_before_response_finishes(app, client, auth_headers):
    pool = app.state.database.async_engine.pool
    assert (await client.get("/api/auth/me", headers=auth_headers)).status_code == 200
    assert pool.checkedout() == 0
    response = await client.post(
        "/api/auth/login", json={"username": "admin", "password": "incorrect"}
    )
    assert response.status_code == 401
    assert pool.checkedout() == 0


@pytest.mark.parametrize("failure", [ValueError, asyncio.CancelledError])
async def test_dependency_releases_connection_on_exceptional_exit(app, failure):
    from app.dependencies import get_db_session

    database = app.state.database
    pool = database.async_engine.pool
    with pytest.raises(failure):
        async with asynccontextmanager(get_db_session)(database) as session:
            await session.execute(text("SELECT 1"))
            assert pool.checkedout() == 1
            raise failure()
    # No sleep or GC. The request owns cleanup even if the event loop ends here.
    assert pool.checkedout() == 0
