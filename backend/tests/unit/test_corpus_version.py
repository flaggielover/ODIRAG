"""Final stabilization P1-03: the evaluation corpus version must change whenever
retrieval or citations can change.

The evaluation corpus version used to be the BM25 content fingerprint: chunk
ids and chunk texts only. BM25 also tokenises the title, filters on metadata,
and citations carry document ids and source URLs, so two indexes that rank,
filter or cite differently had the same corpus version, and checkpoints
measured on one were accepted when resuming on the other.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from app.bm25 import BM25Document, BM25Index
from app.evaluation.protocol import corpus_version


def _index(**changes: Any) -> BM25Index:
    documents = [
        BM25Document(
            "chunk-a",
            "doc-a",
            changes.get("title", "Software research policy"),
            "Companies can apply for funding.",
            changes.get("source_url", "https://gov.example/a"),
            changes.get("metadata", {"region": "north", "document_version": 1}),
        ),
        BM25Document(
            "chunk-b",
            changes.get("document_id", "doc-b"),
            "Factory equipment policy",
            "Manufacturers can apply for grants.",
            "https://gov.example/b",
            {"region": "south", "document_version": 1},
        ),
    ]
    index = BM25Index()
    index.rebuild(documents)
    return index


def _version(index: BM25Index) -> str:
    return corpus_version(SimpleNamespace(retrieval_engine=SimpleNamespace(bm25_index=index)))  # type: ignore[arg-type]


def test_title_only_change_changes_retrieval_and_the_corpus_version() -> None:
    before, after = _index(), _index(title="Software innovation subsidy")
    assert [hit.chunk_id for hit in before.search("research", 5)] == ["chunk-a"]
    assert after.search("research", 5) == []  # the title is tokenised: ranking changed
    assert _version(before) != _version(after)


def test_metadata_only_change_changes_filtering_and_the_corpus_version() -> None:
    before, after = _index(), _index(metadata={"region": "south", "document_version": 1})
    assert [h.chunk_id for h in before.search("apply", 5, {"region": "north"})] == ["chunk-a"]
    assert after.search("apply", 5, {"region": "north"}) == []
    assert _version(before) != _version(after)


def test_citation_source_changes_change_the_corpus_version() -> None:
    assert _version(_index()) != _version(_index(source_url="https://mirror.example/a"))
    assert _version(_index()) != _version(_index(document_id="doc-b2"))


def test_identical_indexes_have_the_same_version_independent_of_order() -> None:
    first = _index()
    second = BM25Index()
    second.rebuild(list(reversed(first._documents)))
    assert _version(first) == _version(second)
    assert _version(first) == _version(_index())


def test_version_names_its_scope_and_never_equals_a_legacy_bm25_version() -> None:
    index = _index()
    version = _version(index)
    legacy = f"bm25:{index.document_count}:{index.fingerprint()[:16]}"
    # The vector store is not hashed: the value says what it covers, and a
    # version recorded by the old content-only scheme never compares equal.
    assert version.startswith("bm25-retrieval-v2:")
    assert version != legacy
    assert len(version) <= 96  # evaluation_runs.corpus_version is String(96)
