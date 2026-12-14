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

``template``  write an authoring template and a default stratification plan.
``check``     IHS rules on top of the schema: provenance is ``human_authored``; the author is
              never an annotator or the adjudicator; source documents are not in the
              development exposure list; questions are not near-duplicates of exposed
              questions or of each other; template families are not shared with exposed
              items; documents are published on or after the cut-off date; strata are filled.
``seal``      for a set that passes ``check --final``: move every item to ``test``, write the
              sealed file (private), a public commitment (counts and salted hashes, no text)
              and the private salts.
``verify``    check a revealed sealed file against a commitment and its salts.

The commitment lets the set be fixed in the repository before anyone sees a score, without
revealing questions or answers to the people or agents fixing the system. Nothing here calls a
model or the network. Run from the repository root::

    PYTHONPATH=backend python scripts/eval/independent_set.py check --items ihs.jsonl \
        --authors authors.jsonl --exposed-documents exposed_docs.txt \
        --exposed-questions data/evaluation/v2/candidate_v1_1/items.jsonl --cutoff 2026-09-01
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import secrets
import sys
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date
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

SCHEMA = "odirag-ihs-commitment-v1"
DEFAULT_NEAR_DUPLICATE = 0.6
FREEFORM = "freeform"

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


def read_authors(path: Path | None, report: Report) -> dict[str, str]:
    if path is None:
        return {}
    authors: dict[str, str] = {}
    for number, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            item_id, author = str(row["item_id"]), str(row["author_id"])
        except (ValueError, KeyError, TypeError):
            report.error(
                "authors", f"{path.name}:{number}: needs item_id and author_id"
            )
            continue
        if not annotator_key(author):
            report.error("authors", f"{path.name}:{number}: blank author_id")
            continue
        authors[item_id] = author
    return authors


def read_exposed_questions(paths: Sequence[Path]) -> list[tuple[str, str, str]]:
    """(source, question, template family) of every development item; unreadable lines skip."""

    exposed: list[tuple[str, str, str]] = []
    for path in paths:
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            question = row.get("question") if isinstance(row, dict) else None
            if isinstance(question, str) and question.strip():
                family = row.get("template_family") or FREEFORM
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


