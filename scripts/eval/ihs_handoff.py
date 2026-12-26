"""Private, offline reconciliation of sealed pairs, blind votes and G4 outputs."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

import ihs_preflight
import independent_set as ihs

ROLES = ("baseline", "candidate")
FILES = ("register", "ballots", "scores", "inventory")


def require(ok: bool) -> None:
    if not ok:
        raise ValueError("invalid handoff")


def fields(obj: Any, *names: str) -> None:
    require(isinstance(obj, dict) and obj.keys() == set(names))


def digest(value: Any) -> None:
    require(isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None)


def decode(raw: bytes, pin: str) -> Any:
    require(hashlib.sha256(raw).hexdigest() == pin)
    return ihs.load_strict_json(raw.decode("utf-8"))


def check_runs(runs: Any, candidate: Any) -> None:
    fields(runs, *ROLES)
    for run in runs.values():
        fields(run, "run_sha256", "corpus_sha256", "index_sha256")
        for value in run.values():
            digest(value)
    baseline = runs["baseline"]
    require(baseline["run_sha256"] != candidate == runs["candidate"]["run_sha256"])
    for name in ("corpus_sha256", "index_sha256"):
        require(baseline[name] == runs["candidate"][name])


def check_vote(link: Any, score: Any, ballots: Any, used: set[str]) -> None:
    fields(link, "blind_id", "response_sha256", "refused")
    token = link["blind_id"]
    require(isinstance(token, str) and re.fullmatch("[0-9a-f]{32}", token) is not None)
    require(token not in used)
    used.add(token)
    digest(link["response_sha256"])
    vote = ballots[token]
    fields(vote, "response_sha256", "score")
    require(link["response_sha256"] == vote["response_sha256"])
    # Compare JSON types too. Python equality identifies false with zero.
    require(
        json.dumps(vote["score"], sort_keys=True) == json.dumps(score, sort_keys=True)
    )
    require(link["refused"] is (score["action"] != "answer"))


def reconcile(
    pub: Any, expected: str, register: Any, ballots: Any, scores: Any, inventory: Any
) -> dict[str, Any]:
    # Enforce the existing formal preflight without releasing its metrics.
    ihs_preflight.report(pub, scores, expected)
    fields(register, "commitment_sha256", "runs", "items")
    fields(inventory, "commitment_sha256", "run_sha256", "outputs")
    require(register["commitment_sha256"] == expected == inventory["commitment_sha256"])
    check_runs(register["runs"], inventory["run_sha256"])
    items = register["items"]
    outputs = inventory["outputs"]
    keys = pub["item_sha256"]
    fields(items, *keys)
    fields(outputs, *keys)
    require(isinstance(ballots, dict) and len(ballots) == len(keys) * len(ROLES))
    used = set(keys)
    for key, row in items.items():
        fields(row, "expected_behavior", *ROLES)
        pair = scores["pairs"][key]
        require(row["expected_behavior"] == pair["expected_behavior"])
        for role in ROLES:
            check_vote(row[role], pair[role], ballots, used)
        output = outputs[key]
        fields(output, "refused", "response_sha256")
        require(output["refused"] is row["candidate"]["refused"])
        require(output["response_sha256"] == row["candidate"]["response_sha256"])
    return {
        "pairs": len(items),
        "ballots": len(ballots),
        "scope": "mapping_only",
        "release_authorized": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("commitment", *FILES):
        parser.add_argument(f"--{name}", type=Path, required=True)
        parser.add_argument(f"--expect-{name}-sha256", required=True)
    args = vars(parser.parse_args(argv))
    try:
        pub = ihs.load_strict_json(args["commitment"].read_bytes().decode("utf-8"))
        data = {
            name: decode(args[name].read_bytes(), args[f"expect_{name}_sha256"])
            for name in FILES
        }
        result = reconcile(pub, args["expect_commitment_sha256"], **data)
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        RecursionError,
        OverflowError,
    ):
        print("Invalid handoff. No records released.", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
