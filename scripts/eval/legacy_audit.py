"""Legacy Gold set audit: template coupling, question-only shortcuts, surface leakage.

Reads the read-only Benchmark V2 import of the legacy draft
(``data/evaluation/v2/legacy_phase_j/items.jsonl``; hash checked against its
manifest) and reports:

* the existing ``run_checks`` statistics (templates, groups, duplicates);
* question-only shortcut tests for ``should_refuse`` and the legacy category,
  under document-grouped and template(skeleton)-grouped cross-validation, on raw
  questions and with book titles masked;
* how many questions quote the document title, and how much of each expected
  answer the question already contains;
* label issues already known (should-refuse items that list evidence).

No label is changed. The same report can be produced for any items file
(``--items``), e.g. the candidate set, so the two can be compared.

``--report v1`` reproduces the 1.0.0 report (``*_audit_v1.json``): first-document
and skeleton grouping, item-level permutation. ``--report v2`` (default; review
finding B6-04) adds template hold-out and full leakage-component grouping, the
exchangeable group permutation, cluster-bootstrap intervals, the CV majority
baseline, and policy-name mentions measured against the registered titles in
the corpus metadata (hash-checked), separately from 《》 marks.

Usage (repo root):
  PYTHONPATH=backend python scripts/eval/legacy_audit.py \
      --json docs/research/phase2/results/legacy_audit_v2.json
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from app.benchmark import load_items, run_checks
from app.benchmark.corpus import CorpusManifest, load_metadata
from app.benchmark.schema import BenchmarkItem, BenchmarkManifest, sha256_text
from app.benchmark.shortcut import (
    answer_overlap,
    legacy_shortcut_report,
    policy_name_mentions,
    shortcut_report,
    title_mentions,
)

REPO = Path(__file__).resolve().parents[2]
LEGACY = REPO / "data/evaluation/v2/legacy_phase_j"
CORPUS_MANIFEST = REPO / "data/evaluation/v2/candidate_corpus_v1/manifest.json"


def registered_titles(manifest_path: Path) -> tuple[dict[str, str | None], str]:
    """Titles from the committed corpus metadata, after checking its hash."""

    manifest = CorpusManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
    if manifest.metadata_file is None or manifest.metadata_sha256 is None:
        raise SystemExit(f"{manifest_path} has no pinned metadata file")
    text = (manifest_path.parent / manifest.metadata_file).read_text(encoding="utf-8")
    if sha256_text(text) != manifest.metadata_sha256:
        raise SystemExit("corpus metadata does not match its manifest; refusing to use it")
    return {doc.document_id: doc.title for doc in load_metadata(text)}, manifest.metadata_sha256


def _category(item: BenchmarkItem) -> str:
    legacy = item.legacy.get("category")
    if legacy:
        return str(legacy)
    if item.question_type is not None:
        return item.question_type.value
    return "unknown"


def audit(
    items: list[BenchmarkItem],
    *,
    permutations: int,
    version: str = "v2",
    titles: dict[str, str | None] | None = None,
) -> dict[str, Any]:
    checks = run_checks(items).as_dict()
    refusal_labels = {item.should_refuse for item in items}
    report: dict[str, Any] = {
        "items": len(items),
        "checks": {
            "template_coupling": checks["stats"].get("template_coupling"),
            "independence": checks["stats"].get("independence"),
            "duplicates": checks["stats"].get("duplicates"),
        },
        "title_mentions": title_mentions(items),
        "answer_overlap": answer_overlap(items),
        **(
            {"policy_name_mentions": policy_name_mentions(items, titles)}
            if titles is not None
            else {}
        ),
        "should_refuse_items_listing_evidence": sorted(
            item.item_id
            for item in items
            if item.should_refuse and (item.evidence_chunk_ids or item.evidence_spans)
        ),
    }
    runner = legacy_shortcut_report if version == "v1" else shortcut_report
    if len(refusal_labels) > 1:
        report["shortcut_should_refuse"] = runner(
            items,
            label_of=lambda item: item.should_refuse,
            label_name="should_refuse",
            permutations=permutations,
        )
    categories = [_category(item) for item in items]
    if len(set(categories)) > 1:
        report["shortcut_category"] = runner(
            items, label_of=_category, label_name="category", permutations=permutations
        )
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--items", default=str(LEGACY / "items.jsonl"))
    parser.add_argument("--manifest", default=str(LEGACY / "manifest.json"))
    parser.add_argument("--permutations", type=int, default=200)
    parser.add_argument("--json", default=None)
    parser.add_argument("--report", choices=["v1", "v2"], default="v2")
    parser.add_argument("--corpus-manifest", default=str(CORPUS_MANIFEST))
    args = parser.parse_args(argv)
    text = Path(args.items).read_text(encoding="utf-8")
    if args.manifest:
        manifest = BenchmarkManifest.model_validate_json(
            Path(args.manifest).read_text(encoding="utf-8")
        )
        if manifest.items_sha256 != sha256_text(text):
            raise SystemExit("items file does not match its manifest; it must not be edited")
    items = load_items(text)
    if any(
        point.startswith("withheld:sha256:")
        for item in items
        for point in item.expected_answer_points
    ):
        # answer_overlap reads the answer text; a public view would silently change it (B6-07)
        raise SystemExit(
            "answer points are withheld in this items file; run the audit on the full items "
            "(see data/evaluation/v2/candidate_v1_1/README.md)"
        )
    titles, metadata_sha = (None, None)
    if args.report == "v2":
        titles, metadata_sha = registered_titles(Path(args.corpus_manifest))
    report = audit(items, permutations=args.permutations, version=args.report, titles=titles)
    report["meta"] = {
        "report": args.report,
        "corpus_metadata_sha256": metadata_sha,
        "items_file": Path(args.items).resolve().relative_to(REPO).as_posix(),
        "items_sha256": sha256_text(text),
        "code_version": subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            cwd=REPO,
            check=False,
        ).stdout.strip()
        or "unknown",
    }
    rendered = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
    if args.json:
        Path(args.json).write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0


if __name__ == "__main__":
    sys.exit(main())
