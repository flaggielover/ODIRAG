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
