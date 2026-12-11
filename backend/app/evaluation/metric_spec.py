"""Versioned evaluation metric specification (docs/v2/METRIC_SPECIFICATION.md).

Fixes found by the Phase 1.5 review of ``metrics.py`` (kept unchanged for API
and stored-report compatibility, now labelled metric spec 1):

* Recall@K was computed on the *final context* list. With the production
  depth of 5, Recall@10 silently equalled Recall@5. Here every ranking metric
  names the **stage** whose ranked list it measures and that stage's
  configured **depth limit**; K above the depth limit is *not measurable*
  (``None``), never a truncated number.
* A question without chunk labels fell back to document ids, so one
  "Recall@5" averaged chunk-level and document-level values. Levels are now
  separate (``document``, ``chunk``); nothing falls back.
* Recall counted list positions while MRR/nDCG de-duplicated; all ranking
  metrics now de-duplicate first (first occurrence wins).
* Undefined values are ``None`` with an explicit reason, never 1.0 or 0.0.

2.1.0: a document list derived from a chunk list that was cut at its depth
is exact only down to the number of unique documents seen
(``reports.document_depth_limit``); 2.0.0 applied the chunk depth and could
report Document Recall@5 from as few as one document.

Sample rules (each value is ``None`` when undefined; aggregates report the
mean over defined values *and* the denominator):

* ``unlabeled``: answerable question without evidence at a level ->
  that level's ranking metrics are undefined (counted, not scored);
* ``unanswerable`` (should_refuse): ranking metrics undefined; scored only
  by the refusal confusion matrix;
* ``empty_result``: labelled question with nothing retrieved -> scored 0;
* ``evaluation_failed``: excluded from every quality metric, counted;
* multi-evidence: ``evidence_groups`` lists alternatives per required piece;
  without groups every labelled id is required (conjunctive).

Answer-point substring coverage is a **diagnostic** only: it is reported but
never used for comparisons (it rewards verbatim copying and misses
paraphrases; audit D-05).
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from statistics import mean
from typing import Any

METRIC_SPEC_VERSION = "2.1.0"
DEFAULT_KS = (1, 3, 5, 10, 20)


class Level(StrEnum):
    DOCUMENT = "document"
    CHUNK = "chunk"


class Undefined(StrEnum):
    UNLABELED = "unlabeled"
    UNANSWERABLE = "unanswerable"
    BEYOND_DEPTH = "k_beyond_stage_depth"
    EVALUATION_FAILED = "evaluation_failed"
    STAGE_MISSING = "stage_not_recorded"


@dataclass(frozen=True, slots=True)
class RankedList:
    """One retrieval stage's ranked output.

    ``depth_limit`` is the configured maximum length of this stage (e.g. the
    final context size). ``None`` means the list was not cut by configuration,
    so a short list means the system found fewer items, which is measurable.
    """

    stage: str
    ids: tuple[str, ...]
    depth_limit: int | None = None

    def unique(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(item for item in self.ids if item))

    def measurable(self, k: int) -> bool:
        return self.depth_limit is None or k <= self.depth_limit


# --------------------------------------------------------------------------- #
# Per-list metrics. Each returns None when undefined; callers record why.
# --------------------------------------------------------------------------- #
def recall_at_k(ranked: RankedList, relevant: frozenset[str], k: int) -> float | None:
    """|top-k ∩ relevant| / |relevant|."""

    _check_k(k)
    if not relevant or not ranked.measurable(k):
        return None
    return len(set(ranked.unique()[:k]) & relevant) / len(relevant)


def precision_at_k(ranked: RankedList, relevant: frozenset[str], k: int) -> float | None:
    """|top-k ∩ relevant| / k. Empty slots (fewer than k returned) count as misses."""

    _check_k(k)
    if not relevant or not ranked.measurable(k):
        return None
    return len(set(ranked.unique()[:k]) & relevant) / k


def hit_at_k(ranked: RankedList, relevant: frozenset[str], k: int) -> float | None:
    _check_k(k)
    if not relevant or not ranked.measurable(k):
        return None
    return float(any(item in relevant for item in ranked.unique()[:k]))


def reciprocal_rank(ranked: RankedList, relevant: frozenset[str]) -> float | None:
    """1 / rank of the first relevant item within the stage's list; 0 if none.

    Ranks beyond ``depth_limit`` are unobservable, so this is MRR@depth.
    """

    if not relevant:
        return None
    for rank, item in enumerate(ranked.unique(), start=1):
        if item in relevant:
            return 1.0 / rank
    return 0.0


def ndcg_at_k(ranked: RankedList, relevant: frozenset[str], k: int) -> float | None:
    """Binary-gain nDCG@k with log2 discount; ideal DCG over min(k, |relevant|)."""

    _check_k(k)
    if not relevant or not ranked.measurable(k):
        return None
    dcg = sum(
        1.0 / math.log2(rank + 1)
        for rank, item in enumerate(ranked.unique()[:k], start=1)
        if item in relevant
    )
    ideal = sum(1.0 / math.log2(rank + 1) for rank in range(1, min(k, len(relevant)) + 1))
    return dcg / ideal


def evidence_coverage_at_k(
    ranked: RankedList, groups: Sequence[frozenset[str]], k: int
) -> float | None:
    """Share of required evidence pieces with at least one acceptable id in top-k."""

    _check_k(k)
    groups = [group for group in groups if group]
    if not groups or not ranked.measurable(k):
        return None
    top = set(ranked.unique()[:k])
    return sum(bool(group & top) for group in groups) / len(groups)


def full_evidence_at_k(
    ranked: RankedList, groups: Sequence[frozenset[str]], k: int
) -> float | None:
    coverage = evidence_coverage_at_k(ranked, groups, k)
    return None if coverage is None else float(coverage == 1.0)


def _check_k(k: int) -> None:
    if k < 1:
        raise ValueError("k must be >= 1")


# --------------------------------------------------------------------------- #
# Question-level evaluation
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class QuestionRecord:
    """Everything metric spec 2 needs about one evaluated question."""

    question_id: str
    should_refuse: bool
    refused: bool
    evaluation_failed: bool = False
    relevant: Mapping[Level, frozenset[str]] = field(default_factory=dict)
    # Required evidence pieces per level; each piece lists acceptable ids.
    evidence_groups: Mapping[Level, tuple[frozenset[str], ...]] = field(default_factory=dict)
    # stage -> level -> ranked list
    stages: Mapping[str, Mapping[Level, RankedList]] = field(default_factory=dict)
    cited: Mapping[Level, frozenset[str]] = field(default_factory=dict)
    expected_answer_points: frozenset[str] = frozenset()
    covered_answer_points: frozenset[str] = frozenset()
    cluster: str | None = None


def evaluate_question(record: QuestionRecord, *, ks: Iterable[int] = DEFAULT_KS) -> dict[str, Any]:
    """Per-question values. ``None`` values carry a reason in ``undefined``."""

    ks = tuple(sorted(set(ks)))
    values: dict[str, float | None] = {}
    undefined: dict[str, str] = {}

    def put(name: str, value: float | None, reason: Undefined | None) -> None:
        values[name] = value
        if value is None and reason is not None:
            undefined[name] = reason.value

    for stage_name, levels in sorted(record.stages.items()):
        for level in Level:
            ranked = levels.get(level)
            relevant = record.relevant.get(level, frozenset())
            groups = record.evidence_groups.get(level) or tuple(
                frozenset({item}) for item in sorted(relevant)
            )
            prefix = f"{stage_name}.{level.value}"
            base_reason = _base_reason(record, relevant, ranked)
            if base_reason is not None:
                for k in ks:
                    for metric in ("recall", "precision", "hit", "ndcg", "evidence_coverage"):
                        put(f"{prefix}.{metric}@{k}", None, base_reason)
                put(f"{prefix}.reciprocal_rank", None, base_reason)
                continue
            assert ranked is not None
            for k in ks:
                beyond = None if ranked.measurable(k) else Undefined.BEYOND_DEPTH
                put(f"{prefix}.recall@{k}", recall_at_k(ranked, relevant, k), beyond)
                put(f"{prefix}.precision@{k}", precision_at_k(ranked, relevant, k), beyond)
                put(f"{prefix}.hit@{k}", hit_at_k(ranked, relevant, k), beyond)
                put(f"{prefix}.ndcg@{k}", ndcg_at_k(ranked, relevant, k), beyond)
                put(
                    f"{prefix}.evidence_coverage@{k}",
                    evidence_coverage_at_k(ranked, groups, k),
                    beyond,
                )
            put(f"{prefix}.reciprocal_rank", reciprocal_rank(ranked, relevant), None)

    for level in Level:
        cited = record.cited.get(level)
        relevant = record.relevant.get(level, frozenset())
        name = f"citation.{level.value}"
        if record.evaluation_failed:
            put(f"{name}.precision", None, Undefined.EVALUATION_FAILED)
            put(f"{name}.recall", None, Undefined.EVALUATION_FAILED)
        elif record.should_refuse:
            put(f"{name}.precision", None, Undefined.UNANSWERABLE)
            put(f"{name}.recall", None, Undefined.UNANSWERABLE)
        elif not relevant or cited is None:
            put(f"{name}.precision", None, Undefined.UNLABELED)
            put(f"{name}.recall", None, Undefined.UNLABELED)
        elif record.refused:
            # A wrongly refused answerable question cites nothing: precision
            # is undefined (no citations), recall is 0 (evidence not cited).
            put(f"{name}.precision", None, None)
            undefined[f"{name}.precision"] = "no_citations_emitted"
            put(f"{name}.recall", 0.0, None)
        else:
            put(f"{name}.precision", len(cited & relevant) / len(cited) if cited else None, None)
            if not cited:
                undefined[f"{name}.precision"] = "no_citations_emitted"
            put(f"{name}.recall", len(cited & relevant) / len(relevant), None)

    if record.evaluation_failed or not record.expected_answer_points:
        put(
            "diagnostic.answer_point_substring_coverage",
            None,
            Undefined.EVALUATION_FAILED if record.evaluation_failed else Undefined.UNLABELED,
        )
    else:
        covered = record.covered_answer_points & record.expected_answer_points
        put(
            "diagnostic.answer_point_substring_coverage",
            len(covered) / len(record.expected_answer_points),
            None,
        )

    return {
        "question_id": record.question_id,
        "metric_spec_version": METRIC_SPEC_VERSION,
        "cluster": record.cluster,
        "should_refuse": record.should_refuse,
        "refused": record.refused,
        "evaluation_failed": record.evaluation_failed,
        "values": values,
        "undefined": undefined,
    }


def _base_reason(
    record: QuestionRecord, relevant: frozenset[str], ranked: RankedList | None
) -> Undefined | None:
    if record.evaluation_failed:
        return Undefined.EVALUATION_FAILED
    if record.should_refuse:
        return Undefined.UNANSWERABLE
    if not relevant:
        return Undefined.UNLABELED
    if ranked is None:
        return Undefined.STAGE_MISSING
    return None


# --------------------------------------------------------------------------- #
# Aggregation
# --------------------------------------------------------------------------- #
def refusal_confusion(records: Sequence[QuestionRecord]) -> dict[str, Any]:
    """Refusal as a binary classifier; positive class = "should refuse"."""

    scored = [record for record in records if not record.evaluation_failed]
    tp = sum(r.should_refuse and r.refused for r in scored)
    fn = sum(r.should_refuse and not r.refused for r in scored)
    fp = sum(not r.should_refuse and r.refused for r in scored)
    tn = sum(not r.should_refuse and not r.refused for r in scored)

    def ratio(numerator: int, denominator: int) -> float | None:
        return numerator / denominator if denominator else None

    return {
        "true_refusal": tp,
        "missed_refusal": fn,
        "false_refusal": fp,
        "answered_answerable": tn,
        "n": len(scored),
        "excluded_evaluation_failed": len(records) - len(scored),
        "refusal_recall": ratio(tp, tp + fn),
        "refusal_precision": ratio(tp, tp + fp),
        "false_refusal_rate": ratio(fp, fp + tn),
        "missed_refusal_rate": ratio(fn, tp + fn),
        "accuracy": ratio(tp + tn, len(scored)),
    }


def aggregate(question_results: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Mean of each metric over questions where it is defined, with denominators."""

    names = sorted({name for result in question_results for name in result["values"]})
    metrics: dict[str, dict[str, Any]] = {}
    for name in names:
        defined = [
            float(result["values"][name])
            for result in question_results
            if result["values"].get(name) is not None
        ]
        reasons: dict[str, int] = {}
        for result in question_results:
            reason = result["undefined"].get(name)
            if reason is not None:
                reasons[reason] = reasons.get(reason, 0) + 1
        metrics[name] = {
            "mean": mean(defined) if defined else None,
            "n": len(defined),
            "undefined": reasons,
            "diagnostic_only": name.startswith("diagnostic."),
        }
    return {
        "metric_spec_version": METRIC_SPEC_VERSION,
        "question_count": len(question_results),
        "metrics": metrics,
    }
