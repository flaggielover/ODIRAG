"""Paired comparison of two evaluation reports on the questions they share.

Aggregate deltas alone cannot say whether a change is noise. For each binary
per-question metric this reports the discordant pairs, an exact McNemar
p-value and a seeded paired-bootstrap CI of the rate difference, all computed
only over questions where the metric is defined in *both* runs.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from app.evaluation.statistics import mcnemar_exact, paired_bootstrap_ci

BOOTSTRAP_ITERATIONS = 2000

# name -> (defined?, success?) evaluated on one report question payload.
_QuestionPredicate = Callable[[Mapping[str, Any]], bool]
PAIRED_METRICS: dict[str, tuple[_QuestionPredicate, _QuestionPredicate]] = {
    "chunk_hit": (
        lambda q: bool(q.get("expected_chunk_ids")),
        lambda q: float(_metrics(q).get("chunk_hit", 0.0)) >= 1.0,
    ),
    "document_hit": (
        lambda q: bool(q.get("expected_document_ids")),
        lambda q: float(_metrics(q).get("document_hit", 0.0)) >= 1.0,
    ),
    "refusal_correct": (
        lambda q: True,
        lambda q: float(_metrics(q).get("refusal_correct", 0.0)) >= 1.0,
    ),
    "answered_when_answerable": (
        lambda q: not bool(q.get("should_refuse")),
        lambda q: not bool(q.get("refused")),
    ),
    "refused_when_unanswerable": (
        lambda q: bool(q.get("should_refuse")),
        lambda q: bool(q.get("refused")),
    ),
}


def compare_reports(
    baseline: Mapping[str, Any],
    candidate: Mapping[str, Any],
    *,
    iterations: int = BOOTSTRAP_ITERATIONS,
) -> dict[str, Any]:
    base_questions = _questions(baseline)
    cand_questions = _questions(candidate)
    shared = [qid for qid in base_questions if qid in cand_questions]
    paired: dict[str, Any] = {}
    for name, (defined, success) in PAIRED_METRICS.items():
        a: list[float] = []
        b: list[float] = []
        for qid in shared:
            left, right = base_questions[qid], cand_questions[qid]
            if _failed(left) or _failed(right) or not (defined(left) and defined(right)):
                continue
            a.append(float(success(left)))
            b.append(float(success(right)))
        only_baseline = sum(1 for x, y in zip(a, b, strict=True) if x > y)
        only_candidate = sum(1 for x, y in zip(a, b, strict=True) if y > x)
        paired[name] = {
            "n": len(a),
            "baseline_rate": sum(a) / len(a) if a else 0.0,
            "candidate_rate": sum(b) / len(b) if b else 0.0,
            "only_baseline_correct": only_baseline,
            "only_candidate_correct": only_candidate,
            "mcnemar_p": mcnemar_exact(only_baseline, only_candidate),
            "bootstrap": paired_bootstrap_ci(a, b, iterations=iterations),
        }
    base_aggregate = _aggregate(baseline)
    cand_aggregate = _aggregate(candidate)
    deltas = {
        key: float(cand_aggregate[key]) - float(base_aggregate[key])
        for key in sorted(set(base_aggregate) & set(cand_aggregate))
        if _numeric(base_aggregate[key]) and _numeric(cand_aggregate[key])
    }
    return {
        "shared_question_count": len(shared),
        "baseline_only_question_ids": sorted(set(base_questions) - set(cand_questions)),
        "candidate_only_question_ids": sorted(set(cand_questions) - set(base_questions)),
        "paired": paired,
        "aggregate_deltas": deltas,
        "notes": [
            "Paired statistics use only questions evaluated without runtime error in both runs.",
            "mcnemar_p is two-sided exact; bootstrap is a seeded 95% CI of candidate - baseline.",
            "Aggregate deltas are descriptive and are not significance tests.",
        ],
    }


def _questions(report: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    questions = report.get("questions") or report.get("cases") or []
    result: dict[str, Mapping[str, Any]] = {}
    if isinstance(questions, list):
        for item in questions:
            if isinstance(item, Mapping) and "question_id" in item:
                result[str(item["question_id"])] = item
    return result


def _aggregate(report: Mapping[str, Any]) -> Mapping[str, Any]:
    aggregate = report.get("aggregate")
    return aggregate if isinstance(aggregate, Mapping) else {}


def _metrics(question: Mapping[str, Any]) -> Mapping[str, Any]:
    metrics = question.get("metrics")
    return metrics if isinstance(metrics, Mapping) else {}


def _failed(question: Mapping[str, Any]) -> bool:
    return bool(question.get("evaluation_failed"))


def _numeric(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)
