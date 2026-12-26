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


def test_title_identity_counts_documents_not_chunks_and_reloads(tmp_path):
    index = BM25Index()
    url = "https://example.gov"
    subject = "渔船更新补助办法"
    docs = [
        BM25Document(key, "doc", "甲市" + subject, "正文", url, {}) for key in ("part1", "part2")
    ]
    query = f"2024年之前发布的{subject}每艘补助标准是多少？"
    index.rebuild(docs)
    assert index.mentions_title(query)
    docs.append(BM25Document("part3", "other", "乙市" + subject, "正文", url, {}))
    index.rebuild(docs)
    snapshot = tmp_path / "multi-city.json"
    index.save(snapshot)
    for candidate in (index, BM25Index.load(snapshot)):
        assert not candidate.mentions_title(query)
        assert candidate.mentions_title(query.replace(subject, "甲市" + subject))
        assert RetrievalQueryAnalyzer(candidate.mentions_title).analyze(query).applied_filters == {
            "publish_date_lte": "2023-12-31"
        }


@pytest.mark.asyncio
async def test_scoped_notices_respect_channel_filters_and_budget(tmp_path):
    from copy import deepcopy
    from dataclasses import asdict

    from qdrant_client import QdrantClient, models

    from app.vector_store.store import _qdrant_filter

    embedding = DeterministicEmbeddingProvider(dimensions=8)
    index = BM25Index()
    store = InMemoryVectorStore()
    records = [
        ("a", "甲市渔船更新补助办法", "每艘5万元", "2022-06-01", "one"),
        ("b", "乙市渔船更新补助办法", "每艘6万元", "2024-06-01", "one"),
        ("c", "关于修改《甲市渔船更新补助办法》的通知", "每艘7万元", "2025-01-01", "one"),
        ("d", "其他通知", "《乙市渔船更新补助办法》每艘8万元", "2025-01-02", "one"),
        ("e", "其他通知", "《甲市渔船更新补助办法》每艘9万元", "2025-01-03", "two"),
    ]
    docs, points, qdrant_points = [], [], []
    for i, (key, title, body, published, city) in enumerate(records):
        metadata = {"city": city, "publish_date": published}
        vector = await embedding.embed_query(body)
        url = f"https://example.gov/{key}"
        docs.append(BM25Document(key, key, title, body, url, metadata))
        points.append(VectorPoint(key, vector, key, body, title, url, metadata))
        qdrant_points.append(
            models.PointStruct(id=i, vector=vector, payload={"document_id": key, **metadata})
        )
    index.rebuild(docs)
    snapshot = tmp_path / "titles.json"
    index.save(snapshot)
    await store.upsert(points)
    engine = RetrievalEngine(
        bm25_index=BM25Index.load(snapshot),
        embedding_provider=embedding,
        vector_store=store,
        rerank_provider=NoRerankProvider(),
        config=RetrievalConfig(bm25_top_k=2, vector_top_k=2, rerank_top_k=2, final_top_k=2),
    )
    query = "2024以前发布的渔船更新补助办法中，每艘标准是多少？"
    trace = await engine.search(query, filters={"city": "one"})
    for hits in (trace.bm25_results, trace.vector_results, trace.final_results):
        assert {h.document_id for h in hits} == {"a", "c"}
    assert trace.rerank_metadata["candidate_count"] == 2
    assert trace.filters == {"city": "one"}
    # This scope includes a different city prior to explicit metadata filtering.
    # Never persist those IDs, even when the publication window is active.
    assert trace.analysis.channel_filters()["_publication_ids"] == {"a", "c", "e"}
    assert deepcopy(trace.analysis).channel_filters() == trace.analysis.channel_filters()
    assert asdict(trace.analysis) == {
        "original_query": query,
        "normalized_query": query,
        "terms": trace.analysis.terms,
        "inferred_filters": {},
        "applied_filters": {"city": "one"},
    }
    with pytest.raises(ValueError, match="unsupported metadata"):
        await engine.search(query, filters={"_publication_ids": ["b"]})
    explicit = {"publish_date_lte": "2023-12-31"}
    narrow = await engine.search(query, filters=explicit)
    for hits in (narrow.bm25_results, narrow.vector_results):
        assert {h.document_id for h in hits} == {"a"}

    # Execute the same predicate against the real Qdrant local engine, offline.
    client = QdrantClient(":memory:")
    try:
        client.create_collection(
            "test", vectors_config=models.VectorParams(size=8, distance=models.Distance.COSINE)
        )
        client.upsert("test", qdrant_points)
        predicate = _qdrant_filter(models, trace.analysis.channel_filters())
        page, _ = client.scroll("test", scroll_filter=predicate)
        assert {hit.payload["document_id"] for hit in page} == {"a", "c"}
    finally:
        client.close()


