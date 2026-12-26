"""A slow successful transaction must not consume the next sleep budget twice."""

import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.services import evaluation
from app.services.evaluation import EvaluationApplicationService, EvaluationLeaseLostError


@pytest.mark.parametrize(
    ("durations", "starts"),
    [
        ([0.0, 0.0], [10, 20, 30]),
        ([4, 7], [10, 20, 30]),
        ([14.4, 9.6], [10, 24.4, 34.4]),
        ([12, 12], [10, 22, 34]),
        ([14, OSError(), 3], [10, 24, 25, 35]),
        ([14, 16], [10, 24]),  # second acknowledgement lands at expiry
        ([20], [10]),  # even the first acknowledgement is too late
    ],
)
async def test_renewal_schedule(monkeypatch, tmp_path, durations, starts):
    service = EvaluationApplicationService(
        Mock(),
        Mock(),
        artifact_root=tmp_path,
        embedding_model="local",
        rerank_model=None,
        default_retrieval_version="test",
        default_prompt_version="test",
        stale_after_seconds=30,
    )
    now = 0.0
    calls = []

    async def advance(delay):
        nonlocal now
        assert delay >= 0
        now += delay
        await asyncio.sleep(0)

    async def renew(run_id, token):
        calls.append(now)
        if len(calls) > len(durations):
            raise EvaluationLeaseLostError("successor")
        cost = durations[len(calls) - 1]
        if isinstance(cost, Exception):
            raise cost
        await advance(cost)

    scheduler = SimpleNamespace(
        get_running_loop=lambda: SimpleNamespace(time=lambda: now),
        sleep=advance,
        timeout_at=lambda deadline: asyncio.timeout(deadline - now),
    )
    monkeypatch.setattr(evaluation, "asyncio", scheduler)
    monkeypatch.setattr(service, "_renew_heartbeat", renew)
    expected = "successor" if len(starts) > len(durations) else "deadline elapsed"
    with pytest.raises(EvaluationLeaseLostError, match=expected):
        await service._heartbeat(1, "owner")
    assert calls == pytest.approx(starts)
