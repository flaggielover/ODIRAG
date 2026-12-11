"""Final stabilization P1-01: the stale-run sweep must not overwrite a run it lost.

The sweep used to read the stale runs and then write ``interrupted`` through
the ORM, whose UPDATE matched the primary key only. A worker that claimed the
run, or finished it, between the read and the write was overwritten: its run
became ``interrupted`` (and resumable, so executed again) or a completed run
lost its status.

The race test needs PostgreSQL: the competitor holds the row lock of its
uncommitted write, the sweep is observed waiting on that lock, and only then
does the competitor commit. That fixes the interleaving without sleeps.
"""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text, update

from app.api.routes.evaluations import build_evaluation_service
from app.models import EvaluationRun

from .test_evaluation_execution_lease import _load, _queued_run
from .test_evaluation_reproducibility import _index_documents, _questions

_PG_ONLY = pytest.mark.skipif(
    not os.environ.get("ODIRAG_TEST_POSTGRES_URL"),
    reason="needs PostgreSQL row locks to fix the interleaving",
)


async def _set(app: FastAPI, run_id: int, **values: Any) -> None:
    async with app.state.database.session_factory() as session:
        await session.execute(
            update(EvaluationRun).where(EvaluationRun.id == run_id).values(**values)
        )
        await session.commit()


async def _wait_for_a_lock_wait(app: FastAPI) -> None:
    deadline = asyncio.get_running_loop().time() + 10.0
    while asyncio.get_running_loop().time() < deadline:
        async with app.state.database.session_factory() as session:
            waiting = (
                await session.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE datname = current_database() AND wait_event_type = 'Lock'"
                    )
                )
            ).scalar_one()
        if waiting:
            return
        await asyncio.sleep(0.02)
    raise AssertionError("the sweep never waited on the competitor's row lock")


@_PG_ONLY
@pytest.mark.parametrize(
    ("competitor_values", "expected_status", "expected_token"),
    [
        # A worker re-claimed the stale run (claim_run's write).
        ({"status": "running", "execution_token": "new-owner"}, "running", "new-owner"),
        # The original worker was only slow and finished the run.
        ({"status": "completed", "execution_token": "dead-worker"}, "completed", "dead-worker"),
    ],
    ids=["reclaimed", "completed"],
)
async def test_sweep_does_not_overwrite_a_run_changed_concurrently(
    app: FastAPI,
    client: httpx.AsyncClient,
    auth_headers: dict[str, str],
    competitor_values: dict[str, Any],
    expected_status: str,
    expected_token: str,
) -> None:
    questions = _questions(await _index_documents(app, client, auth_headers))
    run_id = await _queued_run(app, questions, "stale-sweep-race")
    now = datetime.now(UTC)
    await _set(
        app,
        run_id,
        status="running",
        execution_token="dead-worker",
        heartbeat_at=now - timedelta(hours=1),
    )
    factory = app.state.database.session_factory
    async with factory() as competitor, factory() as sweeper:
        # The competitor's write is in flight: it holds the row lock.
        await competitor.execute(
            update(EvaluationRun)
            .where(EvaluationRun.id == run_id)
            .values(heartbeat_at=datetime.now(UTC), **competitor_values)
        )
        service = build_evaluation_service(sweeper, app.state.settings, app.state.runtime)
        sweep = asyncio.create_task(
            service.mark_stale_runs_interrupted(stale_before=now - timedelta(minutes=15))
        )
        await _wait_for_a_lock_wait(app)
        assert not sweep.done()
        await competitor.commit()
        interrupted = await asyncio.wait_for(sweep, timeout=10)

    assert run_id not in interrupted
    stored = await _load(app, run_id)
    assert stored.status == expected_status
    assert stored.execution_token == expected_token


async def test_sweep_interrupts_only_stale_running_runs_and_returns_their_ids(
    app: FastAPI, client: httpx.AsyncClient, auth_headers: dict[str, str]
) -> None:
    questions = _questions(await _index_documents(app, client, auth_headers))
    now = datetime.now(UTC)
    stale = await _queued_run(app, questions, "sweep-stale")
    never_beat = await _queued_run(app, questions, "sweep-no-heartbeat")
    fresh = await _queued_run(app, questions, "sweep-fresh")
    finished = await _queued_run(app, questions, "sweep-finished")
    await _set(
        app,
        stale,
        status="running",
        execution_token="dead",
        heartbeat_at=now - timedelta(hours=1),
    )
    await _set(app, never_beat, status="running", execution_token="dead", heartbeat_at=None)
    await _set(app, fresh, status="running", execution_token="live", heartbeat_at=now)
    await _set(
        app,
        finished,
        status="completed",
        execution_token="done",
        heartbeat_at=now - timedelta(hours=1),
    )

    async with app.state.database.session_factory() as session:
        service = build_evaluation_service(session, app.state.settings, app.state.runtime)
        interrupted = await service.mark_stale_runs_interrupted(
            stale_before=now - timedelta(minutes=15)
        )

    assert sorted(interrupted) == sorted([stale, never_beat])
    for run_id in (stale, never_beat):
        stored = await _load(app, run_id)
        assert stored.status == "interrupted"
        assert stored.error_summary == "heartbeat lost; resumable"
        # No execution owns an interrupted run; the next claim issues a token.
        assert stored.execution_token is None
    assert (await _load(app, fresh)).status == "running"
    assert (await _load(app, fresh)).execution_token == "live"
    assert (await _load(app, finished)).status == "completed"
