"""Review fix R8-01: budgets, timeouts and backend failures."""

from __future__ import annotations

import asyncio
import time
from typing import Any, ClassVar

import pytest

from app.retrieval.adaptive import (
    AdaptivePolicy,
    AdaptiveRetrievalConfig,
    FixedPolicy,
)
from app.retrieval.models import RetrievalHit

COMPOUND = "四川补贴从什么时候开始？另外，重庆申请需要什么材料？"


def _hit(index: int) -> RetrievalHit:
    return RetrievalHit(f"c{index}", f"d{index}", f"内容{index}", f"标题{index}", "u", 1.0)


class ScriptedBackend:
    """Each call follows the next step: a delay in seconds or an exception."""

    channel_roles: ClassVar[dict[str, str]] = {"bm25": "lexical"}

    def __init__(self, steps: list[float | BaseException]) -> None:
        self.steps = steps
        self.calls = 0
        self.cancelled = 0
        self.completed = 0

    async def search(
        self, query: str, *, top_k: int, filters: dict[str, Any] | None = None
    ) -> dict[str, list[RetrievalHit]]:
        step = self.steps[min(self.calls, len(self.steps) - 1)]
        self.calls += 1
        index = self.calls
        if isinstance(step, BaseException):
            raise step
        try:
            await asyncio.sleep(step)
        except asyncio.CancelledError:
            self.cancelled += 1
            raise
        self.completed += 1
        return {"bm25": [_hit(index)]}


class BlockingBackend:
    """Synchronous work inside ``async def``: cannot be preempted."""

    channel_roles: ClassVar[dict[str, str]] = {"bm25": "lexical"}

    async def search(
        self, query: str, *, top_k: int, filters: dict[str, Any] | None = None
    ) -> dict[str, list[RetrievalHit]]:
        time.sleep(0.15)  # noqa: ASYNC251 - deliberately blocks the event loop
        return {"bm25": [_hit(1)]}


def _config(**overrides: Any) -> AdaptiveRetrievalConfig:
    return AdaptiveRetrievalConfig.all_enabled(**overrides)


# --------------------------------------------------------------------------- #
# R8-01 budgets and failures
# --------------------------------------------------------------------------- #
async def test_first_call_timeout_returns_within_budget_and_degraded() -> None:
    backend = ScriptedBackend([5.0])
    started = time.perf_counter()
    result = await AdaptivePolicy(backend, _config(latency_budget_ms=80)).retrieve(COMPOUND)
    elapsed = time.perf_counter() - started
    assert elapsed < 1.0  # the 5 s call was cut at the remaining budget
    termination = result.trace["termination"]
    assert termination["reason"] == "call_timeout"
    assert termination["degraded"] and termination["timeouts"] == 1
    assert termination["retries"] == 0 and backend.calls == 1
    assert backend.cancelled == 1 and result.hits == ()
    assert result.trace["searches"][0]["error"] == "call_timeout"
    assert all("skipped" in entry for entry in result.trace["searches"][1:])


async def test_later_timeout_keeps_earlier_evidence() -> None:
    backend = ScriptedBackend([0.0, 0.0, 5.0])
    result = await AdaptivePolicy(backend, _config(latency_budget_ms=300)).retrieve(COMPOUND)
    termination = result.trace["termination"]
    assert termination["reason"] == "call_timeout" and termination["degraded"]
    assert termination["backend_calls"] == 3 and backend.completed == 2
    assert {hit.chunk_id for hit in result.hits} == {"c1", "c2"}
    assert termination["elapsed_ms"] < 1000


async def test_backend_error_keeps_partial_evidence_without_retry() -> None:
    backend = ScriptedBackend([0.0, RuntimeError("backend down")])
    result = await AdaptivePolicy(backend, _config()).retrieve(COMPOUND)
    termination = result.trace["termination"]
    assert termination["reason"] == "backend_error"
    assert termination["errors"] == ["RuntimeError"] and termination["degraded"]
    assert backend.calls == 2  # the failed call is not retried and stops further calls
    assert [hit.chunk_id for hit in result.hits] == ["c1"]
    assert result.trace["searches"][1]["error"] == "backend_error:RuntimeError"


async def test_error_tolerance_is_configurable_and_bounded() -> None:
    backend = ScriptedBackend([RuntimeError("flaky"), 0.0, RuntimeError("flaky"), 0.0])
    config = _config(max_backend_errors=2, max_backend_calls=8, max_rounds=1)
    result = await AdaptivePolicy(backend, config).retrieve(COMPOUND)
    termination = result.trace["termination"]
    assert termination["errors"] == ["RuntimeError", "RuntimeError"]
    assert termination["reason"] == "backend_error" and backend.calls == 3
    assert [hit.chunk_id for hit in result.hits] == ["c2"]


async def test_caller_cancellation_propagates_and_cancels_the_call() -> None:
    backend = ScriptedBackend([5.0])
    policy = AdaptivePolicy(backend, _config(latency_budget_ms=10_000))
    task = asyncio.create_task(policy.retrieve(COMPOUND))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert backend.cancelled == 1 and backend.completed == 0


async def test_blocking_backend_overrun_is_reported_not_hidden() -> None:
    config = AdaptiveRetrievalConfig(latency_budget_ms=50)
    result = await AdaptivePolicy(BlockingBackend(), config).retrieve("补贴标准")
    termination = result.trace["termination"]
    assert termination["timeout_enforcement"] == "cooperative"
    assert termination["budget_overrun_ms"] > 0 and termination["overrun_calls"] == 1
    assert termination["degraded"] and result.trace["searches"][0]["overrun"]


async def test_each_call_gets_only_the_remaining_budget() -> None:
    backend = ScriptedBackend([0.05, 0.05, 0.05, 0.05, 0.05, 0.05, 0.05, 0.05])
    result = await AdaptivePolicy(backend, _config(latency_budget_ms=2000)).retrieve(COMPOUND)
    timeouts = [entry["timeout_s"] for entry in result.trace["searches"] if "timeout_s" in entry]
    assert len(timeouts) >= 2 and timeouts == sorted(timeouts, reverse=True)
    assert timeouts[0] <= 2.0


async def test_healthy_run_is_not_degraded() -> None:
    backend = ScriptedBackend([0.0])
    config = AdaptiveRetrievalConfig()
    result = await AdaptivePolicy(backend, config).retrieve("补贴标准")
    termination = result.trace["termination"]
    assert termination["reason"] == "single_round" and not termination["degraded"]
    assert result.trace["pool"] == ["c1"] and result.trace["channel_candidates"] == 1


async def test_fixed_policy_has_the_same_failure_handling() -> None:
    timeout = await FixedPolicy(ScriptedBackend([5.0]), latency_budget_ms=50).retrieve("补贴")
    assert timeout.hits == () and timeout.trace["termination"]["reason"] == "call_timeout"
    error = await FixedPolicy(ScriptedBackend([RuntimeError("x")])).retrieve("补贴")
    assert error.trace["termination"]["reason"] == "backend_error"
    healthy = await FixedPolicy(ScriptedBackend([0.0])).retrieve("补贴")
    assert not healthy.trace["termination"]["degraded"] and len(healthy.hits) == 1
    with pytest.raises(ValueError):
        FixedPolicy(ScriptedBackend([0.0]), top_k=30, candidate_k=20)


def test_error_budget_validation() -> None:
    with pytest.raises(ValueError):
        AdaptiveRetrievalConfig(max_backend_errors=0)
