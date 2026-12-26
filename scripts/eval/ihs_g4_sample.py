"""Private G4 sample preparation and reconciliation only. No answers or approvals."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

import independent_set as ihs

HEX = re.compile("[0-9a-f]{64}")


def _require(ok: bool) -> None:
    if not ok:
        raise ValueError("invalid G4 input")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _digest(value: Any) -> str:
    return _sha(
        json.dumps(
            value,
            ensure_ascii=True,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def _hex(value: Any) -> bool:
    return isinstance(value, str) and HEX.fullmatch(value) is not None


def _validate(pub: dict[str, Any], inventory: dict[str, Any], commitment: str) -> None:
    _require(not ihs.published_problems(pub))
    _require(pub["tier"] == "formal" and pub["formal_acceptance"] is True)
    _require(pub["commitment_sha256"] == commitment)
    entries = pub["item_sha256"]
    _require(
        pub["set_sha256"]
        == _sha("\n".join(f"{k} {entries[k]}" for k in sorted(entries)))
    )
    _require(
        isinstance(inventory, dict)
        and set(inventory) == {"commitment_sha256", "run_sha256", "outputs"}
    )
    _require(
        inventory["commitment_sha256"] == commitment and _hex(inventory["run_sha256"])
    )
    outputs = inventory["outputs"]
    _require(isinstance(outputs, dict) and outputs.keys() == entries.keys())
    for row in outputs.values():
        _require(isinstance(row, dict) and set(row) == {"refused", "response_sha256"})
        _require(type(row["refused"]) is bool and _hex(row["response_sha256"]))


def draw(
    pub: dict[str, Any], raw: bytes, commitment: str, freeze: str, seed: str
) -> dict[str, Any]:
    """Pin exact bytes before an independent seed is drawn. Never inspect a gold label."""
    _require(hashlib.sha256(raw).hexdigest() == freeze and _hex(seed))
    inventory = ihs.load_strict_json(raw.decode("utf-8"))
    _validate(pub, inventory, commitment)
    outputs = inventory["outputs"]
    selected = {}
    for refused, count in ((True, 10), (False, 20)):
        keys = [key for key, row in outputs.items() if row["refused"] is refused]
        _require(len(keys) >= count)
        ranked = sorted(
            keys, key=lambda key: (_sha(f"g4-v1/{freeze}/{seed}/{key}"), key)
        )
        for key in ranked[:count]:
            selected[key] = {**outputs[key], "serious_error": None}
    return {
        "schema": "g4-v1",
        "commitment_sha256": commitment,
        "run_sha256": inventory["run_sha256"],
        "inventory_sha256": freeze,
        "seed": seed,
        "reviews": selected,
    }


def reconcile(expected: dict[str, Any], review: dict[str, Any]) -> dict[str, Any]:
    """Only the thirty manual booleans may differ from the reproduced packet."""
    _require(isinstance(review, dict) and isinstance(review.get("reviews"), dict))
    marks = review["reviews"]
    _require(marks.keys() == expected["reviews"].keys())
    decisions = []
    for row in marks.values():
        _require(isinstance(row, dict) and type(row.get("serious_error")) is bool)
        decisions.append(row["serious_error"])
    normalized = {
        **review,
        "reviews": {k: {**v, "serious_error": None} for k, v in marks.items()},
    }
    _require(_digest(normalized) == _digest(expected))
    return {
        "scope": "manual_review_reconciliation_only",
        "count": len(decisions),
        "actual_refusals": sum(r["refused"] for r in marks.values()),
        "serious_errors": sum(decisions),
        "owner_signature_verified": False,
        "release_authorized": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commitment", type=Path, required=True)
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--expect-commitment-sha256", required=True)
    parser.add_argument("--expect-inventory-sha256", required=True)
    parser.add_argument("--seed", required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out", type=Path)
    mode.add_argument("--review", type=Path)
    args = parser.parse_args(argv)
    try:
        packet = draw(
            ihs.load_strict_json(args.commitment.read_text("utf-8")),
            args.inventory.read_bytes(),
            args.expect_commitment_sha256,
            args.expect_inventory_sha256,
            args.seed,
        )
        if args.out:
            _require(
                not ihs.output_problems([args.out], [args.commitment, args.inventory])
            )
            ihs.write_outputs([(args.out, json.dumps(packet, indent=2) + "\n", 0o600)])
            print("Private sample created. Owner review required.")
            return 0
        result = reconcile(packet, ihs.load_strict_json(args.review.read_text("utf-8")))
    except (ValueError, KeyError, TypeError, OSError, RecursionError, OverflowError):
        print("Invalid G4 input or output. No decision.", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 1 if result["serious_errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
