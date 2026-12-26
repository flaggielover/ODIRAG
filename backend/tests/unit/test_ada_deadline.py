"""An offline comparison has one budget from query analysis through reranking."""

import asyncio
import gc
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.retrieval import shadow_evaluation as shadow
from tests.unit.test_ada_shadow import QUERY, engine


def block_loop(seconds=0.04):
    # Model a synchronous CPU stage. An async sleep would allow cancellation
    # before the late result reaches the next stage.
    time.sleep(seconds)


def sample(source, adaptive, budget_ms=400):
    return shadow.measure(
        source, QUERY, frozenset({"chunk-1"}), adaptive=adaptive, final_k=5, budget_ms=budget_ms
    )


def assert_unscored(row, reason):
    assert row.degraded and row.termination == reason
    assert row.complete is None and row.evidence_coverage is None
    assert row.reranked == row.context_chars == 0
    assert row.rerank_cost is None


@pytest.mark.parametrize("adaptive", [False, True])
async def test_analysis_overrun_stops_before_retrieval(adaptive):
    source = await engine()
    analyze = source.analyzer.analyze
    first = True

    def slow(*args):
        nonlocal first
        if first:
            first = False
            block_loop()
        return analyze(*args)

    source.analyzer = Mock(analyze=slow)
    source.vector_store.search = AsyncMock(wraps=source.vector_store.search)
    row = await sample(source, adaptive, 20)
    assert_unscored(row, "timeout")
    assert row.latency_ms >= 20
    assert row.calls == row.candidates == 0
    source.vector_store.search.assert_not_awaited()


@pytest.mark.parametrize("adaptive", [False, True])
async def test_late_candidates_never_enter_reranker(monkeypatch, adaptive):
    source = await engine()
    result = await source.search(QUERY)
    assert result.final_results
    provider = AsyncMock(wraps=source.rerank_provider.rerank)
    source.rerank_provider.rerank = provider

    async def blocked(*args, **kwargs):
        block_loop()
        return Mock(
            hits=result.final_results,
            trace={
                "termination": dict(
                    reason="ok", degraded=False, errors=0, timeouts=0, overrun_calls=0
                )
            },
        )

    monkeypatch.setattr(
        shadow, "_policy", lambda *args: SimpleNamespace(name="mock", retrieve=blocked)
    )
    row = await sample(source, adaptive, 20)
    assert_unscored(row, "timeout")
    provider.assert_not_awaited()


async def test_analysis_failure_does_not_abort_another_trial():
    # Reclaim cycles left by earlier tests before constructing either trial.
    # Collections during measure() still count against the real deadline.
    gc.collect()
    bad, good = await engine(), await engine()
    bad.analyzer = Mock()
    bad.analyzer.analyze.side_effect = RuntimeError("sensitive")
    failed, passed = await asyncio.gather(sample(bad, False), sample(good, True))
    assert_unscored(failed, "exception")
    assert failed.calls == 0 and "sensitive" not in str(failed)
    assert passed.complete and passed.evidence_coverage == 1
    bad.analyzer.analyze.side_effect = asyncio.CancelledError
    with pytest.raises(asyncio.CancelledError):
        await sample(bad, True)


async def test_second_response_overrun_is_not_scored(monkeypatch):
    source = await engine()
    rerank = AsyncMock(wraps=source.rerank_provider.rerank)
    source.rerank_provider.rerank = rerank
    search = shadow._BudgetedChannels.search

    async def delayed(self, *args, **kwargs):
        results = await search(self, *args, **kwargs)
        if self.calls == 2:
            # A synchronous stall after retrieval can delay cancellation.
            block_loop(0.425)
        return results

    monkeypatch.setattr(shadow._BudgetedChannels, "search", delayed)
    row = await sample(source, True)
    assert_unscored(row, "timeout")
    assert row.latency_ms >= 400
    assert row.calls == 2 and row.candidates > 0
    rerank.assert_not_awaited()


async def test_channel_checks_expiry_at_dispatch(monkeypatch):
    channels = shadow._BudgetedChannels(await engine(), 3, asyncio.get_running_loop().time())
    search = AsyncMock()
    monkeypatch.setattr(shadow.EngineSearchBackend, "search", search)
    with pytest.raises(TimeoutError):
        await channels.search(QUERY, top_k=5)
    assert channels.calls == 0
    search.assert_not_awaited()
