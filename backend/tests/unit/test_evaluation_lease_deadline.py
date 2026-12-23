"""Renewal cleanup must not extend the time available to evaluation work."""

import asyncio
from unittest.mock import Mock

import pytest

from app.services.evaluation import EvaluationApplicationService, EvaluationLeaseLostError


@pytest.fixture
def service(tmp_path):
    return EvaluationApplicationService(
        Mock(),
        Mock(),
        artifact_root=tmp_path,
        embedding_model="local",
        rerank_model=None,
        default_retrieval_version="test",
        default_prompt_version="test",
        stale_after_seconds=1,
    )


async def test_late_answer_cannot_win_during_renewal_cleanup(service, monkeypatch):
    cleaning = asyncio.Event()
    work_stopped = asyncio.Event()
    release = asyncio.Event()
    drained = asyncio.Event()
    late = []

    async def renew(run_id, token):
        assert (run_id, token) == (7, "owner")
        try:
            await asyncio.Event().wait()
        finally:
            cleaning.set()
            await release.wait()
            drained.set()

    async def work():
        try:
            await cleaning.wait()
            late.append("accepted after lease expiry")
            return "late"
        finally:
            work_stopped.set()

    monkeypatch.setattr(service, "_renew_heartbeat", renew)
    async with asyncio.timeout(5):
        task = asyncio.create_task(service._run_with_heartbeat(7, "owner", work()))
        try:
            await cleaning.wait()
            await work_stopped.wait()
            before_release = task.done()
        finally:
            release.set()
        with pytest.raises(EvaluationLeaseLostError, match="deadline elapsed"):
            await task
        assert not before_release and drained.is_set()
        assert not late


async def test_work_timeout_is_not_a_heartbeat_error(service):
    error = TimeoutError("answer timed out")

    async def work():
        raise error

    with pytest.raises(TimeoutError) as caught:
        await service._run_with_heartbeat(7, "owner", work())
    assert caught.value is error


async def test_caller_cancel_drains_both_tasks(service, monkeypatch):
    entered = asyncio.Event()
    finished = set()

    async def block(name):
        try:
            await asyncio.Event().wait()
        finally:
            finished.add(name)

    async def renew(*args):
        entered.set()
        await block("renew")

    monkeypatch.setattr(service, "_renew_heartbeat", renew)
    async with asyncio.timeout(5):
        task = asyncio.create_task(service._run_with_heartbeat(7, "owner", block("work")))
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert finished == {"work", "renew"}


async def test_result_is_not_returned_if_cleanup_outlasts_lease(service, monkeypatch):
    renewing = asyncio.Event()
    drained = asyncio.Event()

    async def renew(*args):
        try:
            renewing.set()
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(service.stale_after_seconds)
            drained.set()

    async def work():
        await renewing.wait()
        return "result awaiting cleanup"

    monkeypatch.setattr(service, "_renew_heartbeat", renew)
    async with asyncio.timeout(5):
        with pytest.raises(EvaluationLeaseLostError, match="deadline elapsed"):
            await service._run_with_heartbeat(7, "owner", work())
    assert drained.is_set()
