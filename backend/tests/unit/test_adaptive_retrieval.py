"""Adaptive retrieval: profiling, planning, fusion, diversity, sufficiency and budgets."""

from __future__ import annotations

from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any

import pytest

from app.retrieval.adaptive import (
    AdaptivePolicy,
    AdaptiveRetrievalConfig,
    EngineSearchBackend,
    FixedPolicy,
    QueryIntent,
    QueryProfiler,
    TermCoverageEstimator,
    decompose,
    gap_query,
    interleave,
    key_terms,
    keyword_form,
    mmr,
    query_variants,
    weighted_rrf,
)
from app.retrieval.models import RetrievalHit
from app.retrieval.rrf import reciprocal_rank_fusion


def _hit(chunk: str, document: str, content: str = "", source: str = "bm25") -> RetrievalHit:
    return RetrievalHit(chunk, document, content or chunk, document, "u", 1.0, source=source)


# --------------------------------------------------------------------------- #
# profiling and planning
# --------------------------------------------------------------------------- #
def test_profile_intents_identifiers_and_complexity() -> None:
    profiler = QueryProfiler()
    lookup = profiler.profile("补贴标准是多少？")
    assert lookup.primary is QueryIntent.FACT_LOOKUP and not lookup.is_complex
    comparison = profiler.profile("甲市和乙市的人才补贴标准有什么区别？")
    assert QueryIntent.COMPARISON in comparison.intents and comparison.is_complex
    multi = profiler.profile("办法何时施行？有效期多久？")
    assert multi.primary is QueryIntent.MULTI_PART and multi.question_count == 2
    assert profiler.profile("川财规〔2021〕8号还有效吗").identifiers == ("〔2021〕8号",)


def test_decomposition_keeps_original_and_splits_parts() -> None:
    profiler = QueryProfiler()
    comparison = "甲市和乙市的人才补贴标准有什么区别？"
    assert decompose(comparison, profiler.profile(comparison)) == [
        comparison,
        "甲市的人才补贴标准",
        "乙市的人才补贴标准",
    ]
    multi = "某某市技能培训补贴办法从哪天开始施行？能管多少年？"
    parts = decompose(multi, profiler.profile(multi))
    assert parts[0] == multi
    assert parts[2] == "某某市技能培训补贴办法能管多少年"  # elliptical follow-up gets the topic
    listed = "首次认定、重新认定的技术中心分别奖励多少？"
    assert decompose(listed, profiler.profile(listed))[1:] == [
        "首次认定的技术中心奖励多少",
        "重新认定的技术中心奖励多少",
    ]
    assert decompose("补贴标准是多少？", profiler.profile("补贴标准是多少？")) == [
        "补贴标准是多少？"
    ]
    assert len(decompose(multi, profiler.profile(multi), max_subqueries=1)) == 1


def test_variants_keywords_and_gap_query() -> None:
    assert keyword_form("请问申报补贴需要什么条件？") == "申报补贴需要 条件"
    assert query_variants("申报补贴需要什么条件？") == ["申报补贴需要 条件", "申报补助需要 条件"]
    assert query_variants("申报补贴需要什么条件？", max_variants=0) == []
    assert gap_query("补贴标准是多少", ["补贴", "贴标", "标准"]) == "补贴标准 补贴标准"
    assert gap_query("补贴标准", []) is None


# --------------------------------------------------------------------------- #
# fusion, diversity, assembly
# --------------------------------------------------------------------------- #
def test_weighted_rrf_matches_production_rrf_with_unit_weights() -> None:
    first = [_hit("a", "d1"), _hit("b", "d2"), _hit("c", "d3")]
    second = [_hit("c", "d3", source="vector"), _hit("a", "d1", source="vector")]
    expected = reciprocal_rank_fusion([first, second], rrf_k=60)
    actual = weighted_rrf([(first, 1.0), (second, 1.0)], rrf_k=60)
    assert [h.chunk_id for h in actual] == [h.chunk_id for h in expected]
    assert [h.score for h in actual] == pytest.approx([h.score for h in expected])
    boosted = weighted_rrf([(first, 0.1), (second, 3.0)])
    assert boosted[0].chunk_id == "c"
    with pytest.raises(ValueError):
        weighted_rrf([(first, -1.0)])


def test_mmr_caps_documents_and_demotes_duplicates() -> None:
    hits = [
        _hit("a1", "d1", "申报时间为每年三月"),
        _hit("a2", "d1", "申报时间为每年三月一日"),
        _hit("a3", "d1", "补贴标准五千元"),
        _hit("b1", "d2", "由区财政局负责拨付"),
    ]
    chosen = mmr(hits, k=3, diversity=0.5, max_per_document=2)
    assert [hit.chunk_id for hit in chosen] == ["a1", "a3", "b1"]
    assert [hit.chunk_id for hit in mmr(hits, k=2, diversity=0.0)] == ["a1", "a2"]


