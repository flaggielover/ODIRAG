"""EV-1. Expand authorized, ID-only development exports for independent_set.py."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Iterator
from pathlib import Path

import independent_set as ihs

STAGES = (
    "bm25_results_json",
    "vector_results_json",
    "fusion_results_json",
    "rerank_results_json",
    "final_context_json",
)


def rows(path: Path, fields: set[str]) -> Iterator[dict[str, object]]:
    count = 0
    with path.open("rb") as stream:
        for line in stream:
            row = ihs.load_strict_json(line.decode("utf-8"))
            if not isinstance(row, dict) or row.keys() != fields:
                raise ValueError("invalid projection")
            count += 1
            yield row
    if not count:
        raise ValueError("empty input")


def identifier(value: object) -> str:
    # independent_set.read_lines strips whitespace, splits on line breaks and skips comments.
    if (
        not isinstance(value, str)
        or not value
        or value.startswith("#")
        or value != value.strip()
        or value.splitlines() != [value]
        or not value.isprintable()
    ):
        raise ValueError("invalid identifier")
    return value


def trace_documents(manifest: Path, traces: Path) -> set[str]:
    pending = set()
    for row in rows(manifest, {"trace_id"}):
        key = identifier(row["trace_id"])
        if key in pending:
            raise ValueError("duplicate trace")
        pending.add(key)
    found = set()
    for row in rows(traces, {"trace_id", *STAGES}):
        pending.remove(identifier(row["trace_id"]))
        for stage in STAGES:
            hits = row[stage]
            if not isinstance(hits, list):
                raise TypeError("invalid hits")
            for hit in hits:
                if not isinstance(hit, dict) or hit.keys() != {"document_id"}:
                    raise ValueError("invalid projection")
                found.add(identifier(hit["document_id"]))
    if pending:
        raise ValueError("missing trace")
    return found


def expand(registry: Path, seen: set[str]) -> tuple[set[str], set[str]]:
    families = {}
    for row in rows(registry, {"document_id", "document_family"}):
        key = identifier(row["document_id"])
        if key in families:
            raise ValueError("duplicate registration")
        families[key] = identifier(row["document_family"])
    exposed = {families[key] for key in seen}
    return {key for key, family in families.items() if family in exposed}, exposed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("registry", "manifest", "traces", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--development", type=Path, action="append", required=True)
    args = parser.parse_args()
    try:
        seen = trace_documents(args.manifest, args.traces)
        for path in args.development:
            seen.update(
                identifier(r["document_id"]) for r in rows(path, {"document_id"})
            )
        docs, families = expand(args.registry, seen)
        outputs = [
            (args.out / name, "\n".join(sorted(values)) + "\n", ihs.PRIVATE_MODE)
            for name, values in (("documents.txt", docs), ("families.txt", families))
        ]
        ihs.write_outputs(outputs)
    except (ValueError, TypeError, OSError, KeyError, RecursionError):
        print(
            "EV-1 failed: check ID exports, registry and output paths", file=sys.stderr
        )
        return 2
    print(f"direct={len(seen)} expanded={len(docs)} families={len(families)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
