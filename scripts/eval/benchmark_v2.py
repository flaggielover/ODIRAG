"""Benchmark V2 command line: import legacy data, check quality, assign splits.

Usage (repo root):
  PYTHONPATH=backend python scripts/eval/benchmark_v2.py import-legacy \
      --source data/evaluation/phase_j_draft.json --out data/evaluation/v2/legacy_phase_j
  PYTHONPATH=backend python scripts/eval/benchmark_v2.py check \
      --items data/evaluation/v2/legacy_phase_j/items.jsonl [--manifest .../manifest.json] [--json out.json]
  PYTHONPATH=backend python scripts/eval/benchmark_v2.py split \
      --items in.jsonl --seed odirag-v2 --out out.jsonl \
      [--isolate-by document_family topic] [--temporal-cutoff YYYY-MM-DD]

benchmark-v2.1 options of ``check``: ``--corpus documents.jsonl`` (a corpus
carried in full) or ``--corpus-manifest manifest.json`` (committed metadata
joined with the external, hash-pinned text; see load_external_corpus) verifies
every evidence span against the registered corpus; ``--isolate-by topic`` and
``--temporal-cutoff`` declare the isolation the split was built with. ``split``
takes the same corpus options: with a temporal cutoff, the registry's dates of
every cited document place an item, and its document families link items.

Annotation workflow (docs/v2/LOCAL_EXPERIMENT_GUIDE.md):
  annotation-packet    --items X --annotator ID --seed S --out packet.json
  merge-annotations    --items X --packets a.json b.json --out merged.jsonl
  adjudication-packet  --items merged.jsonl --adjudicator ID --out adj.json
  apply-adjudications  --items merged.jsonl --packet adj.json --out final.jsonl
  consensus            --items X --out Y   (copy agreed labels; reports changed ids)

``check`` exits with status 1 when blocking errors are found.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from app.benchmark import assign_splits, load_items, run_checks
from app.benchmark.annotation import (
    AnnotationError,
    adjudication_packet,
    annotation_packet,
    apply_adjudications,
    apply_consensus,
    merge_annotations,
)
from app.benchmark.corpus import SourceDocument, load_documents, load_external_corpus
from app.benchmark.legacy import import_phase_j
from app.benchmark.schema import BenchmarkManifest, items_to_jsonl, sha256_text
from app.benchmark.splits import assign_temporal_splits


def _import_legacy(args: argparse.Namespace) -> int:
    from app.benchmark.withheld import WithheldTextError  # local: keeps the import block as is

    source = Path(args.source)
    text = source.read_text(encoding="utf-8")
    try:
        items, manifest = import_phase_j(text, source_path=args.source_label or source.as_posix())
    except WithheldTextError as error:
        # DG-R: a withheld view has no answers; nothing is written.
        print(f"error: {error}", file=sys.stderr)
        return 2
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


def _registry(args: argparse.Namespace) -> dict[str, SourceDocument] | None:
    if args.corpus and args.corpus_manifest:
        raise SystemExit("give --corpus or --corpus-manifest, not both")
    if args.corpus_manifest:
        documents = load_external_corpus(Path(args.corpus_manifest))
    elif args.corpus:
        documents = load_documents(Path(args.corpus).read_text(encoding="utf-8"))
    else:
        return None
    return {document.document_id: document for document in documents}


def _check(args: argparse.Namespace) -> int:
    items_path = Path(args.items)
    text = items_path.read_text(encoding="utf-8")
    items = load_items(text)
    documents = _registry(args)
    report = run_checks(
        items,
        isolate_by=args.isolate_by,
        temporal_cutoff=args.temporal_cutoff,
        documents=documents,
    ).as_dict()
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
    summary = {key: report[key] for key in ("passed", "error_count", "warning_count")} | {
        "stats": report["stats"]
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if report["passed"] else 1


def _split(args: argparse.Namespace) -> int:
    items = load_items(Path(args.items).read_text(encoding="utf-8"))
    documents = _registry(args)
    excluded: dict[str, list[str]] = {}
    if args.temporal_cutoff:
        assigned, excluded = assign_temporal_splits(
            items,
            seed=args.seed,
            cutoff=args.temporal_cutoff,
            isolate_by=args.isolate_by,
            documents=documents,
        )
    else:
        assigned = assign_splits(
            items, seed=args.seed, isolate_by=args.isolate_by, documents=documents
        )
    Path(args.out).write_text(items_to_jsonl(assigned), encoding="utf-8")
    counts: dict[str, int] = {}
    for item in assigned:
        counts[item.split.value] = counts.get(item.split.value, 0) + 1
    print(json.dumps({"splits": counts, "excluded": excluded}, sort_keys=True))
    return 0


def _read_items(path: str) -> list:
    return load_items(Path(path).read_text(encoding="utf-8"))


def _write_json(path: str, payload: object) -> None:
    Path(path).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _annotation_packet(args: argparse.Namespace) -> int:
    packet = annotation_packet(_read_items(args.items), args.annotator, seed=args.seed)
    _write_json(args.out, packet)
    print(f"{len(packet['tasks'])} tasks for {args.annotator} -> {args.out}")
    return 0


def _read_packet(path: str) -> dict[str, Any]:
    try:
        packet = json.loads(Path(path).read_text(encoding="utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise AnnotationError(f"{path}: invalid JSON packet: {exc}") from exc
    if not isinstance(packet, dict):
        raise AnnotationError(f"{path}: packet must be a JSON object")
    return packet


def _merge_annotations(args: argparse.Namespace) -> int:
    packets = [_read_packet(path) for path in args.packets]
    merged = merge_annotations(_read_items(args.items), packets)
    Path(args.out).write_text(items_to_jsonl(merged), encoding="utf-8")
    print(f"merged {len(packets)} packets -> {args.out}")
    return 0


def _adjudication_packet(args: argparse.Namespace) -> int:
    packet = adjudication_packet(_read_items(args.items), args.adjudicator)
    _write_json(args.out, packet)
    print(f"{len(packet['tasks'])} disagreements for {args.adjudicator} -> {args.out}")
    return 0


def _apply_adjudications(args: argparse.Namespace) -> int:
    packet = _read_packet(args.packet)
    final = apply_adjudications(_read_items(args.items), packet)
    Path(args.out).write_text(items_to_jsonl(final), encoding="utf-8")
    print(f"applied adjudications -> {args.out}")
    return 0


def _consensus(args: argparse.Namespace) -> int:
    updated, changed = apply_consensus(_read_items(args.items))
    Path(args.out).write_text(items_to_jsonl(updated), encoding="utf-8")
    print(json.dumps({"changed": changed}, ensure_ascii=False))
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
    check.add_argument("--corpus", default=None)
    check.add_argument("--corpus-manifest", default=None)
    check.add_argument("--isolate-by", nargs="*", default=[], choices=["document_family", "topic"])
    check.add_argument("--temporal-cutoff", default=None)
    check.set_defaults(handler=_check)
    split = sub.add_parser("split")
    split.add_argument("--items", required=True)
    split.add_argument("--seed", required=True)
    split.add_argument("--out", required=True)
    split.add_argument("--isolate-by", nargs="*", default=[], choices=["document_family", "topic"])
    split.add_argument("--temporal-cutoff", default=None)
    split.add_argument("--corpus", default=None)
    split.add_argument("--corpus-manifest", default=None)
    split.set_defaults(handler=_split)
    packet = sub.add_parser("annotation-packet")
    packet.add_argument("--items", required=True)
    packet.add_argument("--annotator", required=True)
    packet.add_argument("--seed", required=True)
    packet.add_argument("--out", required=True)
    packet.set_defaults(handler=_annotation_packet)
    merge = sub.add_parser("merge-annotations")
    merge.add_argument("--items", required=True)
    merge.add_argument("--packets", nargs="+", required=True)
    merge.add_argument("--out", required=True)
    merge.set_defaults(handler=_merge_annotations)
    adjudication = sub.add_parser("adjudication-packet")
    adjudication.add_argument("--items", required=True)
    adjudication.add_argument("--adjudicator", required=True)
    adjudication.add_argument("--out", required=True)
    adjudication.set_defaults(handler=_adjudication_packet)
    apply = sub.add_parser("apply-adjudications")
    apply.add_argument("--items", required=True)
    apply.add_argument("--packet", required=True)
    apply.add_argument("--out", required=True)
    apply.set_defaults(handler=_apply_adjudications)
    consensus = sub.add_parser("consensus")
    consensus.add_argument("--items", required=True)
    consensus.add_argument("--out", required=True)
    consensus.set_defaults(handler=_consensus)
    args = parser.parse_args(argv)
    return int(args.handler(args))


if __name__ == "__main__":
    sys.exit(main())
