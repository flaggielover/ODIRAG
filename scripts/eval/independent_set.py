"""Independent human test set (IHS): authoring template, isolation checks, sealing.

The IHS is the evaluation set that ODIRAG has never had: questions written by people from
documents the development process has not seen, labelled by two further people, adjudicated
where they disagree, and kept away from whoever tunes the system until it is scored. The plan is
``docs/v2/INDEPENDENT_EVALUATION_PLAN.md``; the rules for authors and annotators are
``docs/v2/ANNOTATION_GUIDELINES.md``.

This tool does not write, label or adjudicate anything. Items are ``BenchmarkItem`` records
(``app.benchmark.schema``) and go through the existing annotation workflow of
``scripts/eval/benchmark_v2.py`` (``annotation-packet`` -> ``merge-annotations`` ->
``adjudication-packet`` -> ``apply-adjudications``). This tool adds what that workflow does
not cover for an independent set:

``template``  write an authoring template, an author-registry template, the formal
              stratification plan and the pilot plan.
``check``     IHS rules on top of the schema: provenance is ``human_authored``; the author is
              never an annotator or the adjudicator; source documents and document families
              are not in the development exposure lists; questions are not near-duplicates
              of exposed questions or of each other; template families are not shared with
              exposed items; documents are published on or after the cut-off date; strata
              are filled; annotation records are complete and postdate the registered
              question.
``seal``      for a set that passes the rules of its tier: move every item to ``test``, write
              the sealed file (private), a public commitment (counts, salted hashes and the
              SHA-256 of the protocol, plan, exposure lists and author registry; no text) and
              the private salts.
``verify``    check a revealed sealed file against a commitment and its salts, and, when the
              bound files are given, that they are the files the commitment names.

Three modes keep development flexible without letting it pass for acceptance:

``dev``    (``check`` default) warnings only for missing inputs and strata; never sealable.
``pilot``  a 30-50 item human pilot (``--mode pilot`` / ``seal --tier pilot``): human authors,
           two annotators and the exposure lists are required, strata follow the small pilot
           plan. The commitment says ``"formal_acceptance": false``; a pilot result is never
           an acceptance result.
``final``  (``--final`` / ``seal --tier formal``): every rule, every input file, a non-empty
           set and the formal plan. Nothing can be skipped (``--no-plan`` is refused).

What a commitment proves, and what it does not: the hashes show that the sealed items and the
bound protocol, plan and exposure lists were not changed after sealing. They do not show that
the authors and annotators are real, distinct people, or that they worked independently; that
rests on the organisational process in ``INDEPENDENT_EVALUATION_PLAN.md`` and on the people who
sign the evaluation record. Nothing here calls a model or the network. Run from the repository
root::

    PYTHONPATH=backend python scripts/eval/independent_set.py check --final --items ihs.jsonl \
        --authors authors.jsonl --exposed-documents exposed_docs.txt \
        --exposed-families exposed_families.txt \
        --exposed-questions data/evaluation/v2/candidate_v1_1/items.jsonl --cutoff 2026-09-01 \
        --protocol docs/v2/INDEPENDENT_EVALUATION_PLAN.md
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import secrets
import sys
import tempfile
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from itertools import combinations
from pathlib import Path
from typing import Any

from app.benchmark.schema import (
    BenchmarkItem,
    ItemStatus,
    Provenance,
    Split,
    annotator_key,
    items_to_jsonl,
)
from app.benchmark.text import jaccard, normalize, question_skeleton, shingles

SCHEMA = "odirag-ihs-commitment-v3"
DEFAULT_NEAR_DUPLICATE = 0.6
# Formal batch size allowed by INDEPENDENT_EVALUATION_PLAN.md §4 (150, adjustable within
# 100-200). A formal plan may move quota between strata but no stratum may fall below
# FORMAL_QUOTA_FLOOR of its proportional share of the default plan; every stratum of the
# default plan must be present and each dimension must add up to the total.
FORMAL_MIN_TOTAL = 100
FORMAL_MAX_TOTAL = 200
FORMAL_QUOTA_FLOOR = 0.75
PILOT_MIN_TOTAL = 30
PILOT_MAX_TOTAL = 50
PRIVATE_MODE = 0o600
PUBLIC_MODE = 0o644
FREEFORM = "freeform"
MODES = ("dev", "pilot", "final")
TIERS = {"pilot": "pilot", "formal": "final"}
LIMITATIONS = (
    "Hashes prove the sealed items and bound files were not altered after sealing. They do not "
    "prove that authors, annotators and adjudicators are real, distinct people or that they "
    "worked independently."
)

# Default first-batch plan (150 items). Strata are (question_type, expected_behavior) pairs;
# the plan document explains the numbers. A sealed set (``--final``) must meet the plan's
# absolute numbers; a batch in progress is compared with its proportional share, rounded up,
# and only warned about.
DEFAULT_PLAN: dict[str, Any] = {
    "total": 150,
    "question_type": {
        "fact_lookup": 25,
        "multi_evidence": 18,
        "comparison": 12,
        "temporal": 22,
        "subject_identification": 12,
        "condition": 14,
        "exception": 10,
        "conflict": 7,
        "unanswerable": 30,
    },
    "expected_behavior": {
        "answer": 99,
        "refuse": 30,
        "correct_premise": 9,
        "answer_with_uncertainty": 12,
    },
    "min_distinct_documents": 60,
    "min_multi_document_items": 25,
}

# Human pilot (30-50 items): calibrates the guidelines and the workload estimate before the
# formal batch. Minimums only; its results are reported as a pilot, never as acceptance.
PILOT_PLAN: dict[str, Any] = {
    "total": 30,
    "max_total": 50,
    "question_type": {
        "fact_lookup": 4,
        "multi_evidence": 3,
        "comparison": 2,
        "temporal": 4,
        "condition": 2,
        "exception": 2,
        "unanswerable": 6,
    },
    "expected_behavior": {"answer": 18, "refuse": 6},
    "min_distinct_documents": 12,
    "min_multi_document_items": 4,
}


@dataclass(frozen=True)
class Author:
    """One row of the private author registry."""

    author_id: str
    authored_at: datetime | None = None
    question_sha256: str | None = None


def question_sha256(question: str) -> str:
    return hashlib.sha256(question.encode("utf-8")).hexdigest()


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def plan_sha256(plan: Mapping[str, Any]) -> str:
    """Digest of the parsed plan, so formatting changes do not matter but numbers do."""

    canonical = json.dumps(
        plan, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def validate_plan(plan: Any, mode: str) -> list[str]:
    """Why ``plan`` may not be used in ``mode`` (empty: it may).

    ``dev`` takes any well-formed plan, so test and exploratory plans stay possible there.
    ``pilot`` may only raise the pilot minimums. ``final`` must keep the formal design: a
    total within 100-200, every stratum of the default plan, each dimension summing to the
    total, no stratum below its floor and the document minimums scaled with the total.
    """

    if not isinstance(plan, dict):
        return ["plan must be a JSON object"]
    problems: list[str] = []
    for key in ("total", "min_distinct_documents", "min_multi_document_items"):
        if not _int(plan.get(key)):
            problems.append(f"plan.{key} must be a non-negative integer")
    for dimension in ("question_type", "expected_behavior"):
        quotas = plan.get(dimension)
        if not isinstance(quotas, dict) or not all(_int(v) for v in quotas.values()):
            problems.append(f"plan.{dimension} must map names to non-negative integers")
    if "max_total" in plan and not _int(plan["max_total"]):
        problems.append("plan.max_total must be a non-negative integer")
    if problems or mode == "dev":
        return problems
    total = plan["total"]
    if mode == "pilot":
        maximum = plan.get("max_total")
        if not PILOT_MIN_TOTAL <= total <= PILOT_MAX_TOTAL:
            problems.append(
                f"pilot total {total} outside {PILOT_MIN_TOTAL}-{PILOT_MAX_TOTAL}"
            )
        if maximum is None or not total <= maximum <= PILOT_MAX_TOTAL:
            problems.append(
                f"pilot max_total must be between total and {PILOT_MAX_TOTAL}"
            )
        reference = PILOT_PLAN
        for dimension in ("question_type", "expected_behavior"):
            for name, wanted in reference[dimension].items():
                if plan[dimension].get(name, 0) < wanted:
                    problems.append(
                        f"pilot {dimension}={name} below the pilot minimum {wanted}"
                    )
        for key in ("min_distinct_documents", "min_multi_document_items"):
            if plan[key] < reference[key]:
                problems.append(f"pilot {key} below the pilot minimum {reference[key]}")
        return problems
    if not FORMAL_MIN_TOTAL <= total <= FORMAL_MAX_TOTAL:
        problems.append(
            f"formal total {total} outside {FORMAL_MIN_TOTAL}-{FORMAL_MAX_TOTAL}"
        )
    if plan.get("max_total", total) != total:
        problems.append("a formal plan has no max_total other than its total")
    scale = total / DEFAULT_PLAN["total"]
    for dimension in ("question_type", "expected_behavior"):
        quotas, reference = plan[dimension], DEFAULT_PLAN[dimension]
        missing = sorted(set(reference) - set(quotas))
        unknown = sorted(set(quotas) - set(reference))
        if missing:
            problems.append(f"formal {dimension} lacks strata {missing}")
        if unknown:
            problems.append(f"formal {dimension} has unknown strata {unknown}")
        if sum(quotas.values()) != total:
            problems.append(
                f"formal {dimension} sums to {sum(quotas.values())}, not {total}"
            )
        for name, default in reference.items():
            floor = max(1, math.floor(default * scale * FORMAL_QUOTA_FLOOR))
            if name in quotas and quotas[name] < floor:
                problems.append(
                    f"formal {dimension}={name} quota {quotas[name]} < floor {floor}"
                )
    for key in ("min_distinct_documents", "min_multi_document_items"):
        floor = math.ceil(DEFAULT_PLAN[key] * scale)
        if plan[key] < floor:
            problems.append(f"formal {key} {plan[key]} < {floor}")
    return problems


def entry_key(item_id: str, salt: str) -> str:
    """Opaque public key of one item: item ids never appear in the commitment."""

    return hashlib.sha256(f"{salt}\nitem_id\n{item_id}".encode()).hexdigest()[:32]


def commitment_sha256(published: Mapping[str, Any]) -> str:
    """Digest of every field of a commitment except itself (tier, mode, bindings, plan ...)."""

    body = {
        key: value for key, value in published.items() if key != "commitment_sha256"
    }
    canonical = json.dumps(
        body, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass
class Report:
    errors: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[dict[str, Any]] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)

    def error(self, check: str, message: str, **details: Any) -> None:
        self.errors.append({"check": check, "message": message, **details})

    def warn(self, check: str, message: str, **details: Any) -> None:
        self.warnings.append({"check": check, "message": message, **details})

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": not self.errors,
            "errors": self.errors,
            "warnings": self.warnings,
            "stats": self.stats,
        }


def read_items(path: Path, report: Report) -> list[BenchmarkItem]:
    items: list[BenchmarkItem] = []
    for number, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        if not line.strip():
            continue
        try:
            items.append(BenchmarkItem.model_validate_json(line))
        except ValueError as exc:
            first = str(exc).splitlines()[0]
            report.error("schema", f"{path.name}:{number}: {first}", line=number)
    return items


def read_authors(path: Path | None, report: Report) -> dict[str, Author]:
    """``{item_id: Author}``; a repeated item id is an identity conflict, not an overwrite."""

    if path is None:
        return {}
    authors: dict[str, Author] = {}
    for number, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            item_id, author = str(row["item_id"]), str(row["author_id"])
            stamp = row.get("authored_at")
            authored_at = datetime.fromisoformat(stamp) if stamp else None
            digest = row.get("question_sha256")
        except (ValueError, KeyError, TypeError, AttributeError):
            report.error(
                "authors",
                f"{path.name}:{number}: needs item_id and author_id "
                "(authored_at must be ISO 8601)",
            )
            continue
        if not annotator_key(author):
            report.error("authors", f"{path.name}:{number}: blank author_id")
            continue
        if item_id in authors:
            report.error(
                "authors",
                f"{path.name}:{number}: {item_id} is registered more than once",
                item_id=item_id,
            )
            continue
        authors[item_id] = Author(author, authored_at, str(digest) if digest else None)
    return authors


def read_exposed_questions(
    paths: Sequence[Path], report: Report | None = None, *, strict: bool = False
) -> list[tuple[str, str, str]]:
    """(source, question, template family) of every development item.

    A line that is not a JSON object with a non-empty ``question`` would silently shrink the
    comparison. With ``strict`` (sealable modes) it is an error naming file and line - never
    the line's text; otherwise a warning.
    """

    exposed: list[tuple[str, str, str]] = []
    for path in paths:
        for number, line in enumerate(
            path.read_text(encoding="utf-8").splitlines(), start=1
        ):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                row = None
            question = row.get("question") if isinstance(row, dict) else None
            if not (isinstance(question, str) and question.strip()):
                if report is not None:
                    (report.error if strict else report.warn)(
                        "question_isolation",
                        f"{path.name}:{number}: not a JSON object with a non-empty question",
                        line=number,
                    )
                continue
            family = row.get("template_family") or FREEFORM  # type: ignore[union-attr]
            exposed.append((path.name, question, str(family)))
    return exposed


def read_lines(path: Path | None) -> set[str]:
    if path is None:
        return set()
    return {
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    }


def _documents(item: BenchmarkItem) -> set[str]:
    spans = {span.document_id for span in item.evidence_spans or []}
    return set(item.source_document_ids) | spans


def _as_author(value: str | Author) -> Author:
    return value if isinstance(value, Author) else Author(value)


def check_items(
    items: Sequence[BenchmarkItem],
    report: Report,
    *,
    authors: Mapping[str, str | Author],
    exposed_documents: set[str],
    exposed_questions: Sequence[tuple[str, str, str]],
    cutoff: date | None,
    near_duplicate: float,
    plan: dict[str, Any] | None,
    final: bool = False,
    mode: str | None = None,
    exposed_families: set[str] | None = None,
) -> None:
    mode = mode or ("final" if final else "dev")
    if mode not in MODES:
        raise ValueError(f"unknown mode {mode!r}")
    final = mode == "final"
    strict = mode != "dev"  # pilot and final: an unsealable condition is an error
    registry = {item_id: _as_author(value) for item_id, value in authors.items()}
    families = exposed_families or set()
    if strict and not items:
        report.error(
            "empty_set", "no items: an empty set cannot be checked for sealing"
        )

    ids = Counter(item.item_id for item in items)
    for item_id, count in ids.items():
        if count > 1:
            report.error(
                "unique_id", f"{item_id} appears {count} times", item_id=item_id
            )
    questions: dict[str, str] = {}
    for item in items:
        key = normalize(item.question)
        if key in questions and questions[key] != item.item_id:
            (report.error if strict else report.warn)(
                "duplicate_question",
                f"{item.item_id}: same question as {questions[key]}",
                items=[questions[key], item.item_id],
            )
        questions.setdefault(key, item.item_id)
    if strict:
        known = set(ids)
        for item_id in sorted(set(registry) - known):
            report.error(
                "authors",
                f"{item_id}: registered author for an item that is not in the set",
                item_id=item_id,
            )

    for item in items:
        prefix = item.item_id
        if item.provenance is not Provenance.HUMAN_AUTHORED:
            report.error(
                "provenance",
                f"{prefix}: provenance is {item.provenance.value}; the IHS takes "
                "human_authored items only",
                item_id=prefix,
            )
        record = registry.get(item.item_id)
        if (strict or registry) and record is None:
            report.error("authors", f"{prefix}: no author recorded", item_id=prefix)
        if record is not None and final:
            _authoring_record(item, record, report)
        if strict:
            _annotation_record(item, record, report)
        if record is not None:
            author = record.author_id
            author_key = annotator_key(author)
            if any(
                annotator_key(a.annotator_id) == author_key for a in item.annotations
            ):
                report.error(
                    "independence", f"{prefix}: the author annotated it", item_id=prefix
                )
            if (
                item.adjudication is not None
                and annotator_key(item.adjudication.adjudicator_id) == author_key
            ):
                report.error(
                    "independence",
                    f"{prefix}: the author adjudicated it",
                    item_id=prefix,
                )
        overlap = sorted(_documents(item) & exposed_documents)
        if overlap:
            report.error(
                "document_isolation",
                f"{prefix}: cites documents seen in development",
                item_id=prefix,
                documents=overlap,
            )
        if item.document_family is not None and item.document_family in families:
            report.error(
                "family_isolation",
                f"{prefix}: document family {item.document_family} was seen in development",
                item_id=prefix,
            )
        if final and item.document_family is None and _documents(item):
            report.error(
                "family_isolation",
                f"{prefix}: document_family missing; family isolation cannot be shown",
                item_id=prefix,
            )
        if not _documents(item) and not item.should_refuse:
            report.error(
                "evidence", f"{prefix}: answerable item names no source document"
            )
        if cutoff is not None:
            if item.published_on is None:
                (report.error if final and _documents(item) else report.warn)(
                    "temporal_split", f"{prefix}: published_on missing", item_id=prefix
                )
            elif date.fromisoformat(item.published_on) < cutoff:
                report.error(
                    "temporal_split",
                    f"{prefix}: published {item.published_on}, before the cut-off "
                    f"{cutoff.isoformat()}",
                    item_id=prefix,
                )
        if strict and item.status is not ItemStatus.ACCEPTED:
            report.error(
                "status",
                f"{prefix}: status {item.status.value}, not accepted",
                item_id=prefix,
            )
        if strict and item.expected_behavior is None:
            report.error(
                "labels", f"{prefix}: expected_behavior missing", item_id=prefix
            )
        if strict and item.question_type is None:
            report.error("labels", f"{prefix}: question_type missing", item_id=prefix)

    _near_duplicates(items, exposed_questions, report, near_duplicate)
    _families(items, exposed_questions, report)
    _strata(items, report, plan, strict)


def _authoring_record(item: BenchmarkItem, record: Author, report: Report) -> None:
    """Formal sets register when and which text the author handed to the annotators."""

    prefix = item.item_id
    if record.authored_at is None or record.question_sha256 is None:
        report.error(
            "authors",
            f"{prefix}: the author registry needs authored_at and question_sha256",
            item_id=prefix,
        )
        return
    if record.question_sha256 != question_sha256(item.question):
        report.error(
            "stale_annotation",
            f"{prefix}: the question differs from the registered text; annotations made on "
            "the registered text no longer apply",
            item_id=prefix,
        )


def _annotation_record(
    item: BenchmarkItem, record: Author | None, report: Report
) -> None:
    prefix = item.item_id
    stamps: list[datetime] = []
    for annotation in item.annotations:
        if annotation.annotated_at is None:
            report.error(
                "annotation_record",
                f"{prefix}: annotation by {annotation.annotator_id} has no annotated_at",
                item_id=prefix,
            )
            continue
        stamps.append(annotation.annotated_at)
        if (
            record is not None
            and record.authored_at is not None
            and _naive(annotation.annotated_at) < _naive(record.authored_at)
        ):
            report.error(
                "stale_annotation",
                f"{prefix}: annotated before the question was registered",
                item_id=prefix,
            )
    adjudication = item.adjudication
    if adjudication is not None:
        if adjudication.adjudicated_at is None:
            report.error(
                "annotation_record",
                f"{prefix}: adjudication has no adjudicated_at",
                item_id=prefix,
            )
        elif stamps and _naive(adjudication.adjudicated_at) < max(map(_naive, stamps)):
            report.error(
                "annotation_record",
                f"{prefix}: adjudicated before the annotations it settles",
                item_id=prefix,
            )


def _naive(value: datetime) -> datetime:
    return (
        value.replace(tzinfo=None)
        if value.tzinfo is None
        else value.astimezone().replace(tzinfo=None)
    )


def _near_duplicates(
    items: Sequence[BenchmarkItem],
    exposed: Sequence[tuple[str, str, str]],
    report: Report,
    threshold: float,
) -> None:
    exposed_sets = [
        (source, shingles(question), normalize(question))
        for source, question, _ in exposed
    ]
    exposed_skeletons = {
        normalize(question_skeleton(question)) for _, question, _ in exposed
    }
    shingled = [(item, shingles(item.question)) for item in items]
    for item, item_set in shingled:
        normal = normalize(item.question)
        if normalize(question_skeleton(item.question)) in exposed_skeletons:
            report.error(
                "template_leak",
                f"{item.item_id}: same question skeleton as a development item",
                item_id=item.item_id,
            )
        for source, other, other_normal in exposed_sets:
            score = 1.0 if normal == other_normal else jaccard(item_set, other)
            if score >= threshold:
                report.error(
                    "near_duplicate_exposed",
                    f"{item.item_id}: {score:.2f} similar to a question in {source}",
                    item_id=item.item_id,
                    score=round(score, 3),
                )
                break
    for (left, left_set), (right, right_set) in combinations(shingled, 2):
        score = jaccard(left_set, right_set)
        if score >= threshold:
            report.warn(
                "near_duplicate_internal",
                f"{left.item_id} and {right.item_id} are {score:.2f} similar",
                items=[left.item_id, right.item_id],
                score=round(score, 3),
            )


def _families(
    items: Sequence[BenchmarkItem],
    exposed: Sequence[tuple[str, str, str]],
    report: Report,
) -> None:
    exposed_families = {family for _, _, family in exposed if family != FREEFORM}
    for item in items:
        if (
            item.template_family != FREEFORM
            and item.template_family in exposed_families
        ):
            report.error(
                "template_family",
                f"{item.item_id}: template family {item.template_family} is used in development",
                item_id=item.item_id,
            )
    families = Counter(
        item.template_family for item in items if item.template_family != FREEFORM
    )
    for family, count in families.items():
        if count > 3:
            report.warn(
                "template_family", f"{family} has {count} items; keep families small"
            )


def _strata(
    items: Sequence[BenchmarkItem],
    report: Report,
    plan: dict[str, Any] | None,
    final: bool,
) -> None:
    """``final`` here means "a sealable mode" (pilot or formal): shortfalls are errors."""

    types = Counter(
        item.question_type.value if item.question_type else "unset" for item in items
    )
    behaviors = Counter(
        item.expected_behavior.value if item.expected_behavior else "unset"
        for item in items
    )
    documents = set().union(*(_documents(item) for item in items)) if items else set()
    multi = sum(1 for item in items if len(_documents(item)) > 1)
    report.stats.update(
        {
            "items": len(items),
            "question_type": dict(sorted(types.items())),
            "expected_behavior": dict(sorted(behaviors.items())),
            "distinct_documents": len(documents),
            "multi_document_items": multi,
            "provenance": dict(Counter(item.provenance.value for item in items)),
            "status": dict(Counter(item.status.value for item in items)),
        }
    )
    if plan is None or not items:
        return
    scale = 1.0 if final else len(items) / plan["total"]

    def needed(wanted: int) -> int:
        return wanted if final else math.ceil(wanted * scale)

    shortfalls: list[str] = []
    if final and len(items) < plan["total"]:
        shortfalls.append(f"items {len(items)} < {plan['total']}")
    if final and "max_total" in plan and len(items) > plan["max_total"]:
        shortfalls.append(f"items {len(items)} > {plan['max_total']} (pilot size)")
    for dimension, counts in (
        ("question_type", types),
        ("expected_behavior", behaviors),
    ):
        for name, wanted in plan[dimension].items():
            if counts.get(name, 0) < needed(wanted):
                shortfalls.append(
                    f"{dimension}={name}: {counts.get(name, 0)} < {needed(wanted)}"
                )
    if len(documents) < needed(plan["min_distinct_documents"]):
        shortfalls.append(f"distinct documents {len(documents)}")
    if multi < needed(plan["min_multi_document_items"]):
        shortfalls.append(f"multi-document items {multi}")
    for shortfall in shortfalls:
        (report.error if final else report.warn)("strata", f"below plan: {shortfall}")


def item_digest(item: BenchmarkItem, salt: str) -> str:
    canonical = json.dumps(
        item.model_dump(mode="json", exclude_none=True),
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(f"{salt}\n{canonical}".encode()).hexdigest()


def _counts(items: Sequence[BenchmarkItem]) -> tuple[dict[str, int], dict[str, int]]:
    types = Counter(item.question_type.value for item in items if item.question_type)
    behaviors = Counter(
        item.expected_behavior.value for item in items if item.expected_behavior
    )
    return dict(sorted(types.items())), dict(sorted(behaviors.items()))


def _rows(
    items: Sequence[BenchmarkItem], salts: Mapping[str, str]
) -> list[tuple[str, str]]:
    return sorted(
        (
            entry_key(item.item_id, salts[item.item_id]),
            item_digest(item, salts[item.item_id]),
        )
        for item in items
    )


def _set_digest(rows: Sequence[tuple[str, str]]) -> str:
    return hashlib.sha256("\n".join(f"{k} {d}" for k, d in rows).encode()).hexdigest()


def commitment(
    items: Sequence[BenchmarkItem],
    salts: dict[str, str],
    *,
    tier: str,
    bindings: dict[str, Any],
    plan: dict[str, Any],
) -> dict[str, Any]:
    """The public record of a sealed set: counts, salted digests, plan and bindings, no text.

    Item ids are replaced by salted keys (an id may be free text naming a person or topic).
    ``commitment_sha256`` covers every other field, so a changed tier, mode, cut-off, binding
    or plan is detected; replacing the whole file is detected only against a copy of that
    digest kept independently of the file (the evaluation record).
    """

    rows = _rows(items, salts)
    types, behaviors = _counts(items)
    published: dict[str, Any] = {
        "schema": SCHEMA,
        "tier": tier,
        "mode": TIERS[tier],
        "formal_acceptance": tier == "formal",
        "limitations": LIMITATIONS,
        "bindings": bindings,
        "plan": plan,
        "items": len(rows),
        "set_sha256": _set_digest(rows),
        "question_type": types,
        "expected_behavior": behaviors,
        "item_sha256": dict(rows),
    }
    published["commitment_sha256"] = commitment_sha256(published)
    return published


def seal(items: Sequence[BenchmarkItem]) -> tuple[list[BenchmarkItem], dict[str, str]]:
    sealed = [item.model_copy(update={"split": Split.TEST}) for item in items]
    # Re-validate: moving to test triggers the promotion rules of the schema.
    sealed = [BenchmarkItem.model_validate(item.model_dump()) for item in sealed]
    salts = {item.item_id: secrets.token_hex(16) for item in sealed}
    return sealed, salts


REQUIRED_BINDINGS = {
    "pilot": (
        "tool_sha256",
        "plan_sha256",
        "authors",
        "exposed_documents",
        "exposed_questions",
    ),
    "final": (
        "tool_sha256",
        "plan_sha256",
        "authors",
        "exposed_documents",
        "exposed_families",
        "exposed_questions",
        "protocol",
        "cutoff",
    ),
}


def _metadata_problems(published: Mapping[str, Any]) -> list[str]:
    """Tier, mode, acceptance flag, plan and required bindings must agree with each other."""

    tier = published.get("tier")
    if tier not in TIERS:
        return [f"unknown tier {tier!r}"]
    mode = TIERS[tier]
    bindings = published.get("bindings")
    if not isinstance(bindings, dict):
        return ["bindings missing"]
    problems: list[str] = []
    if published.get("mode") != mode or bindings.get("mode") != mode:
        problems.append(
            f"tier {tier} requires mode {mode} in the commitment and its bindings"
        )
    if published.get("formal_acceptance") is not (tier == "formal"):
        problems.append(f"formal_acceptance must be {tier == 'formal'} for tier {tier}")
    for name in REQUIRED_BINDINGS[mode]:
        if not bindings.get(name):
            problems.append(f"required binding {name} missing or empty")
    if mode == "final":
        problems += _final_binding_problems(bindings)
    plan = published.get("plan")
    if plan_sha256(plan if isinstance(plan, dict) else {}) != bindings.get(
        "plan_sha256"
    ):
        problems.append("plan differs from plan_sha256")
    plan_problems = validate_plan(plan, mode)
    problems += [f"plan: {problem}" for problem in plan_problems]
    if not plan_problems and isinstance(plan, dict):
        problems += _quota_problems(published, plan, mode)
    return problems


def _final_binding_problems(bindings: Mapping[str, Any]) -> list[str]:
    problems: list[str] = []
    try:
        date.fromisoformat(str(bindings.get("cutoff")))
    except ValueError:
        problems.append("binding cutoff is not a date")
    threshold = bindings.get("near_duplicate")
    if not isinstance(threshold, (int, float)) or threshold > DEFAULT_NEAR_DUPLICATE:
        problems.append("binding near_duplicate missing or relaxed")
    return problems


def _quota_problems(
    published: Mapping[str, Any], plan: dict[str, Any], mode: str
) -> list[str]:
    problems: list[str] = []
    count = published.get("items")
    maximum = (
        plan.get("max_total", plan["total"]) if mode == "pilot" else FORMAL_MAX_TOTAL
    )
    if not isinstance(count, int) or not plan["total"] <= count <= maximum:
        problems.append(f"{count} items outside the plan ({plan['total']}-{maximum})")
    for dimension in ("question_type", "expected_behavior"):
        counts = published.get(dimension) or {}
        for name, wanted in plan[dimension].items():
            if counts.get(name, 0) < wanted:
                problems.append(
                    f"{dimension}={name}: {counts.get(name, 0)} < plan {wanted}"
                )
    return problems


def _bound_file_problems(
    bindings: Mapping[str, Any], files: Mapping[str, Sequence[Path]]
) -> list[str]:
    problems: list[str] = []
    for name, paths in files.items():
        bound = bindings.get(name)
        actual = sorted(file_sha256(path) for path in paths)
        if bound is None:
            problems.append(f"{name}: not bound by the commitment")
        elif sorted(bound if isinstance(bound, list) else [bound]) != actual:
            problems.append(f"{name}: file differs from the one bound at sealing")
    return problems


def _item_problems(
    items: Sequence[BenchmarkItem],
    published: Mapping[str, Any],
    salts: Mapping[str, str],
) -> list[str]:
    problems: list[str] = []
    if not items:
        problems.append("no items to verify")
    ids = Counter(item.item_id for item in items)
    problems += [f"{i}: appears {n} times" for i, n in sorted(ids.items()) if n > 1]
    if published.get("items") != len(items):
        problems.append(
            f"item count {len(items)} differs from committed {published.get('items')}"
        )
    types, behaviors = _counts(items)
    if types != published.get("question_type"):
        problems.append("question_type counts differ from the commitment")
    if behaviors != published.get("expected_behavior"):
        problems.append("expected_behavior counts differ from the commitment")
    if any(item.split is not Split.TEST for item in items):
        problems.append("sealed items must all be in the test split")
    expected: dict[str, str] = published.get("item_sha256") or {}
    keys: set[str] = set()
    for item in items:
        salt = salts.get(item.item_id)
        if salt is None:
            problems.append(f"{item.item_id}: no salt")
            continue
        key = entry_key(item.item_id, salt)
        keys.add(key)
        if key not in expected:
            problems.append(f"{item.item_id}: not in the commitment")
        elif item_digest(item, salt) != expected[key]:
            problems.append(f"{item.item_id}: content differs from the commitment")
    missing = len(set(expected) - keys)
    if missing:
        problems.append(f"{missing} committed items are missing")
    return problems


def verify(
    items: Sequence[BenchmarkItem],
    published: dict[str, Any],
    salts: dict[str, str],
    *,
    files: Mapping[str, Sequence[Path]] | None = None,
    expected_commitment: str | None = None,
) -> list[str]:
    if published.get("schema") != SCHEMA:
        return [f"unknown commitment schema {published.get('schema')!r}"]
    problems: list[str] = []
    if commitment_sha256(published) != published.get("commitment_sha256"):
        problems.append(
            "commitment fields were changed after sealing (commitment_sha256)"
        )
    recorded = published.get("commitment_sha256")
    if expected_commitment is not None and recorded != expected_commitment:
        problems.append("commitment is not the independently recorded one")
    problems += _metadata_problems(published)
    bindings = published.get("bindings")
    problems += _bound_file_problems(
        bindings if isinstance(bindings, dict) else {}, files or {}
    )
    problems += _item_problems(items, published, salts)
    if not problems and _set_digest(_rows(items, salts)) != published.get("set_sha256"):
        problems.append("set digest differs")
    return problems


TEMPLATE_ITEM: dict[str, Any] = {
    "item_id": "ihs-0000",
    "question": "（示例，提交前删除）某办法规定的有效期是几年？",
    "split": "dev",
    "provenance": "human_authored",
    "status": "candidate",
    "should_refuse": False,
    "expected_answer_points": ["有效期为五年"],
    "source_document_ids": ["doc-id-from-the-ihs-corpus-manifest"],
    "evidence_spans": [
        {
            "document_id": "doc-id-from-the-ihs-corpus-manifest",
            "start": 120,
            "end": 127,
            "quote": "有效期为五年。",
        }
    ],
    "phenomena": ["temporal"],
    "template_family": FREEFORM,
    "question_type": "temporal",
    "expected_behavior": "answer",
    "answerability_scope": "full_document",
    "document_family": "family-id",
    "topic": "topic-id",
    "published_on": "2026-10-01",
    "notes": "Authoring notes for the annotators; no answer hints in the question.",
}


def _write_template(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "ihs_authoring_template.jsonl").write_text(
        json.dumps(TEMPLATE_ITEM, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (out / "ihs_authors_template.jsonl").write_text(
        json.dumps(
            {
                "item_id": "ihs-0000",
                "author_id": "author-pseudonym",
                "authored_at": "2026-10-05T10:00:00+08:00",
                "question_sha256": question_sha256(str(TEMPLATE_ITEM["question"])),
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (out / "ihs_quota_plan.json").write_text(
        json.dumps(DEFAULT_PLAN, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    (out / "ihs_pilot_plan.json").write_text(
        json.dumps(PILOT_PLAN, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )


def _nonempty(path: Path | None) -> bool:
    return (
        path is not None
        and path.is_file()
        and any(
            line.strip() and not line.startswith("#")
            for line in path.read_text(encoding="utf-8").splitlines()
        )
    )


def _has_text(path: Path | None) -> bool:
    """A protocol (Markdown: headings start with ``#``) needs some non-blank content."""

    return (
        path is not None
        and path.is_file()
        and bool(path.read_text(encoding="utf-8").strip())
    )


def load_plan(path: Path | None, mode: str, report: Report) -> dict[str, Any] | None:
    """The plan for ``mode``: the file, or the default of the mode; problems are errors."""

    if path is None:
        return PILOT_PLAN if mode == "pilot" else DEFAULT_PLAN
    try:
        plan = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        report.error("plan", f"{path.name}: not a readable JSON plan")
        return None
    problems = validate_plan(plan, mode)
    for problem in problems:
        report.error("plan", problem)
    return None if problems else plan


def _run_check(
    args: argparse.Namespace, *, mode: str
) -> tuple[Report, list[BenchmarkItem]]:
    report = Report()
    strict = mode != "dev"
    items = read_items(args.items, report)
    plan = load_plan(args.plan, mode, report)
    exposed_questions = read_exposed_questions(
        args.exposed_questions or [], report, strict=strict
    )
    check_items(
        items,
        report,
        authors=read_authors(args.authors, report),
        exposed_documents=read_lines(args.exposed_documents),
        exposed_families=read_lines(args.exposed_families),
        exposed_questions=exposed_questions,
        cutoff=date.fromisoformat(args.cutoff) if args.cutoff else None,
        near_duplicate=args.near_duplicate,
        plan=None if args.no_plan else plan,
        mode=mode,
    )
    if strict:
        _sealing_input_problems(args, mode, report, exposed_questions)
    return report, items


def _sealing_input_problems(
    args: argparse.Namespace,
    mode: str,
    report: Report,
    exposed_questions: Sequence[tuple[str, str, str]],
) -> None:
    """Every isolation input must be present and non-empty: an empty file would make each
    comparison pass vacuously, and a blank protocol would bind nothing."""

    required = [
        ("authors", args.authors, "--authors (author registry)"),
        ("document_isolation", args.exposed_documents, "--exposed-documents"),
    ]
    if mode == "final":
        required.append(
            ("family_isolation", args.exposed_families, "--exposed-families")
        )
        if not _has_text(args.protocol):
            report.error(
                "protocol",
                "sealing needs a non-blank --protocol (the evaluation protocol)",
            )
    for check, path, flag in required:
        if not _nonempty(path):
            report.error(check, f"sealing needs a non-empty {flag}")
    if not exposed_questions:
        report.error(
            "question_isolation",
            "sealing needs --exposed-questions with at least one development question",
        )
    if args.no_plan:
        report.error("strata", f"--no-plan is not allowed in {mode} mode")
    if mode == "final":
        if not args.cutoff:
            report.error("temporal_split", "sealing needs --cutoff")
        if args.near_duplicate > DEFAULT_NEAR_DUPLICATE:
            report.error(
                "near_duplicate_exposed",
                f"--near-duplicate may not be relaxed above {DEFAULT_NEAR_DUPLICATE} when sealing",
            )


def _bindings(
    args: argparse.Namespace, mode: str, plan: dict[str, Any]
) -> dict[str, Any]:
    def digests(paths: Sequence[Path] | None) -> list[str]:
        return sorted(file_sha256(path) for path in paths or [])

    bindings: dict[str, Any] = {
        "mode": mode,
        "tool_sha256": file_sha256(Path(__file__)),
        "cutoff": args.cutoff,
        "near_duplicate": args.near_duplicate,
        "plan_sha256": plan_sha256(plan),
        "authors": digests([args.authors] if args.authors else []),
        "exposed_documents": digests(
            [args.exposed_documents] if args.exposed_documents else []
        ),
        "exposed_families": digests(
            [args.exposed_families] if args.exposed_families else []
        ),
        "exposed_questions": digests(args.exposed_questions),
    }
    if args.protocol is not None:
        bindings["protocol"] = digests([args.protocol])
    return bindings


def _add_check_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--items", type=Path, required=True)
    parser.add_argument("--authors", type=Path, help="JSONL of {item_id, author_id}")
    parser.add_argument(
        "--exposed-documents",
        type=Path,
        help="document ids seen in development, one per line",
    )
    parser.add_argument(
        "--exposed-questions",
        type=Path,
        action="append",
        help="JSONL with a 'question' field (repeatable): every development question",
    )
    parser.add_argument(
        "--exposed-families",
        type=Path,
        help="document families seen in development, one per line",
    )
    parser.add_argument("--cutoff", help="YYYY-MM-DD: earliest allowed published_on")
    parser.add_argument(
        "--protocol", type=Path, help="evaluation protocol file bound by its SHA-256"
    )
    parser.add_argument("--near-duplicate", type=float, default=DEFAULT_NEAR_DUPLICATE)
    parser.add_argument("--plan", type=Path, help="stratification plan JSON")
    parser.add_argument(
        "--no-plan", action="store_true", help="skip the stratification check"
    )


def _input_paths(args: argparse.Namespace) -> list[Path]:
    paths = [args.items, args.authors, args.exposed_documents, args.exposed_families]
    paths += [args.protocol, args.plan, *(args.exposed_questions or [])]
    return [path for path in paths if path is not None]


def output_problems(outputs: Sequence[Path], inputs: Sequence[Path]) -> list[str]:
    """Outputs must be distinct, new, not an input, and in a writable directory."""

    problems: list[str] = []
    resolved = [path.resolve() for path in outputs]
    if len(set(resolved)) != len(resolved):
        problems.append("--out, --commitment and --salts must be three different files")
    sources = {path.resolve() for path in inputs}
    for path, real in zip(outputs, resolved, strict=True):
        if real in sources:
            problems.append(f"{path}: is also an input file")
        if path.exists() or path.is_symlink():
            problems.append(f"{path}: exists; refusing to overwrite")
        parent = real.parent
        if not parent.is_dir() or not os.access(parent, os.W_OK | os.X_OK):
            problems.append(f"{path}: directory missing or not writable")
    return problems


def write_outputs(files: Sequence[tuple[Path, str, int]]) -> None:
    """Write all files or none: temporary files first, then each is linked to its final
    name (``os.link`` refuses an existing name). On any failure everything this call created
    is removed. Private files are created with mode 0600."""

    temporary: list[Path] = []
    created: list[Path] = []
    try:
        for path, text, mode in files:
            handle, name = tempfile.mkstemp(dir=path.resolve().parent, prefix=".ihs-")
            temporary.append(Path(name))
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                os.fchmod(stream.fileno(), mode)
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
        for (path, _, _), staged in zip(files, temporary, strict=True):
            os.link(staged, path)
            created.append(path)
    except BaseException:
        for path in created:
            path.unlink(missing_ok=True)
        raise
    finally:
        for staged in temporary:
            staged.unlink(missing_ok=True)


def _seal_command(args: argparse.Namespace) -> int:
    mode = TIERS[args.tier]
    report, items = _run_check(args, mode=mode)
    outputs = [args.out, args.commitment, args.salts]
    for problem in output_problems(outputs, _input_paths(args)):
        report.error("outputs", problem)
    if report.errors:
        print(json.dumps(report.as_dict(), ensure_ascii=False, indent=1))
        return 1
    plan = load_plan(args.plan, mode, report)
    assert plan is not None  # validated by _run_check
    sealed, salts = seal(items)
    published = commitment(
        sealed, salts, tier=args.tier, bindings=_bindings(args, mode, plan), plan=plan
    )
    try:
        write_outputs(
            [
                (args.out, items_to_jsonl(sealed), PRIVATE_MODE),
                (args.salts, json.dumps(salts, indent=1) + "\n", PRIVATE_MODE),
                (
                    args.commitment,
                    json.dumps(published, ensure_ascii=False, indent=1) + "\n",
                    PUBLIC_MODE,
                ),
            ]
        )
    except OSError as exc:
        print(f"sealing failed, nothing written: {type(exc).__name__}", file=sys.stderr)
        return 1
    label = "formal" if args.tier == "formal" else "PILOT (not formal acceptance)"
    print(f"sealed {len(sealed)} items as {label}; publish only {args.commitment}")
    print(
        "record this digest in the evaluation record, apart from the file: "
        f"commitment_sha256={published['commitment_sha256']}"
    )
    return 0


def _verify_command(args: argparse.Namespace) -> int:
    report = Report()
    items = read_items(args.items, report)
    published = json.loads(args.commitment.read_text(encoding="utf-8"))
    files: dict[str, list[Path]] = {}
    for name in ("protocol", "authors", "exposed_documents", "exposed_families"):
        if getattr(args, name) is not None:
            files[name] = [getattr(args, name)]
    if args.exposed_questions:
        files["exposed_questions"] = list(args.exposed_questions)
    problems = [entry["message"] for entry in report.errors] + verify(
        items,
        published,
        json.loads(args.salts.read_text(encoding="utf-8")),
        files=files,
        expected_commitment=args.expect_commitment_sha256,
    )
    if args.plan is not None and published.get("bindings", {}).get("plan_sha256") != (
        plan_sha256(json.loads(args.plan.read_text(encoding="utf-8")))
    ):
        problems.append("plan: file differs from the one bound at sealing")
    for problem in problems:
        print(problem)
    if not problems and not published.get("formal_acceptance"):
        print("verified PILOT set: not a formal acceptance result")
    if not problems and args.expect_commitment_sha256 is None:
        print(
            "note: without --expect-commitment-sha256 a wholly replaced commitment is not caught"
        )
    print("verified" if not problems else f"{len(problems)} problems")
    return 0 if not problems else 1


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    template = sub.add_parser("template")
    template.add_argument("--out", type=Path, required=True)
    check = sub.add_parser("check")
    _add_check_arguments(check)
    check.add_argument("--mode", choices=MODES, default="dev")
    check.add_argument(
        "--final",
        action="store_true",
        help="same as --mode final: the formal sealing rules",
    )
    sealing = sub.add_parser("seal")
    _add_check_arguments(sealing)
    sealing.add_argument(
        "--tier",
        choices=sorted(TIERS),
        default="formal",
        help="formal: acceptance set; pilot: small human pilot, never acceptance",
    )
    sealing.add_argument(
        "--out", type=Path, required=True, help="sealed items (private)"
    )
    sealing.add_argument(
        "--commitment", type=Path, required=True, help="public commitment"
    )
    sealing.add_argument("--salts", type=Path, required=True, help="private salts")
    verifying = sub.add_parser("verify")
    verifying.add_argument("--items", type=Path, required=True)
    verifying.add_argument("--commitment", type=Path, required=True)
    verifying.add_argument("--salts", type=Path, required=True)
    for name in (
        "protocol",
        "plan",
        "authors",
        "exposed-documents",
        "exposed-families",
    ):
        verifying.add_argument(f"--{name}", type=Path, help="re-check this bound file")
    verifying.add_argument("--exposed-questions", type=Path, action="append")
    verifying.add_argument(
        "--expect-commitment-sha256",
        help="the digest recorded independently at sealing; catches a replaced commitment",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.command == "template":
        _write_template(args.out)
        print(f"wrote templates to {args.out}")
        return 0
    if args.command == "check":
        report, _ = _run_check(args, mode="final" if args.final else args.mode)
        print(json.dumps(report.as_dict(), ensure_ascii=False, indent=1))
        return 0 if not report.errors else 1
    if args.command == "seal":
        return _seal_command(args)
    return _verify_command(args)


if __name__ == "__main__":
    sys.exit(main())
