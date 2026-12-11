"""Paired comparison of two evaluation reports on the questions they share.

Aggregate deltas alone cannot say whether a change is noise. For each binary
per-question metric this reports the discordant pairs, an exact McNemar
p-value and a seeded paired-bootstrap CI of the rate difference, all computed
only over questions where the metric is defined in *both* runs.

A pair is the same measurement item in both runs, not merely the same id:
the question text and every Gold label must be identical (``item_fingerprint``).
Questions that share an id but differ, or whose report lacks those fields,
are listed in ``excluded_from_pairing`` and left out of every paired
statistic.

Item identity v2 (P2-03-R): the Gold filter labels are read from
``gold_expected_filters``. The report field ``expected_filters`` holds the
filters retrieval actually received (experiment filters, plus Gold filters
under the legacy oracle protocol); it describes the experiment, not the item,
and is not part of the identity. Reports written before
``gold_expected_filters`` existed cannot prove item identity: their questions
are unverifiable. Identity says two results measure the same item; whether
two runs are comparable experiments (protocol, corpus, configuration) is
decided separately.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from typing import Any

from app.evaluation.metric_spec import METRIC_SPEC_VERSION
from app.evaluation.statistics import (
    cluster_bootstrap_ci,
    cohen_h,
    cohens_dz,
    design_effect,
    discordant_odds_ratio,
    mcnemar_exact,
    paired_bootstrap_ci,
)

BOOTSTRAP_ITERATIONS = 2000

# Version of the item identity rule below; reported with every comparison.
# 1: used ``expected_filters`` (the runtime retrieval filters) as a label.
ITEM_IDENTITY_VERSION = 2
# Report fields that define an evaluation item: what is asked and what counts
# as correct. Runtime settings (retrieval_filters / expected_filters, top_k,
# protocol) are deliberately absent.
ITEM_FIELDS = (
    "question",
    "expected_document_ids",
    "expected_chunk_ids",
    "expected_answer_points",
    "gold_expected_filters",
    "should_refuse",
)
_UNORDERED_FIELDS = frozenset(
    {"expected_document_ids", "expected_chunk_ids", "expected_answer_points"}
)


def missing_item_fields(question: Mapping[str, Any]) -> list[str]:
    """Identity fields a report question lacks (``gold_expected_filters`` null = unknown)."""

    return [
        field
        for field in ITEM_FIELDS
        if field not in question or (field == "gold_expected_filters" and question[field] is None)
    ]


def item_fingerprint(question: Mapping[str, Any]) -> str | None:
    """Hash of a report question's text and Gold labels; None if any is missing."""

    if missing_item_fields(question):
        return None
    item = {
        field: (
            sorted(str(value) for value in question[field] or ())
            if field in _UNORDERED_FIELDS
            else question[field]
        )
        for field in ITEM_FIELDS
    }
    encoded = json.dumps(item, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def strict_pairs(
    baseline: Mapping[str, Mapping[str, Any]], candidate: Mapping[str, Mapping[str, Any]]
) -> tuple[list[str], dict[str, Any]]:
    """Question ids present in both runs with an identical, verifiable item."""

    paired: list[str] = []
    changed: list[str] = []
    unverifiable: list[str] = []
    reasons: dict[str, str] = {}
    for qid in baseline:
        if qid not in candidate:
            continue
        left = item_fingerprint(baseline[qid])
        right = item_fingerprint(candidate[qid])
        if left is None or right is None:
            unverifiable.append(qid)
            reasons[qid] = "; ".join(
                f"{side} report lacks {', '.join(missing)}"
                for side, missing in (
                    ("baseline", missing_item_fields(baseline[qid])),
                    ("candidate", missing_item_fields(candidate[qid])),
                )
                if missing
            )
        elif left != right:
            changed.append(qid)
        else:
            paired.append(qid)
    return paired, {
        "changed_question_ids": sorted(changed),
        "unverifiable_question_ids": sorted(unverifiable),
        "unverifiable_reasons": dict(sorted(reasons.items())),
    }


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


# Headline metric spec 2 values compared between runs. Answer-point substring
# coverage is diagnostic and deliberately absent.
PAIRED_METRICS_V2 = (
    # First-stage candidate generation (depth bm25_top_k / vector_top_k, 20 by
    # default); the fused list is cut at max(rerank_top_k, final_top_k).
    "bm25.chunk.recall@20",
    "vector.chunk.recall@20",
    "fusion.chunk.recall@5",
    "final.chunk.recall@5",
    "final.chunk.hit@5",
    "final.document.hit@5",
    "final.chunk.ndcg@5",
    "final.chunk.reciprocal_rank",
    "citation.chunk.recall",
    "citation.chunk.precision",
)


def compare_reports_v2(
    baseline: Mapping[str, Any],
    candidate: Mapping[str, Any],
    *,
    metrics: tuple[str, ...] = PAIRED_METRICS_V2,
    iterations: int = BOOTSTRAP_ITERATIONS,
) -> dict[str, Any]:
    """Paired comparison on metric spec 2 values with cluster-aware statistics.

    Pairs are questions where the metric is defined in both runs. Clusters
    come from the baseline report (same Gold documents / template family);
    the cluster bootstrap is the primary interval, the item bootstrap is
    shown for contrast, and the design effect quantifies how much the
    clustering shrinks the effective sample size.
    """

    left = _v2_questions(baseline)
    right = _v2_questions(candidate)
    if not left or not right:
        return {"available": False, "reason": "a report has no metrics_v2 (spec 1 run)"}
    verified, excluded = strict_pairs(_questions(baseline), _questions(candidate))
    shared = [qid for qid in left if qid in right and qid in set(verified)]
    results: dict[str, Any] = {}
    for name in metrics:
        a: list[float] = []
        b: list[float] = []
        clusters: list[str] = []
        for qid in shared:
            x = left[qid]["values"].get(name)
            y = right[qid]["values"].get(name)
            if x is None or y is None:
                continue
            a.append(float(x))
            b.append(float(y))
            clusters.append(str(left[qid].get("cluster") or qid))
        if not a:
            results[name] = {"n": 0}
            continue
        binary = all(value in (0.0, 1.0) for value in (*a, *b))
        differences = [y - x for x, y in zip(a, b, strict=True)]
        entry: dict[str, Any] = {
            "n": len(a),
            "clusters": len(set(clusters)),
            "baseline_mean": sum(a) / len(a),
            "candidate_mean": sum(b) / len(b),
            "cluster_bootstrap": cluster_bootstrap_ci(a, b, clusters, iterations=iterations),
            "item_bootstrap": paired_bootstrap_ci(a, b, iterations=iterations),
            "difference_design_effect": design_effect(differences, clusters),
        }
        if binary:
            only_baseline = sum(1 for x, y in zip(a, b, strict=True) if x > y)
            only_candidate = sum(1 for x, y in zip(a, b, strict=True) if y > x)
            entry.update(
                {
                    "kind": "binary",
                    "only_baseline": only_baseline,
                    "only_candidate": only_candidate,
                    "mcnemar_p_unclustered": mcnemar_exact(only_baseline, only_candidate),
                    "cohen_h": cohen_h(entry["baseline_mean"], entry["candidate_mean"]),
                    "discordant_odds_ratio": discordant_odds_ratio(only_baseline, only_candidate),
                }
            )
        else:
            entry.update({"kind": "continuous", "cohens_dz": cohens_dz(a, b)})
        results[name] = entry
    return {
        "available": True,
        "metric_spec_version": METRIC_SPEC_VERSION,
        "item_identity_version": ITEM_IDENTITY_VERSION,
        "shared_question_count": sum(1 for qid in left if qid in right),
        "paired_question_count": len(shared),
        "excluded_from_pairing": excluded,
        "metrics": results,
        "notes": [
            "cluster_bootstrap resamples whole clusters and is the interval to report; "
            "item_bootstrap and mcnemar_p_unclustered assume independent questions and "
            "overstate certainty when questions share documents or templates.",
            "With fewer than ~30 clusters every interval here is approximate.",
        ],
    }


def _v2_questions(report: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    block = report.get("metrics_v2")
    if not isinstance(block, Mapping):
        return {}
    questions = block.get("questions")
    return dict(questions) if isinstance(questions, Mapping) else {}


def compare_reports(
    baseline: Mapping[str, Any],
    candidate: Mapping[str, Any],
    *,
    iterations: int = BOOTSTRAP_ITERATIONS,
) -> dict[str, Any]:
    base_questions = _questions(baseline)
    cand_questions = _questions(candidate)
    shared = [qid for qid in base_questions if qid in cand_questions]
    verified, excluded = strict_pairs(base_questions, cand_questions)
    paired: dict[str, Any] = {}
    for name, (defined, success) in PAIRED_METRICS.items():
        a: list[float] = []
        b: list[float] = []
        for qid in verified:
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
        "item_identity_version": ITEM_IDENTITY_VERSION,
        "shared_question_count": len(shared),
        "paired_question_count": len(verified),
        "excluded_from_pairing": excluded,
        "baseline_only_question_ids": sorted(set(base_questions) - set(cand_questions)),
        "candidate_only_question_ids": sorted(set(cand_questions) - set(base_questions)),
        "paired": paired,
        "paired_v2": compare_reports_v2(baseline, candidate, iterations=iterations),
        "aggregate_deltas": deltas,
        "notes": [
            "Paired statistics use only questions evaluated without runtime error in both runs.",
            "A pair is the same item in both runs: same id, same question text and Gold "
            "labels (gold_expected_filters, not the runtime retrieval filters). Questions "
            "listed in excluded_from_pairing are in no paired statistic; reports written "
            "before gold_expected_filters existed are unverifiable.",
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
