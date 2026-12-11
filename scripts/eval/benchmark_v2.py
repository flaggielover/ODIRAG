"""Benchmark V2 command line: import legacy data, check quality, assign splits.

Usage (repo root):
  PYTHONPATH=backend python scripts/eval/benchmark_v2.py import-legacy \
      --source data/evaluation/phase_j_draft.json --out data/evaluation/v2/legacy_phase_j
  PYTHONPATH=backend python scripts/eval/benchmark_v2.py check \
      --items data/evaluation/v2/legacy_phase_j/items.jsonl [--manifest .../manifest.json] [--json out.json]
  PYTHONPATH=backend python scripts/eval/benchmark_v2.py split \
      --items in.jsonl --seed odirag-v2 --out out.jsonl

``check`` exits with status 1 when blocking errors are found.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from app.benchmark import assign_splits, load_items, run_checks
from app.benchmark.legacy import import_phase_j
from app.benchmark.schema import BenchmarkManifest, items_to_jsonl, sha256_text


def _import_legacy(args: argparse.Namespace) -> int:
    source = Path(args.source)
    text = source.read_text(encoding="utf-8")
    items, manifest = import_phase_j(text, source_path=args.source_label or source.as_posix())
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "items.jsonl").write_text(items_to_jsonl(items), encoding="utf-8")
    (out / "manifest.json").write_text(
        json.dumps(manifest.model_dump(mode="json"), ensure_ascii=False, indent=2, sort_keys=True)
        + "\n",
        encoding="utf-8",
    )
    print(f"imported {len(items)} items -> {out}")
    return 0


def _check(args: argparse.Namespace) -> int:
    items_path = Path(args.items)
    text = items_path.read_text(encoding="utf-8")
    items = load_items(text)
    report = run_checks(items).as_dict()
    if args.manifest:
        manifest = BenchmarkManifest.model_validate_json(
            Path(args.manifest).read_text(encoding="utf-8")
        )
        actual = sha256_text(text)
        report["manifest"] = {
            "benchmark_id": manifest.benchmark_id,
            "version": manifest.version,
            "status": manifest.status,
            "sha256_matches": actual == manifest.items_sha256,
            "item_count_matches": manifest.item_count == len(items),
        }
        if actual != manifest.items_sha256 or manifest.item_count != len(items):
            report["passed"] = False
            report["errors"].append(
                {"check": "manifest", "message": "items file does not match manifest"}
            )
            report["error_count"] += 1
    rendered = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
    if args.json:
        Path(args.json).write_text(rendered + "\n", encoding="utf-8")
    summary = {
        key: report[key] for key in ("passed", "error_count", "warning_count")
    } | {"stats": report["stats"]}
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if report["passed"] else 1


def _split(args: argparse.Namespace) -> int:
    items = load_items(Path(args.items).read_text(encoding="utf-8"))
    assigned = assign_splits(items, seed=args.seed)
    Path(args.out).write_text(items_to_jsonl(assigned), encoding="utf-8")
    counts: dict[str, int] = {}
    for item in assigned:
        counts[item.split.value] = counts.get(item.split.value, 0) + 1
    print(json.dumps(counts, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    legacy = sub.add_parser("import-legacy")
    legacy.add_argument("--source", required=True)
    legacy.add_argument("--source-label", default=None)
    legacy.add_argument("--out", required=True)
    legacy.set_defaults(handler=_import_legacy)
    check = sub.add_parser("check")
    check.add_argument("--items", required=True)
    check.add_argument("--manifest", default=None)
    check.add_argument("--json", default=None)
    check.set_defaults(handler=_check)
    split = sub.add_parser("split")
    split.add_argument("--items", required=True)
    split.add_argument("--seed", required=True)
    split.add_argument("--out", required=True)
    split.set_defaults(handler=_split)
    args = parser.parse_args(argv)
    return int(args.handler(args))


if __name__ == "__main__":
    sys.exit(main())