@pytest.mark.parametrize("reverse", [False, True])
def test_heading_conflict_preserves_notice_only_and_never_grants_a_number(reverse):
    from app.bm25.publication import PublicationIndex, PublicationScope

    topic = "兰溪市育苗大棚改造补贴办法"
    own, other = "兰农规〔2022〕8号", "河农规〔2022〕8号"
    records = [
        ("a", topic, "补贴标准为4800元。", own),
        ("bad", f"《{topic}》（{other}）", f"现将{own}的补贴标准调整为7800元。", own),
        ("n", "关于调整有关事项的通知", f"现将{own}的标准修改为7500元。", None),
        ("other", "河塘市育苗大棚改造补贴办法", "补贴标准为6000元。", other),
    ]
    docs = [
        BM25Document(
            key,
            key,
            title,
            body,
            f"https://example.gov/{key}",
            {"document_number": number, "publish_date": "2022-06-01"},
        )
        for key, title, body, number in records
    ]
    index = PublicationIndex(docs[::-1] if reverse else docs)
    bounds = {"publish_date_lte": "2023-12-31"}
    selected = index.scope(f"2024年以前发布的《{topic}》（{own}）何时施行？", bounds)
    assert selected == PublicationScope(frozenset({"a"}), frozenset({"bad", "n"}))
    assert index.scope(
        f"2024年以前发布的《{topic}》（{other}）何时施行？", bounds
    ) == PublicationScope(frozenset())
    # Action-stripped mention lookup is strictly one-way, never a second owner.
    assert index.scope(f"2024年以前发布的现将{own}何时施行？", bounds) == PublicationScope(
        frozenset()
    )


@pytest.mark.parametrize("bound", ["2023年以后", "2023之后"])
@pytest.mark.parametrize("reverse", [False, True])
def test_numbered_issues_require_a_topic_request_and_matching_article(bound, reverse):
    name = "社区养老补助政策解读"
    data = [
        ("old", name, "2021-01-01"),
        ("new", f"甲市{name}（三）", "2024-01-01"),
        ("earlier", f"乙区{name}（二）", "2023-12-31"),
        ("undated", f"丙县{name}（四）", ""),
        ("malformed", f"丁区{name}（五)", "2024-02-01"),
        ("other", "甲市低保补助政策解读（三）", "2024-01-01"),
        ("reference", "关于学习有关政策的通知", "2024-01-01"),
    ]
    docs = [
        BM25Document(key, key, title, name, "", {"publish_date": when}) for key, title, when in data
    ]
    index = BM25Index()
    index.rebuild(docs[::-1] if reverse else docs)
    analyzer = RetrievalQueryAnalyzer(index.mentions_title, index.publication_scope)
    for topic in (name, "各地" + name):
        applied = analyzer.analyze(f"{bound}发布的{topic}有哪些？").channel_filters()
        assert applied == {"_publication_ids": {"new"}, "publish_date_gte": "2024-01-01"}
    for phrase in (
        f"《{name}》有哪些",
        f"{name}（七）有哪些",
        f"{name}第7号有哪些",
        f"{name}甲农发〔2021〕5号有哪些",
        f"{name}申请对象是谁",
        f"{name}有哪些延期通知",
        f"乙区{name}有哪些",
        f"乙区{name}（二）有哪些",
        f"丙县{name}（四）有哪些",
        f"按乙区列出{name}",
        f"《{name}》清单",
    ):
        applied = analyzer.analyze(f"{bound}发布的{phrase}？").channel_filters()
        assert applied["_publication_ids"] == set(), phrase


@pytest.mark.parametrize("when", ["", "2022-01-01"])
def test_numbered_issues_do_not_supply_a_missing_or_inconsistent_publication(when):
    name = "市场摊位补助政策解读"
    title = f"{name}（甲市规〔2022〕3号）" if when else name
    metadata = {"publish_date": when, "document_number": "甲市规〔2022〕5号"}
    idx = BM25Index()
    idx.rebuild(
        [
            BM25Document("a", "a", title, name, "", metadata),
            BM25Document("b", "b", f"甲市{name}（三）", name, "", {"publish_date": "2024-02-01"}),
        ]
    )
    analyzer = RetrievalQueryAnalyzer(idx.mentions_title, idx.publication_scope)
    query = f"2023以后发布的{name}有哪些？"
    assert analyzer.analyze(query).channel_filters()["_publication_ids"] == set()


