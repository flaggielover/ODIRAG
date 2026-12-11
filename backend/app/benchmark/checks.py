"""Benchmark V2 quality checks: integrity, duplicates, leakage, template coupling, agreement.

All checks are deterministic and read-only. ``run_checks`` returns a JSON-able
report; ``errors`` are blocking (a release must not ship with them),
``warnings`` need a human decision.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from itertools import combinations
from typing import Any

from app.benchmark.schema import (
    FREEFORM_TEMPLATE,
    NON_INDEPENDENT_PROVENANCE,
    BenchmarkItem,
    Split,
    annotations_disagree,
)
from app.benchmark.splits import leakage_groups
from app.benchmark.text import jaccard, normalize, question_skeleton, shingles
from app.evaluation.statistics import cohen_kappa

NEAR_DUPLICATE_JACCARD = 0.85
TEMPLATE_MIN_FAMILY = 3

__all__ = ["CheckReport", "jaccard", "normalize", "question_skeleton", "run_checks"]


@dataclass
class CheckReport:
    errors: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[dict[str, Any]] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)

    def error(self, check: str, message: str, **details: Any) -> None:
        self.errors.append({"check": check, "message": message, **details})

    def warn(self, check: str, message: str, **details: Any) -> None:
        self.warnings.append({"check": check, "message": message, **details})

    def as_dict(self) -> dict[str, Any]:
        return {
            "passed": not self.errors,
            "error_count": len(self.errors),
            "warning_count": len(self.warnings),
            "errors": self.errors,
            "warnings": self.warnings,
            "stats": self.stats,
        }


def run_checks(
    items: Sequence[BenchmarkItem],
    *,
    near_duplicate_threshold: float = NEAR_DUPLICATE_JACCARD,
) -> CheckReport:
    report = CheckReport()
    _integrity(items, report)
    _duplicates(items, report, near_duplicate_threshold)
    _leakage(items, report, near_duplicate_threshold)
    _template_coupling(items, report)
    _agreement(items, report)
    report.stats["item_count"] = len(items)
    report.stats["splits"] = dict(sorted(Counter(item.split.value for item in items).items()))
    report.stats["provenance"] = dict(
        sorted(Counter(item.provenance.value for item in items).items())
    )
    report.stats["independent_test_items"] = sum(
        item.split is Split.TEST and item.provenance not in NON_INDEPENDENT_PROVENANCE
        for item in items
    )
    return report


def _integrity(items: Sequence[BenchmarkItem], report: CheckReport) -> None:
    counts = Counter(item.item_id for item in items)
    for item_id, count in sorted(counts.items()):
        if count > 1:
            report.error("integrity", "duplicate item_id", item_id=item_id, count=count)
    known = set(counts)
    for item in items:
        if item.variant_of is not None and item.variant_of not in known:
            report.error(
                "integrity",
                "variant_of references an unknown item",
                item_id=item.item_id,
                variant_of=item.variant_of,
            )
        if not item.should_refuse and not item.evidence_chunk_ids:
            report.warn("integrity", "answerable item without evidence", item_id=item.item_id)
        if not item.should_refuse and not item.expected_answer_points:
            report.warn("integrity", "answerable item without answer points", item_id=item.item_id)
        if item.should_refuse and item.evidence_chunk_ids:
            report.warn(
                "integrity",
                "should_refuse item lists evidence; check the label",
                item_id=item.item_id,
            )


def _duplicates(items: Sequence[BenchmarkItem], report: CheckReport, threshold: float) -> None:
    by_text: dict[str, list[str]] = defaultdict(list)
    for item in items:
        by_text[normalize(item.question)].append(item.item_id)
    exact_groups = [ids for ids in by_text.values() if len(ids) > 1]
    for ids in exact_groups:
        report.error("duplicates", "identical normalized questions", item_ids=sorted(ids))
    pairs = _near_duplicate_pairs(items, threshold)
    for left, right, score in pairs:
        report.warn(
            "duplicates",
            "near-duplicate questions",
            item_ids=[left.item_id, right.item_id],
            jaccard=round(score, 3),
        )
    duplicated = {item_id for ids in exact_groups for item_id in ids}
    duplicated.update(item.item_id for pair in pairs for item in pair[:2])
    report.stats["duplicates"] = {
        "exact_groups": len(exact_groups),
        "near_duplicate_pairs": len(pairs),
        "items_involved": len(duplicated),
        "duplicate_rate": len(duplicated) / len(items) if items else 0.0,
        "threshold": threshold,
    }


def _near_duplicate_pairs(
    items: Sequence[BenchmarkItem], threshold: float
) -> list[tuple[BenchmarkItem, BenchmarkItem, float]]:
    shingled = [(item, shingles(item.question)) for item in items]
    pairs: list[tuple[BenchmarkItem, BenchmarkItem, float]] = []
    for (left, left_set), (right, right_set) in combinations(shingled, 2):
        if normalize(left.question) == normalize(right.question):
            continue
        score = jaccard(left_set, right_set)
        if score >= threshold:
            pairs.append((left, right, score))
    return pairs


def _leakage(items: Sequence[BenchmarkItem], report: CheckReport, threshold: float) -> None:
    families = _variant_families(items)
    findings: Counter[str] = Counter()

    def check_groups(kind: str, groups: dict[str, set[tuple[str, str]]]) -> None:
        for key, members in sorted(groups.items()):
            splits = {split for split, _ in members}
            if len(splits) > 1:
                findings[kind] += 1
                report.error(
                    "leakage",
                    f"{kind} spans multiple splits",
                    key=key,
                    splits=sorted(splits),
                    item_ids=sorted(item_id for _, item_id in members)[:20],
                )

    documents: dict[str, set[tuple[str, str]]] = defaultdict(set)
    templates: dict[str, set[tuple[str, str]]] = defaultdict(set)
    variants: dict[str, set[tuple[str, str]]] = defaultdict(set)
    for item in items:
        member = (item.split.value, item.item_id)
        for document_id in item.source_document_ids:
            documents[document_id].add(member)
        if item.template_family != FREEFORM_TEMPLATE:
            templates[item.template_family].add(member)
        variants[families[item.item_id]].add(member)
    check_groups("source document", documents)
    check_groups("template family", templates)
    check_groups("variant family", variants)
    for left, right, score in _near_duplicate_pairs(items, threshold):
        if left.split is not right.split:
            findings["near-duplicate"] += 1
            report.error(
                "leakage",
                "near-duplicate questions in different splits",
                item_ids=[left.item_id, right.item_id],
                splits=[left.split.value, right.split.value],
                jaccard=round(score, 3),
            )
    report.stats["leakage"] = dict(sorted(findings.items()))
    sizes = sorted(
        (len(members) for members in leakage_groups(items, threshold).values()), reverse=True
    )
    # Items in one group share a document, template or variant family and are
    # not independent observations: this is the effective sample size bound.
    report.stats["independence"] = {
        "groups": len(sizes),
        "largest_group": sizes[0] if sizes else 0,
        "singleton_groups": sum(size == 1 for size in sizes),
    }


def _variant_families(items: Sequence[BenchmarkItem]) -> dict[str, str]:
    """Map each item to the root of its ``variant_of`` chain (cycle-safe)."""

    parent = {item.item_id: item.variant_of for item in items}
    roots: dict[str, str] = {}
    for item_id in parent:
        seen: list[str] = []
        current = item_id
        while parent.get(current) and current not in seen:
            seen.append(current)
            current = str(parent[current])
        roots[item_id] = current
    return roots


def _template_coupling(items: Sequence[BenchmarkItem], report: CheckReport) -> None:
    """How much of the set is template-generated, and do templates predict labels?

    ``label_purity`` is the share of templated items whose should_refuse label
    equals the majority label of their template. A value near 1.0 with both
    labels present in the data means a system can learn the template instead
    of the evidence (audit finding D-03 on the legacy set).
    """

    skeletons: dict[str, list[BenchmarkItem]] = defaultdict(list)
    for item in items:
        skeletons[question_skeleton(item.question)].append(item)
    templated = {
        skeleton: members
        for skeleton, members in skeletons.items()
        if len(members) >= TEMPLATE_MIN_FAMILY
    }
    templated_items = [item for members in templated.values() for item in members]
    pure = 0
    phenomenon_pure = 0
    for members in templated.values():
        majority = Counter(item.should_refuse for item in members).most_common(1)[0][1]
        pure += majority
        phenomenon_pure += Counter(
            tuple(sorted(phenomenon.value for phenomenon in item.phenomena)) for item in members
        ).most_common(1)[0][1]
    refusal_templates = [
        skeleton
        for skeleton, members in templated.items()
        if all(item.should_refuse for item in members)
    ]
    share = len(templated_items) / len(items) if items else 0.0
    templated_labels = sorted({item.should_refuse for item in templated_items})
    report.stats["template_coupling"] = {
        "skeleton_count": len(skeletons),
        "templated_skeletons": len(templated),
        "templated_item_share": share,
        # Only meaningful when templated items carry both labels.
        "label_purity": (pure / len(templated_items) if len(templated_labels) > 1 else None),
        "templated_should_refuse_values": templated_labels,
        # 1.0 = the template alone determines the phenomenon tags, i.e. per-
        # phenomenon scores are per-template scores.
        "phenomenon_purity": (phenomenon_pure / len(templated_items) if templated_items else None),
        "refusal_only_templates": len(refusal_templates),
        "top_skeletons": [
            {"skeleton": skeleton, "items": len(members)}
            for skeleton, members in sorted(
                templated.items(), key=lambda entry: (-len(entry[1]), entry[0])
            )[:10]
        ],
    }
    if share >= 0.5:
        report.warn(
            "template_coupling",
            "most questions come from a few templates; scores may reflect template "
            "matching rather than evidence use",
            templated_item_share=round(share, 3),
        )
    if refusal_templates:
        report.warn(
            "template_coupling",
            "templates whose every item is should_refuse: the wording reveals the label",
            skeletons=refusal_templates[:10],
        )


def _agreement(items: Sequence[BenchmarkItem], report: CheckReport) -> None:
    pairs_refuse: list[tuple[bool, bool]] = []
    pairs_verdict: list[tuple[str, str]] = []
    disagreements: list[str] = []
    unadjudicated: list[str] = []
    for item in items:
        if len(item.annotations) < 2:
            continue
        first, second = item.annotations[0], item.annotations[1]
        pairs_refuse.append((first.should_refuse, second.should_refuse))
        pairs_verdict.append((first.verdict, second.verdict))
        if annotations_disagree(item.annotations):
            disagreements.append(item.item_id)
            if item.adjudication is None:
                unadjudicated.append(item.item_id)
    stats: dict[str, Any] = {
        "double_annotated_items": len(pairs_refuse),
        "disagreement_items": len(disagreements),
        "unadjudicated_disagreements": len(unadjudicated),
        "kappa_should_refuse": _kappa(pairs_refuse),
        "kappa_verdict": _kappa(pairs_verdict),
    }
    report.stats["agreement"] = stats
    if unadjudicated:
        report.warn(
            "agreement",
            "annotator disagreements without adjudication",
            item_ids=unadjudicated[:50],
        )
    if not pairs_refuse:
        report.warn("agreement", "no double-annotated items: agreement cannot be measured")


def _kappa(pairs: Iterable[tuple[Any, Any]]) -> float | None:
    collected = list(pairs)
    if not collected:
        return None
    first = [left for left, _ in collected]
    second = [right for _, right in collected]
    try:
        return cohen_kappa(first, second)
    except ValueError:
        return None