def test_interleave_gives_every_subquery_its_best_hit() -> None:
    merged = interleave([[_hit("a", "d1"), _hit("b", "d1")], [_hit("x", "d2")]], limit=3)
    assert [hit.chunk_id for hit in merged] == ["a", "x", "b"]
    assert [hit.rank for hit in merged] == [1, 2, 3]


def test_sufficiency_by_key_term_coverage() -> None:
    estimator = TermCoverageEstimator(threshold=0.6)
    assert "补贴" in key_terms("补贴标准是多少？")
    covered = estimator.estimate("补贴标准是多少", [_hit("a", "d", "每户补贴标准为五千元")])
    assert covered.sufficient and covered.score == 1.0
    missing = estimator.estimate("有效期多久", [_hit("a", "d", "每户补贴标准为五千元")])
    assert not missing.sufficient and "有效" in missing.missing
    with pytest.raises(ValueError):
        TermCoverageEstimator(threshold=0)


# --------------------------------------------------------------------------- #
# policies and budgets
# --------------------------------------------------------------------------- #
class FakeBackend:
    channel_roles: Mapping[str, str] = {"bm25": "lexical", "vector": "semantic"}

    def __init__(self, corpus: dict[str, str]) -> None:
        self.corpus = corpus
        self.calls: list[str] = []

    async def search(
        self, query: str, *, top_k: int, filters: dict[str, Any] | None = None
    ) -> dict[str, list[RetrievalHit]]:
        self.calls.append(query)
        scored = sorted(
            self.corpus.items(),
            key=lambda item: (-sum(ch in item[1] for ch in set(query)), item[0]),
        )
        hits = [_hit(f"{doc}#0", doc, text) for doc, text in scored[:top_k]]
        return {"bm25": hits, "vector": list(reversed(hits))}


CORPUS = {
    "d1": "某市人才公寓租期每次不超过三年",
    "d2": "某市安家补贴标准为每人十万元",
    "d3": "某市技能培训补贴每人一千元",
}


async def test_fixed_policy_is_one_call() -> None:
    backend = FakeBackend(CORPUS)
    result = await FixedPolicy(backend, top_k=2).retrieve("安家补贴标准")
    assert len(backend.calls) == 1 and len(result.hits) == 2 and result.sufficient is None


async def test_adaptive_defaults_off_equal_a_single_search() -> None:
    backend = FakeBackend(CORPUS)
    result = await AdaptivePolicy(backend).retrieve("安家补贴标准？租期多久？")
    assert backend.calls == ["安家补贴标准？租期多久？"]
    assert result.trace["rounds"] == 1 and result.trace["stop_reason"] == "single_round"


async def test_all_components_respect_call_budget_and_rounds() -> None:
    backend = FakeBackend(CORPUS)
    config = AdaptiveRetrievalConfig.all_enabled(max_backend_calls=3, max_rounds=5)
    result = await AdaptivePolicy(backend, config).retrieve(
        "安家补贴标准是多少？人才公寓租期多久？培训补贴多少？"
    )
    assert len(backend.calls) <= 3
    assert result.trace["backend_calls"] == len(backend.calls)
    assert any("skipped" in entry for entry in result.trace["searches"])
    assert {hit.document_id for hit in result.hits} >= {"d1", "d2"}


async def test_iterative_stops_without_new_evidence() -> None:
    backend = FakeBackend({"d1": "完全无关的内容"})
    config = AdaptiveRetrievalConfig(iterative=True, max_rounds=5, max_backend_calls=20)
    result = await AdaptivePolicy(backend, config).retrieve("安家补贴标准是多少")
    assert result.trace["stop_reason"] == "no_new_evidence"
    assert result.trace["rounds"] == 2 and result.sufficient is False


async def test_dynamic_top_k_and_weights() -> None:
    backend = FakeBackend(CORPUS)
    config = AdaptiveRetrievalConfig(dynamic_top_k=True, adaptive_weights=True)
    policy = AdaptivePolicy(backend, config)
    lookup = await policy.retrieve("补贴多少")
    assert lookup.trace["top_k"] == config.top_k_min
    identifier = await policy.retrieve("川财规〔2021〕8号的补贴标准")
    assert identifier.trace["weights"]["bm25"] > identifier.trace["weights"]["vector"]


def test_config_validation() -> None:
    with pytest.raises(ValueError):
        AdaptiveRetrievalConfig(top_k_min=6, base_top_k=5)
    with pytest.raises(ValueError):
        AdaptiveRetrievalConfig(max_rounds=0)
    assert not AdaptiveRetrievalConfig().iterative


async def test_engine_backend_returns_channels() -> None:
    calls: list[dict[str, Any]] = []

    class Engine:
        async def search(self, query: str, **kwargs: Any) -> SimpleNamespace:
            calls.append({"query": query, **kwargs})
            return SimpleNamespace(
                bm25_results=(_hit("a", "d1"),), vector_results=(_hit("b", "d2"),)
            )

    channels = await EngineSearchBackend(Engine()).search("q", top_k=500)
    assert set(channels) == {"bm25", "vector"} and calls[0]["top_k"] == 200
