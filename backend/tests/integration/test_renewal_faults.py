"""E03 / N6: PostgreSQL cancels a statement, not the caller's task."""

import asyncio
from types import SimpleNamespace

import asyncpg
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, OperationalError

from app.api.routes.evaluations import build_evaluation_service
from app.repositories.evaluation import EvaluationRepository
from app.services import evaluation
from app.services.chat import ChatService
from app.services.evaluation import EvaluationLeaseLostError

from .test_evaluation_execution_lease import _load, _queued_run
from .test_evaluation_reproducibility import _index_documents, _questions


@pytest.mark.parametrize("state", ["57014", "25006"])
async def test_one_pg_renewal_fault_does_not_cancel_long_case(
    app, client, auth_headers, monkeypatch, state
):
    if app.state.database.async_engine.dialect.name != "postgresql":
        pytest.skip("requires real PostgreSQL transactions")
    run_id = await _queued_run(
        app, _questions(await _index_documents(app, client, auth_headers)), "renewal"
    )
    original = EvaluationRepository.renew_lease
    answer = ChatService.answer
    started, recovered = asyncio.Event(), asyncio.Event()
    sessions, faults, calls = [], [], []

    async def inject(self, *args, **kwargs):
        if not started.is_set() or recovered.is_set():
            return await original(self, *args, **kwargs)
        sessions.append(self.session)
        if len(sessions) == 1:
            try:
                if state == "57014":
                    await self.session.execute(text("SET LOCAL statement_timeout = '20ms'"))
                    await self.session.execute(text("SELECT pg_sleep(1)"))
                else:
                    await self.session.execute(text("SET TRANSACTION READ ONLY"))
                    await original(self, *args, **kwargs)
            except DBAPIError as exc:
                faults.append(exc.orig.sqlstate)
                assert exc.orig.sqlstate == state
                raise
            pytest.fail("server did not inject the requested failure")
        ok = await original(self, *args, **kwargs)
        recovered.set()
        return ok

    async def wait_for_recovery(self, *args, **kwargs):
        calls.append(1)
        started.set()
        await recovered.wait()
        return await answer(self, *args, **kwargs)

    monkeypatch.setattr(EvaluationRepository, "renew_lease", inject)
    monkeypatch.setattr(ChatService, "answer", wait_for_recovery)
    async with app.state.database.session_factory() as session, asyncio.timeout(5):
        service = build_evaluation_service(session, app.state.settings, app.state.runtime)
        service.stale_after_seconds = 2
        await service.resume(run_id)
    run = await _load(app, run_id)
    assert faults == [state]
    assert len(sessions) == 2 and sessions[0] is not sessions[1]
    assert len(calls) == 2
    assert (run.status, run.completed_question_count, run.failed_question_count) == (
        "completed",
        2,
        0,
    )


def _lease_clock(monkeypatch, *, first_wakeup=None):
    """Advance only the heartbeat's clock. The outer real-time guard stays live."""
    now = 0.0

    async def advance(delay):
        nonlocal now
        if now == 0 and first_wakeup is not None:
            delay = max(delay, first_wakeup)
        now += delay
        await asyncio.sleep(0)

    # Rebase each remaining lease budget onto the real loop. A stuck checkout
    # still times out even if it never calls the simulated sleep again.
    clock = SimpleNamespace(time=lambda: now)
    scheduler = SimpleNamespace(
        get_running_loop=lambda: clock,
        sleep=advance,
        timeout_at=lambda deadline: asyncio.timeout(deadline - now),
    )
    monkeypatch.setattr(evaluation, "asyncio", scheduler)
    return clock.time


@pytest.mark.parametrize("wrapped", [False, True])
@pytest.mark.parametrize(
    ("fault", "transient"),
    [
        (asyncpg.QueryCanceledError, True),
        (asyncpg.IdleSessionTimeoutError, True),
        (asyncpg.ReadOnlySQLTransactionError, True),
        (asyncpg.InsufficientPrivilegeError, False),
        (asyncpg.PostgresSyntaxError, False),
    ],
)
async def test_persistent_renewal_fault_respects_original_deadline(
    app, monkeypatch, fault, transient, wrapped
):
    elapsed = _lease_clock(monkeypatch)
    attempts = []
    error = OperationalError(None, None, fault()) if wrapped else fault()

    async def fail(*args, **kwargs):
        attempts.append(elapsed())
        raise error

    monkeypatch.setattr(EvaluationRepository, "renew_lease", fail)
    async with app.state.database.session_factory() as session, asyncio.timeout(3):
        service = build_evaluation_service(session, app.state.settings, app.state.runtime)
        service.stale_after_seconds = 1
        with pytest.raises(EvaluationLeaseLostError if transient else type(error)):
            await service._heartbeat(12, "holder")
    assert 2 <= len(attempts) <= 5 if transient else len(attempts) == 1
    assert all(0 < when < 1 for when in attempts)
    if transient:
        assert 1 <= elapsed() < 1 + 1 / 6 + 1e-6


@pytest.mark.parametrize(("wakeup", "count"), [(0.91, 1), (1.01, 0)])
async def test_late_wakeup_never_borrows_from_next_lease(app, monkeypatch, wakeup, count):
    elapsed = _lease_clock(monkeypatch, first_wakeup=wakeup)
    attempts = []

    async def fail(*args, **kwargs):
        attempts.append(elapsed())
        raise asyncpg.QueryCanceledError()

    monkeypatch.setattr(EvaluationRepository, "renew_lease", fail)
    async with app.state.database.session_factory() as session, asyncio.timeout(3):
        service = build_evaluation_service(session, app.state.settings, app.state.runtime)
        service.stale_after_seconds = 1
        with pytest.raises(EvaluationLeaseLostError):
            await service._heartbeat(12, "holder")
    assert len(attempts) == count
    assert all(when < 1 for when in attempts)
    assert 1 <= elapsed() < 1.1


async def test_task_cancellation_still_stops_renewal(app, monkeypatch):
    entered = asyncio.Event()

    async def stall(*args, **kwargs):
        entered.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(EvaluationRepository, "renew_lease", stall)
    async with app.state.database.session_factory() as session, asyncio.timeout(3):
        service = build_evaluation_service(session, app.state.settings, app.state.runtime)
        service.stale_after_seconds = 1
        task = asyncio.create_task(service._heartbeat(12, "holder"))
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
