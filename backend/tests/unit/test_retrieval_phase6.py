from __future__ import annotations

import pytest

from app.bm25 import BM25Document, BM25Index
from app.embedding import DeterministicEmbeddingProvider
from app.providers import ProviderResponseError
from app.rerank import NoRerankProvider, RerankResult
from app.retrieval import (
    RetrievalConfig,
    RetrievalEngine,
    RetrievalMode,
    RetrievalQueryAnalyzer,
)
from app.retrieval.engine import RerankFailurePolicy
from app.vector_store import InMemoryVectorStore, VectorPoint


class InvalidRerankProvider:
    model_name = "invalid"

    async def rerank(self, query: str, documents: list[str], top_k: int) -> list[RerankResult]:
        del query, documents, top_k
        return [RerankResult(0, 0.8), RerankResult(0, 0.7)]


def test_query_analysis_infers_dates_and_canonical_region() -> None:
    analysis = RetrievalQueryAnalyzer().analyze(
        "Sichuan 2025之后的软件政策",
        {"document_type": "产业政策"},
    )
    assert analysis.inferred_filters == {
        "publish_date_gte": "2026-01-01",
        "region": "四川省",
    }
    assert analysis.applied_filters["document_type"] == "产业政策"
    with pytest.raises(ValueError, match="unsupported metadata filters"):
        RetrievalQueryAnalyzer().analyze("政策", {"unknown": "value"})


@pytest.mark.asyncio
async def test_all_retrieval_modes_emit_complete_trace() -> None:
    embedding = DeterministicEmbeddingProvider(dimensions=8)
    store = InMemoryVectorStore()
    content = "四川软件企业研发资金支持"
    await store.ensure_collection(8)
    await store.upsert(
        [
            VectorPoint(
                "chunk-1",
                await embedding.embed_query(content),
                "document-1",
                content,
                "软件政策",
                "https://example.gov/policy",
                {"region": "四川省", "publish_date": "2026-02-01"},
            )
        ]
    )
    bm25 = BM25Index()
    bm25.rebuild(
        [
            BM25Document(
                "chunk-1",
                "document-1",
                "软件政策",
                content,
                "https://example.gov/policy",
                {"region": "四川省", "publish_date": "2026-02-01"},
            )
        ]
    )
    engine = RetrievalEngine(
        bm25_index=bm25,
        embedding_provider=embedding,
        vector_store=store,
        rerank_provider=NoRerankProvider(),
        config=RetrievalConfig(final_top_k=3),
    )
    for mode in RetrievalMode:
        trace = await engine.search(
            content,
            mode=mode,
            filters={"publish_date_gte": "2026-01-01"},
        )
        assert trace.trace_id
        assert trace.final_results
        assert trace.timings_ms["total"] >= 0
        assert trace.analysis.applied_filters["region"] == "四川省"
        if mode is RetrievalMode.HYBRID_RERANK:
            assert trace.warnings == ("rerank_provider_disabled",)


@pytest.mark.asyncio
async def test_invalid_rerank_response_is_rejected() -> None:
    embedding = DeterministicEmbeddingProvider(dimensions=8)
    store = InMemoryVectorStore()
    content = "软件研发支持"
    await store.upsert(
        [
            VectorPoint(
                "chunk-1",
                await embedding.embed_query(content),
                "document-1",
                content,
                "政策",
                "https://example.gov/policy",
            )
        ]
    )
    bm25 = BM25Index()
    bm25.rebuild(
        [
            BM25Document(
                "chunk-1",
                "document-1",
                "政策",
                content,
                "https://example.gov/policy",
                {},
            )
        ]
    )
    engine = RetrievalEngine(
        bm25_index=bm25,
        embedding_provider=embedding,
        vector_store=store,
        rerank_provider=InvalidRerankProvider(),
        config=RetrievalConfig(rerank_failure_policy=RerankFailurePolicy.CLOSED),
    )
    with pytest.raises(ProviderResponseError, match="invalid_result_index"):
        await engine.search("软件研发", mode=RetrievalMode.HYBRID_RERANK)


@pytest.mark.parametrize(
    ("boundary", "expected"),
    [
        ("2024年之后发布的", {"publish_date_gte": "2025-01-01"}),
        ("2024 年 以后 发布的", {"publish_date_gte": "2025-01-01"}),
        ("2024年之前发布的", {"publish_date_lte": "2023-12-31"}),
        ("2024 年 以前 发布的", {"publish_date_lte": "2023-12-31"}),
        ("2024年以后施行的", {}),
        ("2024年之前申请的", {}),
        ("2024年以后发布会的", {}),
        ("2024年6月之后发布的", {}),
        ("12024年以后发布的", {}),
        ("2024年以来发布的", {}),
    ],
)
def test_publication_boundary_preserves_query_and_explicit_filters(boundary, expected):
    query = f"四川{boundary}渔船补助政策"
    supplied = {"publish_date_gte": "2020-06-01"}
    analysis = RetrievalQueryAnalyzer().analyze(query, supplied)
    assert analysis.original_query == analysis.normalized_query == query
    assert analysis.inferred_filters == {"region": "四川省", **expected}
    assert analysis.applied_filters == {**analysis.inferred_filters, **supplied}
    assert supplied == {"publish_date_gte": "2020-06-01"}


@pytest.mark.asyncio
async def test_publication_window_filters_both_channels_before_fusion() -> None:
    embedding = DeterministicEmbeddingProvider(dimensions=8)
    store = InMemoryVectorStore()
    await store.ensure_collection(8)
    bm25 = BM25Index()
    docs = []
    points = []
    text = "渔船更新补助政策"
    url = "https://example.gov/policy"
    for key, published in [
        ("old", "2024-12-31"),
        ("start", "2025-01-01"),
        ("end", "2025-12-31"),
        ("new", "2026-01-01"),
        ("unknown", None),
    ]:
        metadata = {"publish_date": published}
        docs.append(BM25Document(key, key, text, text, url, metadata))
        vector = await embedding.embed_query(text)
        points.append(VectorPoint(key, vector, key, text, text, url, metadata))
    bm25.rebuild(docs)
    await store.upsert(points)
    engine = RetrievalEngine(
        bm25_index=bm25,
        embedding_provider=embedding,
        vector_store=store,
        rerank_provider=NoRerankProvider(),
    )
    trace = await engine.search(
        f"2024年以后发布的{text}，限2026年之前发布的文件", mode=RetrievalMode.HYBRID
    )
    for hits in (trace.bm25_results, trace.vector_results, trace.final_results):
        assert {hit.chunk_id for hit in hits} == {"start", "end"}