def check_items(
    items: Sequence[BenchmarkItem],
    report: Report,
    *,
    authors: dict[str, str],
    exposed_documents: set[str],
    exposed_questions: Sequence[tuple[str, str, str]],
    cutoff: date | None,
    near_duplicate: float,
    plan: dict[str, Any] | None,
    final: bool,
) -> None:
    ids = Counter(item.item_id for item in items)
    for item_id, count in ids.items():
        if count > 1:
            report.error(
                "unique_id", f"{item_id} appears {count} times", item_id=item_id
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
        author = authors.get(item.item_id)
        if authors and author is None:
            report.error("authors", f"{prefix}: no author recorded", item_id=prefix)
        if author is not None:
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
        if not _documents(item) and not item.should_refuse:
            report.error(
                "evidence", f"{prefix}: answerable item names no source document"
            )
        if cutoff is not None:
            if item.published_on is None:
                report.warn(
                    "temporal_split", f"{prefix}: published_on missing", item_id=prefix
                )
            elif date.fromisoformat(item.published_on) < cutoff:
                report.error(
                    "temporal_split",
                    f"{prefix}: published {item.published_on}, before the cut-off "
                    f"{cutoff.isoformat()}",
                    item_id=prefix,
                )
        if final and item.status is not ItemStatus.ACCEPTED:
            report.error(
                "status",
                f"{prefix}: status {item.status.value}, not accepted",
                item_id=prefix,
            )
        if final and item.expected_behavior is None:
            report.error(
                "labels", f"{prefix}: expected_behavior missing", item_id=prefix
            )
        if final and item.question_type is None:
            report.error("labels", f"{prefix}: question_type missing", item_id=prefix)

    _near_duplicates(items, exposed_questions, report, near_duplicate)
    _families(items, exposed_questions, report)
    _strata(items, report, plan, final)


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


def commitment(items: Sequence[BenchmarkItem], salts: dict[str, str]) -> dict[str, Any]:
    rows = sorted(
        (item.item_id, item_digest(item, salts[item.item_id])) for item in items
    )
    set_digest = hashlib.sha256(
        "\n".join(f"{i} {d}" for i, d in rows).encode()
    ).hexdigest()
    types = Counter(item.question_type.value for item in items if item.question_type)
    behaviors = Counter(
        item.expected_behavior.value for item in items if item.expected_behavior
    )
    return {
        "schema": SCHEMA,
        "items": len(rows),
        "set_sha256": set_digest,
        "question_type": dict(sorted(types.items())),
        "expected_behavior": dict(sorted(behaviors.items())),
        # Item ids are opaque (ihs-0001 ...); the digests are salted, so a guessed question or
        # answer cannot be confirmed against this public file.
        "item_sha256": dict(rows),
    }


def seal(items: Sequence[BenchmarkItem]) -> tuple[list[BenchmarkItem], dict[str, str]]:
    sealed = [item.model_copy(update={"split": Split.TEST}) for item in items]
    # Re-validate: moving to test triggers the promotion rules of the schema.
    sealed = [BenchmarkItem.model_validate(item.model_dump()) for item in sealed]
    salts = {item.item_id: secrets.token_hex(16) for item in sealed}
    return sealed, salts


def verify(
    items: Sequence[BenchmarkItem], published: dict[str, Any], salts: dict[str, str]
) -> list[str]:
    problems: list[str] = []
    if published.get("schema") != SCHEMA:
        problems.append("unknown commitment schema")
    expected: dict[str, str] = published.get("item_sha256", {})
    seen = {item.item_id for item in items}
    for item_id in sorted(set(expected) - seen):
        problems.append(f"{item_id}: committed but missing")
    for item in items:
        if item.item_id not in expected:
            problems.append(f"{item.item_id}: not in the commitment")
        elif item.item_id not in salts:
            problems.append(f"{item.item_id}: no salt")
        elif item_digest(item, salts[item.item_id]) != expected[item.item_id]:
            problems.append(f"{item.item_id}: content differs from the commitment")
    if not problems and commitment(items, salts)["set_sha256"] != published.get(
        "set_sha256"
    ):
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
        json.dumps({"item_id": "ihs-0000", "author_id": "author-pseudonym"}) + "\n",
        encoding="utf-8",
    )
    (out / "ihs_quota_plan.json").write_text(
        json.dumps(DEFAULT_PLAN, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )


def _run_check(
    args: argparse.Namespace, *, final: bool
) -> tuple[Report, list[BenchmarkItem]]:
    report = Report()
    items = read_items(args.items, report)
    plan = (
        json.loads(args.plan.read_text(encoding="utf-8")) if args.plan else DEFAULT_PLAN
    )
    check_items(
        items,
        report,
        authors=read_authors(args.authors, report),
        exposed_documents=read_lines(args.exposed_documents),
        exposed_questions=read_exposed_questions(args.exposed_questions or []),
        cutoff=date.fromisoformat(args.cutoff) if args.cutoff else None,
        near_duplicate=args.near_duplicate,
        plan=None if args.no_plan else plan,
        final=final,
    )
    if final and args.authors is None:
        report.error("authors", "sealing needs --authors to prove author independence")
    if final and args.exposed_documents is None:
        report.error("document_isolation", "sealing needs --exposed-documents")
    return report, items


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
    parser.add_argument("--cutoff", help="YYYY-MM-DD: earliest allowed published_on")
    parser.add_argument("--near-duplicate", type=float, default=DEFAULT_NEAR_DUPLICATE)
    parser.add_argument("--plan", type=Path, help="stratification plan JSON")
    parser.add_argument(
        "--no-plan", action="store_true", help="skip the stratification check"
    )


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    template = sub.add_parser("template")
    template.add_argument("--out", type=Path, required=True)
    check = sub.add_parser("check")
    _add_check_arguments(check)
    check.add_argument("--final", action="store_true", help="apply the sealing rules")
    sealing = sub.add_parser("seal")
    _add_check_arguments(sealing)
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
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.command == "template":
        _write_template(args.out)
        print(f"wrote templates to {args.out}")
        return 0
    if args.command == "check":
        report, _ = _run_check(args, final=args.final)
        print(json.dumps(report.as_dict(), ensure_ascii=False, indent=1))
        return 0 if not report.errors else 1
    if args.command == "seal":
        report, items = _run_check(args, final=True)
        if report.errors:
            print(json.dumps(report.as_dict(), ensure_ascii=False, indent=1))
            return 1
        for path in (args.out, args.commitment, args.salts):
            if path.exists():
                print(f"refusing to overwrite {path}", file=sys.stderr)
                return 1
        sealed, salts = seal(items)
        args.out.write_text(items_to_jsonl(sealed), encoding="utf-8")
        args.salts.write_text(json.dumps(salts, indent=1) + "\n", encoding="utf-8")
        args.commitment.write_text(
            json.dumps(commitment(sealed, salts), ensure_ascii=False, indent=1) + "\n",
            encoding="utf-8",
        )
        print(f"sealed {len(sealed)} items; publish only {args.commitment}")
        return 0
    report = Report()
    items = read_items(args.items, report)
    problems = [entry["message"] for entry in report.errors] + verify(
        items,
        json.loads(args.commitment.read_text(encoding="utf-8")),
        json.loads(args.salts.read_text(encoding="utf-8")),
    )
    for problem in problems:
        print(problem)
    print("verified" if not problems else f"{len(problems)} problems")
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
