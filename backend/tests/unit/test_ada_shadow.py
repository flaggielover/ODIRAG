import asyncio
from unittest.mock import AsyncMock

import pytest

from app.llm import AnswerResult
from app.rerank import DeterministicRerankProvider
from app.retrieval.shadow_evaluation import compare, measure
from tests.unit.test_chat_grounding import _service
from tests.unit.test_chat_trace_outcomes import QUERY


async def engine():
    service = await _service(AnswerResult(answer="测试", cited_chunk_ids=["chunk-1"]))
    item = service.retrieval_engine
    item.rerank_provider = DeterministicRerankProvider()
    return item


async def test_equal_channel_budget_and_no_primary_changes():
    source = await engine()
    before = await source.search(QUERY)
    original = source.config
    spy = AsyncMock(wraps=source.vector_store.search)
    source.vector_store.search = spy
    rows = await compare(source, QUERY, frozenset(["chunk-1"]))
    assert len(rows) == 6
    for row in rows:
        assert row.final_k in {5, 10, 15}
        assert row.candidates <= 120 and row.reranked <= 60
        assert row.calls <= 3
        assert row.complete and not row.degraded
    assert [c.args[1] for c in spy.await_args_list] == [
        60 if row.strategy == "fixed" else 20 for row in rows for _ in range(row.calls)
    ]
    assert source.config is original
    assert before.final_results == (await source.search(QUERY)).final_results


@pytest.mark.parametrize("mode", ["exception", "timeout", "cancel", "rank"])
async def test_failures_do_not_become_successful_samples(mode):
    source = await engine()

    async def fail(*args, **kwargs):
        if mode == "timeout":
            await asyncio.sleep(1)
        if mode == "cancel":
            raise asyncio.CancelledError
        raise RuntimeError("sensitive")

    if mode == "rank":
        source.rerank_provider.rerank = fail
    else:
        source.vector_store.search = fail

    async def run():
        return await measure(
            source,
            QUERY,
            frozenset(["chunk-1"]),
            adaptive=False,
            final_k=5,
            budget_ms=20 if mode == "timeout" else 400,
        )

    if mode == "cancel":
        with pytest.raises(asyncio.CancelledError):
            await run()
        return
    row = await run()
    assert row.degraded and row.complete is None and row.evidence_coverage is None
    assert "sensitive" not in str(row)
    assert row.calls == 1


@pytest.mark.parametrize("k,ms", [(0, 400), (5, 401), (15, 0)])
async def test_limits(k, ms):
    with pytest.raises(ValueError):
        await measure(
            await engine(),
            QUERY,
            frozenset(["x"]),
            adaptive=True,
            final_k=k,
            budget_ms=ms,
        )


@pytest.mark.parametrize("k", [5, 10, 15])
@pytest.mark.parametrize(
    "required, coverage", [({"chunk-1"}, 1.0), ({"missing"}, 0.0), ({"chunk-1", "missing"}, 0.5)]
)
async def test_budget_stop_preserves_observed_coverage(k, required, coverage):
    row = await measure(
        await engine(), QUERY + "渡运许可何时办理？", frozenset(required), adaptive=True, final_k=k
    )
    assert row.degraded and row.termination == "call_budget" and row.calls == 3
    assert row.evidence_coverage == coverage and row.complete is (coverage == 1.0)


async def test_budget_is_enforced_even_when_the_caller_or_provider_overruns(monkeypatch):
    from app.retrieval.shadow_evaluation import EngineSearchBackend, _BudgetedChannels

    backend = _BudgetedChannels(await engine(), 3)
    provider = AsyncMock(return_value={"vector": []})
    monkeypatch.setattr(EngineSearchBackend, "search", provider)
    for _ in range(3):
        await backend.search(QUERY, top_k=60)
    with pytest.raises(ValueError, match="exhausted"):
        await backend.search(QUERY, top_k=60)
    assert provider.await_count == 3
    provider.return_value = {"vector": [object()] * 21}
    with pytest.raises(ValueError, match="exceeded"):
        await _BudgetedChannels(await engine(), 3).search(QUERY, top_k=20)


@pytest.mark.parametrize(
    "mode", ["blocking", "cooperative", "disabled", "below_threshold", "second_call"]
)
async def test_reranking_and_partial_backend_failures(mode, monkeypatch):
    from dataclasses import replace
    from unittest.mock import Mock

    from app.retrieval import shadow_evaluation as shadow

    source = await engine()
    original = source.rerank_provider.rerank

    cancelled = asyncio.Event()

    async def wait(*args):
        try:
            await asyncio.sleep(1)
        except asyncio.CancelledError:
            cancelled.set()
            raise
        return await original(*args)

    timer = Mock(side_effect=[0, 0.41])
    if mode == "blocking":
        # The deadline expires between synchronous work and the next event-loop turn.
        monkeypatch.setattr(shadow, "perf_counter", timer)
    elif mode == "cooperative":
        source.rerank_provider.rerank = wait
    elif mode == "disabled":
        monkeypatch.setattr(source.rerank_provider, "model_name", "disabled")
    elif mode == "below_threshold":
        source.config = replace(source.config, score_threshold=1.0)
    else:
        search = source.vector_store.search

        async def fail_second(*args, **kwargs):
            if source.vector_store.search.await_count == 2:
                raise RuntimeError("unavailable")
            return await search(*args, **kwargs)

        source.vector_store.search = AsyncMock(side_effect=fail_second)
    spy = AsyncMock(wraps=source.rerank_provider.rerank)
    source.rerank_provider.rerank = spy
    row = await measure(
        source,
        QUERY + "渡运许可何时办理？",
        frozenset({"chunk-1"}),
        adaptive=mode == "second_call",
        final_k=5,
        budget_ms=100 if mode == "cooperative" else 400,
    )
    if mode == "below_threshold":
        assert not row.degraded and row.evidence_coverage == 0 and row.complete is False
        return
    assert row.degraded and row.evidence_coverage is None and row.complete is None
    if mode == "cooperative":
        assert cancelled.is_set()
    if mode in ("cooperative", "blocking"):
        assert row.termination == "timeout" and spy.await_count == 1
    else:
        spy.assert_not_awaited()
