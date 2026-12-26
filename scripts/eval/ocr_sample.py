"""Offline, one page per file. Emit only aggregate quality and resource metrics."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import resource
import sys
from collections import Counter
from pathlib import Path
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from app.ocr.local import OcrSettings, offline_provider

TARGETS = {"clear": 15, "degraded": 10, "table": 5, "mixed": 5, "image": 5}


def distance(a: str, b: str) -> int:
    previous = list(range(len(b) + 1))
    for i, c in enumerate(a, 1):
        current = [i]
        for j, d in enumerate(b, 1):
            current.append(
                min(current[-1] + 1, previous[j] + 1, previous[j - 1] + (c != d))
            )
        previous = current
    return previous[-1]


def compact(text):
    return "".join(text.split())


def metrics(reference, detected, fields):
    expected, actual = compact(reference), compact(detected)
    if not expected or max(len(reference), len(detected)) > 10000:
        raise ValueError("page outside scoring bounds")
    # Annotate the complete field line, label and unit included. A substring
    # (for example a shorter amount) is never an exact match.
    if not isinstance(fields, list) or any(not isinstance(f, str) for f in fields):
        raise ValueError("fields must be a list of complete lines")
    lines = Counter(map(compact, detected.splitlines()))
    gold = Counter(map(compact, reference.splitlines()))
    annotated = Counter(map(compact, fields))
    if "" in annotated or annotated - gold:
        raise ValueError("key field is not an annotated line")
    raw_fields = Counter(fields)
    if raw_fields - Counter(reference.splitlines()):
        raise ValueError("key fields must preserve reference whitespace")
    raw_correct = (raw_fields & Counter(detected.splitlines())).total()
    return Counter(
        raw_chars=len(reference),
        raw_edits=distance(reference, detected),
        raw_correct=raw_correct,
        false_accepts=len(fields) - raw_correct if actual else 0,
        rejected_fields=0 if actual else len(fields),
        accepted_with_errors=int(bool(actual) and reference != detected),
        rejected_pages=int(not actual),
        chars=len(expected),
        edits=distance(expected, actual),
        fields=len(fields),
        correct=(annotated & lines).total(),
    )


class DuplicateManifestKey(ValueError):
    """A repeated decoded key cannot be used for an auditable manifest."""


def _unique_keys(pairs):
    row = {}
    for key, value in pairs:
        if key in row:
            raise DuplicateManifestKey("duplicate OCR manifest key")
        row[key] = value
    return row


async def evaluate(path):
    rows = [
        json.loads(line, object_pairs_hook=_unique_keys)
        for line in path.read_text(encoding="utf-8").splitlines()
    ]
    if Counter(row["layer"] for row in rows) != TARGETS:
        raise ValueError("required strata 15/10/5/5/5")
    provider = offline_provider(OcrSettings())
    if provider is None:
        raise ValueError("set ODIRAG_OCR_PROVIDER=local only for the isolated worker")
    result = {layer: Counter() for layer in TARGETS}
    seen = set()
    for row in rows:
        relative = Path(row["file"])
        file = (path.parent / relative).resolve()
        if (
            relative.is_absolute()
            or not file.is_relative_to(path.parent.resolve())
            or not file.is_file()
            or file.stat().st_size > 50 * 1024 * 1024
        ):
            raise ValueError("invalid page input")
        raw = file.read_bytes()
        digest = hashlib.sha256(raw).digest()
        if digest in seen or row.get("human_checked") is not True:
            raise ValueError("duplicate or unreviewed page")
        seen.add(digest)
        start = perf_counter()
        output = await provider.recognize(raw, file_type=file.suffix[1:], filename="")
        duration = perf_counter() - start
        if len(output.pages) > 1:
            raise ValueError("one page per file required")
        # An empty tuple means no page count was returned (including over-limit
        # PDFs). A single empty string is a known page rejected by the engine.
        verified = output.pages == (output.text,)
        accepted = verified and output.status == "success"
        stats = result[row["layer"]]
        stats.update(
            metrics(row["text"], output.text if accepted else "", row["fields"])
        )
        stats["unverified_pages"] += int(not verified)
        stats["failed"] += int(not accepted)
        stats["ms"] += round(duration * 1000)
        stats["pages"] += 1
    report = {
        layer: {
            **stats,
            "raw_cer": stats["raw_edits"] / stats["raw_chars"],
            "raw_field_accuracy": (
                stats["raw_correct"] / stats["fields"] if stats["fields"] else None
            ),
            "cer": stats["edits"] / stats["chars"],
            "field_accuracy": (
                stats["correct"] / stats["fields"] if stats["fields"] else None
            ),
            "mean_ms": stats["ms"] / stats["pages"],
        }
        for layer, stats in result.items()
    }
    print(
        json.dumps(
            {
                "version": provider.version,
                "layers": report,
                "child_peak_rss_kib": resource.getrusage(
                    resource.RUSAGE_CHILDREN
                ).ru_maxrss,
            }
        )
    )
    clear = report["clear"]
    return (
        all(layer["unverified_pages"] == 0 for layer in report.values())
        and max(clear["cer"], clear["raw_cer"]) <= 0.03
        and min(clear["field_accuracy"] or 0, clear["raw_field_accuracy"] or 0) >= 0.95
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args()
    try:
        passed = asyncio.run(evaluate(args.manifest))
    except DuplicateManifestKey:
        # Don't expose the offending key, row, or path from a private manifest.
        print("Invalid OCR manifest: duplicate JSON key", file=sys.stderr)
        raise SystemExit(2) from None
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        # JSON decoding may fail before the hook runs. File errors can include
        # private paths and invalid inputs can include reference text.
        print(
            "Check OCR manifest, page inputs and local OCR configuration",
            file=sys.stderr,
        )
        raise SystemExit(2) from None
    raise SystemExit(0 if passed else 1)
