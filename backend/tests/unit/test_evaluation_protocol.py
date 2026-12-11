"""P1-6: evaluation protocol isolation and reproducibility identifiers."""

from __future__ import annotations

import pytest

from app.bm25.index import BM25Document, BM25Index
from app.evaluation.protocol import (
    EvaluationProtocol,
    canonical_fingerprint,
    code_version,
    dataset_version,
    request_filters,
)
from app.models import EvaluationQuestion


def test_production_protocol_drops_gold_filters_but_keeps_experiment_filters() -> None:
    gold = {"document_id": "answer-doc", "region": "四川省"}
    experiment = {"document_type": "industry_policy"}
    assert request_filters(
        EvaluationProtocol.PRODUCTION, gold_filters=gold, experiment_filters=experiment
    ) == {"document_type": "industry_policy"}
    assert request_filters(
        EvaluationProtocol.LEGACY_ORACLE_FILTERS, gold_filters=gold, experiment_filters=experiment
    ) == {"document_id": "answer-doc", "region": "四川省", "document_type": "industry_policy"}


def test_fingerprint_is_key_order_independent() -> None:
    assert canonical_fingerprint({"a": 1, "b": [1, 2]}) == canonical_fingerprint(
        {"b": [1, 2], "a": 1}
    )
    assert canonical_fingerprint({"a": 1}) != canonical_fingerprint({"a": 2})


def _question(question_id: str, answer: str) -> EvaluationQuestion:
    return EvaluationQuestion(
        question_id=question_id,
        question=f"{question_id}?",
        query_type="rag",
        expected_document_ids=["d"],
        expected_chunk_ids=["c"],
        expected_answer_points=[answer],
        expected_filters={},
        should_refuse=False,
    )


def test_dataset_version_tracks_labels_not_order() -> None:
    first = [_question("q1", "x"), _question("q2", "y")]
    assert dataset_version(first) == dataset_version(list(reversed(first)))
    relabelled = [_question("q1", "x"), _question("q2", "changed")]
    assert dataset_version(first) != dataset_version(relabelled)


def _doc(chunk_id: str, content: str) -> BM25Document:
    return BM25Document(chunk_id, "d", "t", content, "https://x.gov/", {})


def test_bm25_fingerprint_changes_with_content_only() -> None:
    first, second = BM25Index(), BM25Index()
    first.rebuild([_doc("c1", "alpha"), _doc("c2", "beta")])
    second.rebuild([_doc("c2", "beta"), _doc("c1", "alpha")])
    assert first.fingerprint() == second.fingerprint()
    second.rebuild([_doc("c1", "alpha"), _doc("c2", "beta changed")])
    assert first.fingerprint() != second.fingerprint()


def test_code_version_prefers_build_revision(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ODIRAG_SOURCE_REVISION", "abc123")
    assert code_version() == "abc123"
    # A placeholder revision is ignored in favour of the next source.
    monkeypatch.setenv("ODIRAG_SOURCE_REVISION", "unknown")
    monkeypatch.setenv("ODIRAG_SOURCE_COMMIT", "def456")
    assert code_version() == "def456"


def test_canonical_fingerprint_is_order_independent_and_strict() -> None:
    import math

    from app.evaluation.protocol import canonical_fingerprint

    left = {"b": [1, 2], "a": {"y": "值", "x": 0.5}}
    right = {"a": {"x": 0.5, "y": "值"}, "b": [1, 2]}
    assert canonical_fingerprint(left) == canonical_fingerprint(right)
    # List order is meaningful (question order, ranked results).
    assert canonical_fingerprint({"b": [2, 1]}) != canonical_fingerprint({"b": [1, 2]})
    with pytest.raises(TypeError):
        canonical_fingerprint({"ids": {"a", "b"}})
    with pytest.raises(ValueError):
        canonical_fingerprint({"threshold": math.nan})