def test_year_scope_never_conflates_leading_zero_or_neighboring_issuer():
    topic = "生态林管护补助办法"
    records = [
        ("a", "兰林规〔2022〕7号"),
        ("z", "兰林规〔2022〕07号"),
        ("b", "河林规〔2022〕7号"),
    ]
    docs = []
    for k, n in records:
        docs.extend(
            [
                BM25Document(
                    k, k, topic, "原件", "", {"publish_date": "2022-06-01", "document_number": n}
                ),
                BM25Document(
                    "n" + k,
                    "n" + k,
                    "调整通知",
                    f"《{topic}》（{n}）延期实施。",
                    "",
                    {"publish_date": "2025-05-01"},
                ),
            ]
        )
    for order in (docs, docs[::-1]):
        idx = BM25Index()
        idx.rebuild(order)
        analyzer = RetrievalQueryAnalyzer(idx.mentions_title, idx.publication_scope)
        for k, n in records:
            q = f"2024年以前发布的《{topic}》（{n}）"
            assert analyzer.analyze(q + "何时执行？").channel_filters()["_publication_ids"] == {
                k,
                "n" + k,
            }
            assert analyzer.analyze(q + "有哪些？").channel_filters()["_publication_ids"] == {k}


def test_catalogue_qualifiers_do_not_hide_separate_field_requests():
    topic = "生态林管护补助办法"
    idx = BM25Index()
    idx.rebuild(
        [
            BM25Document("a", "a", topic, "原件", "", {"publish_date": "2022-06-01"}),
            BM25Document(
                "n", "n", "调整通知", f"《{topic}》延期实施。", "", {"publish_date": "2025-05-01"}
            ),
        ]
    )
    analyzer = RetrievalQueryAnalyzer(idx.mentions_title, idx.publication_scope)
    prefix = f"2024年以前发布的《{topic}》"
    for q in ("有哪些？附链接", "清单，注明发布机关", "有哪些，请列明发布日期。"):
        assert analyzer.analyze(prefix + q).channel_filters()["_publication_ids"] == {"a"}
    for q in (
        "清单，何时执行？",
        "列出申报期限",
        "有哪些？每份从什么时候开始适用？",
        "请列出每户补助标准及来源。",
        "清单，申请什么时候截止？",
    ):
        assert analyzer.analyze(prefix + q).channel_filters()["_publication_ids"] == {"a", "n"}


def test_two_publication_bounds_select_originals_without_suppressing_revision_evidence():
    title = "生态林管护补助办法"
    idx = BM25Index()
    documents = [
        BM25Document(k, k, name, text, "", {"publish_date": when})
        for k, name, text, when in (
            ("a", title, "原文", "2022-01-01"),
            ("b", title, "原文", "2023-12-31"),
            ("c", title, "原文", "2024-01-01"),
            ("n", "补助变更", f"《{title}》补助标准调整。", "2025-02-01"),
        )
    ]
    idx.rebuild(documents)
    analyzer = RetrievalQueryAnalyzer(idx.mentions_title, idx.publication_scope)
    query = f"2021年以后发布的《{title}》，限2024年以前发布的文件"
    for suffix in ("", "有哪些？", "清单，请提供来源。"):
        listing = analyzer.analyze(query + suffix)
        assert listing.channel_filters()["_publication_ids"] == {"a", "b"}
        assert not listing.can_cite("n")
    for suffix in ("每户补助标准是多少？", "列出申请截止日期。", "何时执行？"):
        question = query + "，" + suffix
        analysis = analyzer.analyze(question)
        assert analysis.channel_filters() == {"_publication_ids": {"a", "b", "n"}}
        assert analysis.can_cite("a") and analysis.can_cite("b")
        assert not analysis.can_cite("n") and not analysis.can_cite("c")
        explicit = {"publish_date_lte": "2022-12-31", "city": "兰津市"}
        limited = analyzer.analyze(question, explicit)
        assert limited.applied_filters == explicit
        assert limited.channel_filters() == {**explicit, "_publication_ids": {"a", "n"}}
