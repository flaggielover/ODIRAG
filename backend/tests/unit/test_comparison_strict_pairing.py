"""Final stabilization P2-03 (with P1-03): paired statistics pair the same item, not the same id.

Runs were paired by question id alone, with only a warning when the dataset
versions differed. A question whose text or Gold labels changed under the
same id is a different measurement item, so McNemar and the paired
bootstraps were computed on pairs that are not pairs.
"""

from __future__ import annotations

from typing import Any

from app.evaluation.comparison import compare_reports, item_fingerprint


def _question(qid: str, **overrides: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "question_id": qid,
        "question": f"What does policy {qid} fund?",
        "expected_document_ids": ["doc-1"],
        "expected_chunk_ids": ["c-1"],
        "expected_answer_points": ["research funding"],
        "gold_expected_filters": {},
        "expected_filters": {},
        "retrieval_filters": {},
        "should_refuse": False,
        "refused": False,
        "metrics": {"chunk_hit": 1.0, "document_hit": 1.0, "refusal_correct": 1.0},
        "evaluation_failed": False,
    }
    item.update(overrides)
    return item


def _report(questions: list[dict[str, Any]], hits: dict[str, float]) -> dict[str, Any]:
    return {
        "aggregate": {},
        "questions": questions,
        "metrics_v2": {
            "questions": {
                q["question_id"]: {"values": {"final.chunk.hit@5": hits[q["question_id"]]}}
                for q in questions
            }
        },
    }


def _pair(**changes: Any) -> dict[str, Any]:
    baseline = _report(
        [_question("same"), _question("edited"), _question("other")],
        {"same": 0.0, "edited": 0.0, "other": 1.0},
    )
    candidate = _report(
        [_question("same"), _question("edited", **changes), _question("other")],
        {"same": 1.0, "edited": 1.0, "other": 1.0},
    )
    return compare_reports(baseline, candidate, iterations=50)


def _assert_edited_is_excluded(comparison: dict[str, Any], reason: str) -> None:
    assert comparison["shared_question_count"] == 3
    assert comparison["paired_question_count"] == 2
    assert comparison["excluded_from_pairing"][reason] == ["edited"]
    assert comparison["paired"]["chunk_hit"]["n"] == 2
    v2 = comparison["paired_v2"]
    assert v2["paired_question_count"] == 2
    hit = v2["metrics"]["final.chunk.hit@5"]
    assert hit["n"] == 2
    assert hit["only_candidate"] == 1  # "same" only; "edited" is not a pair


def test_same_id_with_different_question_text_is_not_paired() -> None:
    _assert_edited_is_excluded(
        _pair(question="What does policy edited fund for factories?"), "changed_question_ids"
    )


def test_same_id_with_changed_gold_labels_is_not_paired() -> None:
    _assert_edited_is_excluded(_pair(expected_chunk_ids=["c-2"]), "changed_question_ids")
    _assert_edited_is_excluded(_pair(expected_document_ids=["doc-2"]), "changed_question_ids")
    _assert_edited_is_excluded(_pair(should_refuse=True), "changed_question_ids")
    _assert_edited_is_excluded(
        _pair(expected_answer_points=["equipment grants"]), "changed_question_ids"
    )
    _assert_edited_is_excluded(
        _pair(gold_expected_filters={"region": "north"}), "changed_question_ids"
    )


def test_runtime_retrieval_filters_are_not_part_of_the_item() -> None:
    # P2-03-R: same Gold labels, different filters reaching retrieval (another
    # experiment configuration or protocol): still the same item.
    comparison = _pair(expected_filters={"region": "north"}, retrieval_filters={"region": "north"})
    assert comparison["paired_question_count"] == 3


def test_an_item_that_cannot_be_verified_is_not_reported_as_a_strict_pair() -> None:
    legacy = _question("edited")
    del legacy["question"]  # an older report without the item text
    baseline = _report(
        [_question("same"), legacy, _question("other")],
        {"same": 0.0, "edited": 0.0, "other": 1.0},
    )
    candidate = _report(
        [_question("same"), _question("edited"), _question("other")],
        {"same": 1.0, "edited": 1.0, "other": 1.0},
    )
    comparison = compare_reports(baseline, candidate, iterations=50)
    assert comparison["excluded_from_pairing"]["unverifiable_question_ids"] == ["edited"]
    assert comparison["excluded_from_pairing"]["unverifiable_reasons"] == {
        "edited": "baseline report lacks question"
    }
    assert comparison["paired"]["chunk_hit"]["n"] == 2


def test_identical_items_pair_and_label_order_does_not_matter() -> None:
    comparison = _pair(expected_chunk_ids=["c-1"])
    assert comparison["paired_question_count"] == 3
    assert comparison["excluded_from_pairing"] == {
        "changed_question_ids": [],
        "unverifiable_question_ids": [],
        "unverifiable_reasons": {},
    }
    assert item_fingerprint(_question("x", expected_chunk_ids=["a", "b"])) == item_fingerprint(
        _question("x", expected_chunk_ids=["b", "a"])
    )
    # Run outputs are not part of the item: they are what is being compared.
    assert item_fingerprint(_question("x")) == item_fingerprint(
        _question("x", refused=True, metrics={})
    )
