"""Durable evaluation delivery, including the commit-to-publish crash window."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from celery import Celery
from sqlalchemy import select

from app.api.routes.evaluations import build_evaluation_service
from app.models import EvaluationRun, QueryTrace
from app.schemas.evaluation import EvaluationRunRequest
from app.services import evaluation_dispatch as dispatch
from app.services.evaluation import EvaluationNotClaimableError
from app.tasks import evaluation as tasks
from app.tasks.celery_app import celery_app

from .test_evaluation_execution_lease import _load, _queued_run
from .test_evaluation_reproducibility import _index_documents, _questions
from .test_evaluation_stale_sweep import _set

OPTIONS = {"concurrency": 2, "case_timeout_seconds": 30.0, "max_attempts": 1}


def service(app, session):
    return build_evaluation_service(session, app.state.settings, app.state.runtime)


async def expire(app, run_id):
    await _set(app, run_id, dispatch_after=datetime.now(UTC) - timedelta(minutes=1))


async def sweep(app):
    async with app.state.database.session_factory() as session:
        return await dispatch.recover_dispatches(session)


async def test_publish_outage(app, client, auth_headers, monkeypatch):
    questions = _questions(await _index_documents(app, client, auth_headers))
    attempts = []

    def unavailable(name, args, kwargs):
        attempts.append((name, args, kwargs))
        raise ConnectionRefusedError("broker unavailable")

    monkeypatch.setattr(celery_app, "send_task", unavailable)
    response = await client.post(
        "/api/evaluations/jobs",
        headers=auth_headers,
        json={"run_name": "outage", "questions": questions, **OPTIONS},
    )
    assert response.status_code == 202
    run_id = response.json()["id"]
    assert (await _load(app, run_id)).status == "queued"
    assert await sweep(app) == []
    await expire(app, run_id)
    assert sorted(await asyncio.gather(sweep(app), sweep(app))) == [[], [run_id]]
    assert attempts == [("odirag.evaluation.execute", [run_id], OPTIONS)] * 2

    # Manual resume supersedes a delayed delivery even when it carries valid old options.
    resumed = await client.post(
        f"/api/evaluations/{run_id}/resume", headers=auth_headers, json={"max_attempts": 1}
    )
    assert resumed.status_code == 202
    async with app.state.database.session_factory() as session:
        worker = service(app, session)
        with pytest.raises(EvaluationNotClaimableError):
            await worker.resume(run_id, generation=0)
        assert attempts[-1][2] == {
            "generation": 1,
            "concurrency": 1,
            "case_timeout_seconds": 120.0,
            "max_attempts": 1,
        }
        run = await worker.resume(run_id, generation=1)
        assert run.status == "completed"
        assert run.dispatch_after is None
        with pytest.raises(EvaluationNotClaimableError):
            await worker.resume(run_id, generation=1)
    assert await sweep(app) == []


async def abandoned_job(app, questions):
    # Same transaction as /jobs. Exit before even registering the publish callback.
    async with app.state.database.session_factory() as session:
        run = await service(app, session).create_run(
            EvaluationRunRequest.model_validate({"run_name": "abandoned", "questions": questions}),
            dispatch_options=OPTIONS,
        )
        return run.id


async def test_crash_then_stale_owner_recovery_excludes_inline_runs(
    app, client, auth_headers, monkeypatch
):
    questions = _questions(await _index_documents(app, client, auth_headers))
    inline = await _queued_run(app, questions, "inline")
    run_id = await abandoned_job(app, questions)
    sent = []
    monkeypatch.setattr(
        celery_app, "send_task", lambda name, args, kwargs: sent.append((args, kwargs))
    )
    await expire(app, run_id)
    assert await sweep(app) == [run_id]
    assert sent == [([run_id], OPTIONS)]
    # Worker dies after claim. The existing stale sweep releases it.
    old = datetime.now(UTC) - timedelta(hours=1)
    await _set(
        app, run_id, status="running", execution_token="dead", heartbeat_at=old, dispatch_after=old
    )
    assert await sweep(app) == []
    async with app.state.database.session_factory() as session:
        assert await service(app, session).mark_stale_runs_interrupted(
            stale_before=datetime.now(UTC)
        ) == [run_id]
    assert await sweep(app) == [run_id]
    assert sent == [([run_id], OPTIONS)] * 2
    assert (await _load(app, inline)).dispatch_after is None


@pytest.mark.skipif(
    not (os.getenv("ODIRAG_TEST_POSTGRES_URL") and os.getenv("ODIRAG_TEST_REDIS_URL")),
    reason="requires disposable PostgreSQL and Redis",
)
async def test_real_redis_redelivery_to_independent_workers(app, client, auth_headers, monkeypatch):
    questions = _questions(await _index_documents(app, client, auth_headers))
    run_id = await crash_after_commit(app, questions)
    monkeypatch.setattr(tasks, "get_settings", lambda: app.state.settings)
    queue = f"wp-eng-{uuid.uuid4().hex}"
    with Celery(
        "wp_eng", broker=os.environ["ODIRAG_TEST_REDIS_URL"], set_as_current=False
    ) as publisher:
        publisher.conf.task_default_queue = queue
        monkeypatch.setattr(dispatch, "celery_app", publisher)
        # Broker receives the task, but no worker has claimed it at the next sweep.
        for _ in range(2):
            await expire(app, run_id)
            assert await tasks._recover() == [run_id]
        with publisher.connection() as connection, connection.SimpleQueue(queue) as channel:
            messages = [channel.get(block=False) for _ in range(2)]
            try:
                for message in messages:
                    assert message.headers["task"] == "odirag.evaluation.execute"
                    assert message.payload[:2] == [[run_id], OPTIONS]
                outcomes = await asyncio.gather(*(run_worker(app, m.payload) for m in messages))
                assert sorted(r["status"] for r in outcomes) == [
                    "completed",
                    "skipped_not_claimable",
                ]
            finally:
                for message in messages:
                    message.ack()
                channel.queue.delete()
    async with app.state.database.session_factory() as session:
        assert len((await session.scalars(select(QueryTrace))).all()) == 2
        run = await session.get(EvaluationRun, run_id)
        assert run.completed_question_count == 2
        assert run.dispatch_after is None


async def child(app, program, payload):
    # Use real separate processes and pass the disposable DSN over stdin only.
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-c", program, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE
    )
    data = json.dumps([app.state.settings.model_dump_json(), payload]).encode()
    output, _ = await process.communicate(data)
    return process.returncode, output


async def crash_after_commit(app, questions):
    code, _ = await child(
        app,
        """
