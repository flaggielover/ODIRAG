"""Budgeting a shadow trial must preserve the caller's retrieval constraints."""

import asyncio
from dataclasses import replace
from unittest.mock import Mock

import pytest

from app.retrieval import RetrievalEngine
from app.retrieval.shadow_evaluation import measure
from tests.unit.test_ada_shadow import QUERY, engine


class _RestrictedEngine(RetrievalEngine):
    async def search(self, *args, **kwargs):
        self.observations.append((self.config.bm25_top_k, self.config.vector_top_k, self.recorder))
        if self.unavailable:
            raise ConnectionError("cannot validate candidates")
        result = await super().search(*args, **kwargs)
        return replace(
            result, bm25_results=(), vector_results=(), fusion_results=(), final_results=()
        )


@pytest.mark.parametrize("unavailable", [False, True])
async def test_shadow_retains_search_constraints_concurrently(unavailable):
    source = await engine()
    recorder = Mock()
    restricted = _RestrictedEngine(
        bm25_index=source.bm25_index,
        embedding_provider=source.embedding_provider,
        vector_store=source.vector_store,
        rerank_provider=source.rerank_provider,
        recorder=recorder,
    )
    restricted.observations = []
    restricted.unavailable = unavailable
    original = restricted.config
    rows = await asyncio.gather(
        *(
            measure(restricted, QUERY, frozenset(["chunk-1"]), adaptive=adaptive, final_k=5)
            for adaptive in (False, True)
        )
    )
    for row in rows:
        assert row.reranked == 0 and row.candidates == 0
        if unavailable:
            assert row.degraded and row.complete is None and row.evidence_coverage is None
        else:
            assert row.complete is False and row.evidence_coverage == 0
    assert set(restricted.observations) == {(60, 60, None), (20, 20, None)}
    assert not recorder.mock_calls
    assert restricted.config is original and restricted.recorder is recorder
