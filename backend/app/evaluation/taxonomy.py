"""Label-aware classification of one evaluated question.

The chat trace records *why* the pipeline refused or failed without knowing
the Gold label (``app.rag.outcome.FailureCategory``). Evaluation adds the label
and separates the cases a single "refusal accuracy" number hides:

* ``correct_refusal`` / ``missed_refusal`` for should-refuse questions;
* ``false_refusal`` for answerable questions, split by the pipeline stage that
  caused it (retrieval found nothing, evidence judged insufficient, the model
  declined, citation or output-safety checks, answer validation);
* ``runtime_exception`` when the evaluation itself could not run the question;
* for answered questions: ``citation_mismatch`` when no cited chunk is in the
  Gold citation set, ``retrieval_miss`` when the answer exists but no Gold
  chunk was retrieved, otherwise ``answered_correctness_not_established``.

The last label is deliberate: lexical answer-point coverage is not evidence
of a faithful answer, so an answered question is never called "correct" here.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from enum import StrEnum

from app.evaluation.runner import EvaluationQuestionResult


class QuestionOutcome(StrEnum):
    CORRECT_REFUSAL = "correct_refusal"
    MISSED_REFUSAL = "missed_refusal"
    FALSE_REFUSAL = "false_refusal"
    RUNTIME_EXCEPTION = "runtime_exception"
    CITATION_MISMATCH = "citation_mismatch"
    RETRIEVAL_MISS = "retrieval_miss"
    ANSWERED_NOT_ESTABLISHED = "answered_correctness_not_established"


# Pipeline failure categories (app.rag.outcome.FailureCategory values) that
# explain a refusal. Anything else is reported as ``unclassified``.
_REFUSAL_CAUSES = frozenset(
    {
        "retrieval_empty",
        "insufficient_evidence",
        "model_refusal",
        "generation_error",
        "citation_error",
        "unsafe_output",
        "answer_validation_rejected",
        "runtime_exception",
    }
)


def classify_question(result: EvaluationQuestionResult) -> tuple[QuestionOutcome, str | None]:
    """Return the outcome and, for refusals, the pipeline cause."""

    sample = result.sample
    if sample.evaluation_failed or result.chat is None:
        return QuestionOutcome.RUNTIME_EXCEPTION, result.error_stage
    cause = _refusal_cause(result.chat.metadata) if sample.refused else None
    if sample.should_refuse:
        if sample.refused:
            return QuestionOutcome.CORRECT_REFUSAL, cause
        return QuestionOutcome.MISSED_REFUSAL, None
    if sample.refused:
        return QuestionOutcome.FALSE_REFUSAL, cause
    if sample.expected_citation_ids and not (sample.cited_ids & sample.expected_citation_ids):
        return QuestionOutcome.CITATION_MISMATCH, None
    if sample.relevant_ids and not (set(sample.retrieved_ids) & sample.relevant_ids):
        return QuestionOutcome.RETRIEVAL_MISS, None
    return QuestionOutcome.ANSWERED_NOT_ESTABLISHED, None


def outcome_breakdown(results: Iterable[EvaluationQuestionResult]) -> dict[str, object]:
    outcomes: Counter[str] = Counter()
    false_refusal_causes: Counter[str] = Counter()
    for result in results:
        outcome, cause = classify_question(result)
        outcomes[outcome.value] += 1
        if outcome is QuestionOutcome.FALSE_REFUSAL:
            false_refusal_causes[cause or "unclassified"] += 1
    return {
        "outcomes": dict(sorted(outcomes.items())),
        "false_refusal_causes": dict(sorted(false_refusal_causes.items())),
        "note": (
            "answered_correctness_not_established: the answer was emitted with a Gold "
            "citation; faithfulness is not measured by these lexical metrics."
        ),
    }


def _refusal_cause(metadata: Mapping[str, object]) -> str:
    category = metadata.get("failure_category")
    if isinstance(category, str) and category in _REFUSAL_CAUSES:
        return category
    return "unclassified"