import asyncio, json, os, sys
from app.api.routes.evaluations import build_evaluation_service
from app.config import Settings
from app.database.session import DatabaseManager
from app.runtime import build_application_runtime
from app.schemas.evaluation import EvaluationRunRequest

raw, (questions, options) = json.load(sys.stdin)
settings = Settings.model_validate_json(raw)
async def submit():
    async with DatabaseManager(settings).session_factory() as session:
        service = build_evaluation_service(session, settings, build_application_runtime(settings))
        request = EvaluationRunRequest.model_validate(dict(run_name="crashed", questions=questions))
        await service.create_run(request, dispatch_options=options)
        os._exit(73)
asyncio.run(submit())
""",
        [questions, OPTIONS],
    )
    assert code == 73
    async with app.state.database.session_factory() as session:
        return (await session.scalars(select(EvaluationRun.id))).one()


async def run_worker(app, payload):
    code, output = await child(
        app,
        """
import json, sys
from app.config import Settings
from app.tasks import evaluation
raw, (args, kwargs, _) = json.load(sys.stdin)
evaluation.get_settings = lambda: Settings.model_validate_json(raw)
print(json.dumps(evaluation.execute_evaluation.run(*args, **kwargs)))
""",
        payload,
    )
    assert code == 0
    return json.loads(output.splitlines()[-1])


async def test_unconfirmed_external_work_requires_explicit_resume(
    app, client, auth_headers, monkeypatch
):
    from app.services.chat import ChatService
    from app.services.evaluation import EvaluationLeaseLostError

    questions = _questions(await _index_documents(app, client, auth_headers))
    run_id = await abandoned_job(app, questions)
    calls = []

    async def pause(*args, **kwargs):
        calls.append(1)
        assert (await _load(app, run_id)).dispatch_after is None
        await _set(app, run_id, status="interrupted", execution_token=None)
        raise ConnectionError("provider outcome unknown")

    monkeypatch.setattr(ChatService, "answer", pause)
    async with app.state.database.session_factory() as session:
        with pytest.raises(EvaluationLeaseLostError):
            await service(app, session).resume(run_id, generation=0)
    assert await sweep(app) == []
    async with app.state.database.session_factory() as session:
        with pytest.raises(EvaluationNotClaimableError):
            await service(app, session).resume(run_id, generation=0)
    assert calls == [1]


async def test_real_celery_connection_refusal_keeps_intent(app, client, auth_headers, monkeypatch):
    questions = _questions(await _index_documents(app, client, auth_headers))
    # Reserve an unlistened loopback port for the lifetime of the broker attempt.
    import socket

    with socket.socket() as port:
        port.bind(("127.0.0.1", 0))
        with Celery(
            "refused", broker=f"redis://127.0.0.1:{port.getsockname()[1]}/0", set_as_current=False
        ) as offline:
            offline.conf.update(
                task_publish_retry=False, broker_transport_options={"max_retries": 0}
            )
            monkeypatch.setattr(dispatch, "celery_app", offline)
            response = await client.post(
                "/api/evaluations/jobs",
                headers=auth_headers,
                json={"run_name": "real-outage", "questions": questions, **OPTIONS},
            )
            assert response.status_code == 202
            run_id = response.json()["id"]
            run = await _load(app, run_id)
            assert run.status == "queued" and run.dispatch_after is not None
            assert run.config_json["dispatch_options"] == OPTIONS


async def test_permanent_preflight_failure_does_not_loop(app, client, auth_headers, monkeypatch):
    questions = _questions(await _index_documents(app, client, auth_headers))
    run_id = await abandoned_job(app, questions)
    await _set(app, run_id, config_fingerprint="different")
    async with app.state.database.session_factory() as session:
        await dispatch.reject_invalid_dispatch(session, run_id, 1)
        assert (await _load(app, run_id)).status == "queued"
        await dispatch.reject_invalid_dispatch(session, run_id, 0)
    assert (await _load(app, run_id)).status == "failed"
    assert await sweep(app) == []
    async with app.state.database.session_factory() as session:
        assert not await service(app, session).repository.claim_run(
            run_id,
            token="late",
            claimable_statuses=("failed",),
            stale_before=datetime.now(UTC),
            generation=0,
        )


@pytest.mark.parametrize("completed", [0, 1])
async def test_cancel_at_safe_boundary_is_automatically_resumable(
    app, client, auth_headers, monkeypatch, completed
):
    from app.repositories.evaluation import EvaluationRepository
    from app.services.chat import ChatService

    questions = _questions(await _index_documents(app, client, auth_headers))
    opts = {**OPTIONS, "concurrency": 1}
    async with app.state.database.session_factory() as s:
        request = EvaluationRunRequest(run_name="safe", questions=questions)
        run_id = (await service(app, s).create_run(request, dispatch_options=opts)).id

    original = ChatService.answer
    calls = []

    async def count(self, question, **kwargs):
        calls.append(question)
        assert (await _load(app, run_id)).dispatch_after is None
        return await original(self, question, **kwargs)

    monkeypatch.setattr(ChatService, "answer", count)

    async def stop(*args, **kwargs):
        raise asyncio.CancelledError

    commit = EvaluationRepository.commit

    async def stop_after_checkpoint(self):
        await commit(self)
        if calls:
            raise asyncio.CancelledError

    async with app.state.database.session_factory() as session:
        with monkeypatch.context() as m:
            if completed:
                m.setattr(EvaluationRepository, "commit", stop_after_checkpoint)
            else:
                m.setattr(EvaluationRepository, "list_question_results", stop)
            with pytest.raises(asyncio.CancelledError):
                await service(app, session).resume(run_id, generation=0)
    row = await _load(app, run_id)
    assert row.status == "interrupted" and row.completed_question_count == completed
    assert row.dispatch_after is not None
    await expire(app, run_id)
    sent = []
    monkeypatch.setattr(
        celery_app, "send_task", lambda name, args, kwargs: sent.append((args, kwargs))
    )
    assert await sweep(app) == [run_id]
    assert sent == [([run_id], opts)]
    async with app.state.database.session_factory() as session:
        run = await service(app, session).resume(run_id, generation=0)
        assert run.completed_question_count == 2
    assert calls == [q["question"] for q in questions]


@pytest.mark.parametrize("silent", [False, True])
async def test_application_publisher_deadline_includes_redis_result_store(
    app, client, auth_headers, monkeypatch, silent
):
    import socket

    # Same class, broker transport options and result store as the application.
    # Do not disable retries on the test app.
    accepted = asyncio.Event()
    disconnected = asyncio.Event()

    async def stall(reader, writer):
        accepted.set()
        try:
            await reader.read()
        finally:
            writer.close()
            disconnected.set()

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        url = f"redis://127.0.0.1:{sock.getsockname()[1]}/0"
        server = await asyncio.start_server(stall, sock=sock) if silent else None
        try:
            with type(celery_app)(
                "probe", broker=url, backend=url, set_as_current=False
            ) as offline:
                offline.conf.update(
                    broker_transport_options=celery_app.conf.broker_transport_options
                )
                monkeypatch.setattr(dispatch, "celery_app", offline)
                questions = _questions(await _index_documents(app, client, auth_headers))
                async with asyncio.timeout(3):
                    response = await client.post(
                        "/api/evaluations/jobs",
                        headers=auth_headers,
                        json={"run_name": "blackhole", "questions": questions, **OPTIONS},
                    )
                    if silent:
                        await accepted.wait()
                        await disconnected.wait()
                assert response.status_code == 202
                row = await _load(app, response.json()["id"])
                assert row.status == "queued" and row.dispatch_after is not None
        finally:
            if server:
                server.close()
                await server.wait_closed()
