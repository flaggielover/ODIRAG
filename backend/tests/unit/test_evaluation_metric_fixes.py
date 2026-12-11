"""P1-6 metric corrections, label-aware outcomes and paired report comparison."""

from __future__ import annotations

from app.evaluation import (
    ChatResult,
    EvaluationCase,
    EvaluationSample,
    RetrievalResult,
    RetrievedItem,
)
from app.evaluation.comparison import compare_reports
from app.evaluation.metrics import evaluate_sample, evaluate_samples
from app.evaluation.runner import EvaluationQuestionResult
from app.evaluation.taxonomy import QuestionOutcome, classify_question, outcome_breakdown


def test_unlabelled_questions_no_longer_inflate_ranking_metrics() -> None:
    miss = EvaluationSample(retrieved_ids=("x",), relevant_ids=frozenset({"c1"}))
    unanswerable = EvaluationSample(
        retrieved_ids=("x",), relevant_ids=frozenset(), should_refuse=True, refused=True
    )
    aggregate = evaluate_samples([miss, unanswerable])
    # Before Phase 1 the unanswerable question contributed 1.0, giving 0.5.
    assert aggregate.recall_at_10 == 0.0
    assert aggregate.mrr == 0.0
    assert aggregate.ndcg_at_10 == 0.0
    assert aggregate.chunk_hit_rate == 0.0
    assert aggregate.retrieval_assessed_questions == 1
    assert aggregate.quality_assessed_questions == 2


def test_refusal_miss_rate_counts_answered_unanswerable_questions() -> None:
    samples = [
        EvaluationSample((), frozenset(), should_refuse=True, refused=False),
        EvaluationSample((), frozenset(), should_refuse=True, refused=True),
        EvaluationSample(("c",), frozenset({"c"}), should_refuse=False, refused=False),
    ]
    aggregate = evaluate_samples(samples)
    assert aggregate.refusal_miss_rate == 0.5
    assert aggregate.refusal_miss_rate == aggregate.unsupported_answer_rate


def _result(
    *,
    should_refuse: bool = False,
    refused: bool = False,
    retrieved: tuple[str, ...] = ("c1",),
    cited: frozenset[str] = frozenset({"c1"}),
    failure_category: str | None = None,
    error: str | None = None,
) -> EvaluationQuestionResult:
    case = EvaluationCase(
        question_id="q",
        question="q?",
        expected_chunk_ids=frozenset() if should_refuse else frozenset({"c1"}),
        expected_citation_ids=frozenset() if should_refuse else frozenset({"c1"}),
        should_refuse=should_refuse,
    )
    sample = EvaluationSample(
        retrieved_ids=retrieved,
        relevant_ids=case.expected_chunk_ids,
        expected_citation_ids=case.expected_citation_ids,
        cited_ids=frozenset() if refused else cited,
        should_refuse=should_refuse,
        refused=refused,
        evaluation_failed=error is not None,
    )
    chat = (
        None
        if error is not None
        else ChatResult(
            answer="a",
            refused=refused,
            metadata={"failure_category": failure_category} if failure_category else {},
        )
    )
    return EvaluationQuestionResult(
        case=case,
        sample=sample,
        metrics=evaluate_sample(sample),
        retrieval=RetrievalResult(items=tuple(RetrievedItem("d", c) for c in retrieved)),
        chat=chat,
        error_stage="retrieval" if error else None,
        error=error,
    )


def test_label_aware_outcomes_separate_refusal_causes() -> None:
    assert classify_question(_result(should_refuse=True, refused=True)) == (
        QuestionOutcome.CORRECT_REFUSAL,
        "unclassified",
    )
    assert classify_question(_result(should_refuse=True))[0] is QuestionOutcome.MISSED_REFUSAL
    assert classify_question(_result(refused=True, failure_category="insufficient_evidence")) == (
        QuestionOutcome.FALSE_REFUSAL,
        "insufficient_evidence",
    )
    assert classify_question(_result(error="TimeoutError:timeout"))[0] is (
        QuestionOutcome.RUNTIME_EXCEPTION
    )
    assert classify_question(_result(cited=frozenset({"other"})))[0] is (
        QuestionOutcome.CITATION_MISMATCH
    )
    assert classify_question(_result(retrieved=("x",)))[0] is QuestionOutcome.RETRIEVAL_MISS
    # An answer with a Gold citation is never labelled "correct".
    assert classify_question(_result())[0] is QuestionOutcome.ANSWERED_NOT_ESTABLISHED

    breakdown = outcome_breakdown(
        [
            _result(refused=True, failure_category="retrieval_empty"),
            _result(refused=True, failure_category="answer_validation_rejected"),
            _result(refused=True, failure_category="not-a-category"),
        ]
    )
    assert breakdown["outcomes"] == {"false_refusal": 3}
    assert breakdown["false_refusal_causes"] == {
        "answer_validation_rejected": 1,
        "retrieval_empty": 1,
        "unclassified": 1,
    }


def _report(rows: list[tuple[str, bool, bool, bool]]) -> dict[str, object]:
    return {
        "aggregate": {"refusal_accuracy": sum(r[3] for r in rows) / len(rows)},
        "questions": [
            {
                "question_id": qid,
                "question": f"question {qid}",
                "should_refuse": should_refuse,
                "refused": refused,
                "expected_chunk_ids": [] if should_refuse else ["c"],
                "expected_document_ids": [],
                "expected_answer_points": [],
                "expected_filters": {},
                "gold_expected_filters": {},
                "metrics": {"refusal_correct": float(correct), "chunk_hit": 1.0},
                "evaluation_failed": False,
            }
            for qid, should_refuse, refused, correct in rows
        ],
    }


def test_compare_reports_pairs_shared_questions_only() -> None:
    baseline = _report(
        [("a", False, True, False), ("b", False, True, False), ("c", True, True, True)]
    )
    candidate = _report(
        [("a", False, False, True), ("b", False, False, True), ("d", True, True, True)]
    )
    comparison = compare_reports(baseline, candidate, iterations=200)
    assert comparison["shared_question_count"] == 2
    assert comparison["baseline_only_question_ids"] == ["c"]
    assert comparison["candidate_only_question_ids"] == ["d"]
    refusal = comparison["paired"]["refusal_correct"]
    assert refusal["n"] == 2
    assert refusal["only_candidate_correct"] == 2
    assert refusal["only_baseline_correct"] == 0
    assert refusal["mcnemar_p"] == 0.5
    assert comparison["paired"]["answered_when_answerable"]["candidate_rate"] == 1.0
    assert comparison["paired"]["refused_when_unanswerable"]["n"] == 0
