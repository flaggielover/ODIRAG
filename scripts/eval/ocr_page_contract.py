"""Compare offline observations to the frozen v1 page evidence matrix."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

MATRIX = Path(__file__).resolve().parents[2] / "docs/v2/datasets/ocr_page_contract_v1.jsonl"
DIGEST = "08433e9d500cb72f5dbaeea680366650c73182d3d92de6c38adff33870a03ccd"
FIELDS = ("status", "readable", "missing", "decision", "cited", "notice")


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _load_matrix() -> dict[str, dict[str, Any]]:
    raw = MATRIX.read_bytes()
    if hashlib.sha256(raw).hexdigest() != DIGEST:
        raise ValueError("unexpected page contract digest")
    cases = [json.loads(line, object_pairs_hook=_unique) for line in raw.decode().splitlines()]
    expected = {case["id"]: case["expected"] for case in cases}
    if len(expected) != len(cases) or len(expected) != 67:
        raise ValueError("invalid frozen case count")
    return expected


def _row(line: bytes) -> dict[str, Any]:
    if len(line) > 4096:
        raise ValueError("oversized observation")
    row = json.loads(line.decode(), object_pairs_hook=_unique)
    if not isinstance(row, dict) or row.keys() != {"id", *FIELDS}:
        raise ValueError("invalid observation fields")
    if not all(isinstance(row[key], str) for key in ("id", "status", "decision")):
        raise ValueError("expected strings")
    for key in ("readable", "missing", "cited", "notice"):
        pages = row[key]
        if not isinstance(pages, list) or any(type(page) is not int for page in pages):
            raise ValueError("expected integer page list")
    return row


def compare(path: Path) -> list[str]:
    remaining = _load_matrix()
    errors: list[str] = []
    with path.open("rb") as stream:
        while line := stream.readline(4097):
            observation = _row(line)
            case_id = observation["id"]
            if case_id not in remaining:
                raise ValueError("unknown or repeated case")
            expected = remaining.pop(case_id)
            for field in FIELDS:
                if observation[field] != expected[field]:
                    errors.append(f"{case_id} {field}")
    errors.extend(f"{case_id} absent" for case_id in remaining)
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("observations", type=Path, help="Candidate JSONL, one observation per case")
    path = parser.parse_args().observations
    try:
        errors = compare(path)
    except (OSError, ValueError, RecursionError):
        print("Invalid v1 matrix or observation file", file=sys.stderr)
        return 2
    for error in errors:
        print(error, file=sys.stderr)
    if errors:
        return 1
    print("67/67 offline page decisions match. OCR and production behavior remain unverified.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
