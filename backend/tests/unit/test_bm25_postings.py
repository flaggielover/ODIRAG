"""BM25Index.search must return exactly what the previous full-scan
implementation returned: rank_bm25's get_scores over every document, kept
only where a query token occurs, filtered, sorted by (-score, chunk_id) and
min-max normalised. The oracle below is that implementation, verbatim."""

from __future__ import annotations

import random
from typing import Any

import pytest
from rank_bm25 import BM25Okapi

from app.bm25 import BM25Document, BM25Index
from app.bm25.index import _matches, _tokenize


def _oracle(
    documents: list[BM25Document], query: str, top_k: int, filters: dict[str, Any] | None
) -> list[tuple[str, float, int]]:
    tokenized = [_tokenize(f"{document.title} {document.content}") for document in documents]
    if not tokenized or top_k <= 0:
        return []
    engine = BM25Okapi(tokenized)
    query_tokens = _tokenize(query)
    query_token_set = set(query_tokens)
    scores = engine.get_scores(query_tokens)
    candidates = [
        (float(score), document)
        for index, (score, document) in enumerate(zip(scores, documents, strict=True))
        if query_token_set.intersection(tokenized[index])
        and _matches(document.metadata, filters or {})
    ]
    candidates.sort(key=lambda item: (-item[0], item[1].chunk_id))
    values = [score for score, _document in candidates]
    if values:
        low, high = min(values), max(values)
        normalized = [1.0 if high == low else (value - low) / (high - low) for value in values]
    else:
        normalized = []
    return [
        (document.chunk_id, normalized[rank - 1], rank)
        for rank, (_score, document) in enumerate(candidates[:top_k], start=1)
    ]


def _actual(
    documents: list[BM25Document], query: str, top_k: int, filters: dict[str, Any] | None
) -> list[tuple[str, float, int]]:
    index = BM25Index()
    index.rebuild(documents)
    return [(hit.chunk_id, hit.score, hit.rank) for hit in index.search(query, top_k, filters)]


_VOCABULARY = [*"政策补贴申请条件材料办理流程时间地点社保公积金", "rag", "pdf", "2024", "a1"]


def _random_corpus(rng: random.Random, size: int) -> list[BM25Document]:
    documents = []
    for index in range(size):
        # Few distinct tokens so many share a score (tie-breaking) and some
        # occur in most documents (negative IDF, rank_bm25's epsilon floor).
        tokens = rng.choices(_VOCABULARY[: rng.randint(3, len(_VOCABULARY))], k=rng.randint(0, 30))
        content = "".join(token if len(token) == 1 else f" {token} " for token in tokens)
        documents.append(
            BM25Document(
                chunk_id=f"c{rng.randrange(10_000):05d}-{index}",
                document_id=f"d{index % 7}",
                title=rng.choice(["", "通知", "Notice 2024"]),
                content=content,
                source_url="https://example.invalid/",
                metadata={
                    "region": rng.choice(["全国", "四川", "成都"]),
                    "year": rng.choice([2022, 2023, 2024, None]),
                },
            )
        )
    return documents


@pytest.mark.parametrize("seed", range(40))
def test_postings_search_is_identical_to_full_scan(seed: int) -> None:
    rng = random.Random(seed)
    documents = _random_corpus(rng, rng.randint(1, 60))
    filter_options: list[dict[str, Any] | None] = [
        None,
        {},
        {"region": "四川"},
        {"year_gte": 2023},
        {"year_lte": 2023, "region": "全国"},
        {"region": "不存在"},
    ]
    for _ in range(12):
        query_tokens = rng.choices([*_VOCABULARY, "未知", "zzz"], k=rng.randint(0, 8))
        query = " ".join(query_tokens)  # duplicates and unknown tokens included
        top_k = rng.choice([1, 3, 5, 20, 200])
        filters = rng.choice(filter_options)
        assert _actual(documents, query, top_k, filters) == _oracle(
            documents, query, top_k, filters
        )


def test_identical_documents_tie_break_on_chunk_id() -> None:
    documents = [
        BM25Document(chunk_id, "d", "", "补贴申请", "https://example.invalid/", {})
        for chunk_id in ("c-3", "c-1", "c-2")
    ]
    assert [item[0] for item in _actual(documents, "补贴", 3, None)] == ["c-1", "c-2", "c-3"]
    assert _actual(documents, "补贴", 3, None) == _oracle(documents, "补贴", 3, None)


def test_no_shared_token_returns_nothing() -> None:
    documents = [BM25Document("c", "d", "", "社保", "https://example.invalid/", {})]
    assert _actual(documents, "公积金", 5, None) == []
    assert _actual(documents, "", 5, None) == []
    assert _actual([], "社保", 5, None) == []
    assert _actual(documents, "社保", 0, None) == []
