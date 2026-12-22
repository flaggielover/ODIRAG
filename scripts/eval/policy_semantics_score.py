"""Score the policy status rules on a set of synthetic cases (PI-2, S1-S6).

usage (from backend/): python ../scripts/eval/policy_semantics_score.py [CASES.jsonl] [--json]

Works on the public development set and, unchanged, on a sealed set with the same
schema (docs/v2/PI2_SEMANTIC_CONTRACT.md). A case asks for the status of one policy
on one day and belongs to one of three classes:

* ``must_decide``: exactly the expected status; abstaining is an error too;
* ``must_abstain``: ``unknown`` or ``repeal_unresolved``; any definite status is an error;
* ``may_abstain``: the expected status or an abstention.

An abstention is never counted as a correct decision. Every order of the documents
is evaluated and must give the same assessment. Exit code 1 when any case fails.
"""

from __future__ import annotations

import argparse
import itertools
import json
import sys
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
DEV_SET = ROOT / "data/evaluation/v2/policy_intelligence/pi2_semantic_dev_v1.jsonl"

CLASSES = ("must_decide", "must_abstain", "may_abstain")
ABSTAINED = frozenset({"unknown", "repeal_unresolved"})
OUTCOMES = ("correct_decision", "wrong_decision", "safe_abstention", "over_abstention")


def load_cases(path: Path) -> list[dict[str, Any]]:
    cases = [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n") if line]
    identifiers = Counter(case["case_id"] for case in cases)
    if repeated := [name for name, count in identifiers.items() if count > 1]:
        raise SystemExit(f"repeated case ids: {repeated}")
    if unknown := [case["case_id"] for case in cases if case["class"] not in CLASSES]:
        raise SystemExit(f"unknown class in: {unknown}")
    return cases


def outcome(case: dict[str, Any], status: str) -> str:
    if status in ABSTAINED:
        return "over_abstention" if case["class"] == "must_decide" else "safe_abstention"
    if case["class"] == "must_abstain" or status != case["status"]:
        return "wrong_decision"
    return "correct_decision"


def _assess(documents: list[dict[str, Any]], case: dict[str, Any]) -> dict[str, Any]:
    from app.policy_intelligence.extraction import PolicyFactExtractor
    from app.policy_intelligence.temporal import PolicyKnowledgeBase

    records = [
        PolicyFactExtractor().extract(
            doc["document_id"], doc["text"], title=doc["title"], kind=doc.get("kind")
        )
        for doc in documents
    ]
    return (
        PolicyKnowledgeBase(records)
        .status_as_of(case["title"], date.fromisoformat(case["as_of"]))
        .as_dict()
    )


def _evidence_errors(case: dict[str, Any], assessment: dict[str, Any]) -> list[str]:
    """Quotes that are not in the document they cite, and required quotes not cited."""

    texts = {doc["document_id"]: doc["text"] for doc in case["documents"]}
    errors = [
        f"misattributed: {item['quote'][:30]}"
        for item in assessment["evidence"]
        if texts.get(item["document_id"], "")[item["start"] : item["end"]] != item["quote"]
    ]
    for needed in case.get("evidence", []):
        if not any(
            item["document_id"] == needed["document_id"] and needed["quote"] in item["quote"]
            for item in assessment["evidence"]
        ):
            errors.append(f"not cited: {needed['document_id']}:{needed['quote'][:30]}")
    return errors


def score_case(case: dict[str, Any]) -> dict[str, Any]:
    orders = [_assess(list(order), case) for order in itertools.permutations(case["documents"])]
    first = orders[0]
    notes = "\n".join(first["notes"])
    result = {
        "case_id": case["case_id"],
        "group": case["group"],
        "class": case["class"],
        "status": first["status"],
        "outcomes": sorted({outcome(case, item["status"]) for item in orders}),
        "order_dependent": any(item != first for item in orders),
        "evidence_errors": _evidence_errors(case, first),
        "note_errors": [
            *(f"missing: {text}" for text in case.get("notes_include", []) if text not in notes),
            *(f"present: {text}" for text in case.get("notes_exclude", []) if text in notes),
        ],
        "notes": first["notes"],
    }
    result["pass"] = not (
        {"wrong_decision", "over_abstention"} & set(result["outcomes"])
        or result["order_dependent"]
        or result["evidence_errors"]
        or result["note_errors"]
    )
    return result


def summarize(results: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    table: dict[str, dict[str, int]] = {}
    for group in [*sorted({row["group"] for row in results}), "total"]:
        rows = [row for row in results if group in (row["group"], "total")]
        table[group] = {
            "cases": len(rows),
            "passed": sum(row["pass"] for row in rows),
            **{name: sum(name in row["outcomes"] for row in rows) for name in OUTCOMES},
            "unknown": sum(row["status"] in ABSTAINED for row in rows),
            "order_dependent": sum(row["order_dependent"] for row in rows),
            "evidence_errors": sum(bool(row["evidence_errors"]) for row in rows),
            "note_errors": sum(bool(row["note_errors"]) for row in rows),
        }
    return table


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("cases", nargs="?", type=Path, default=DEV_SET)
    parser.add_argument("--json", action="store_true", help="print every result as JSON")
    args = parser.parse_args(argv)
    results = [score_case(case) for case in load_cases(args.cases)]
    table = summarize(results)
    if args.json:
        print(json.dumps({"summary": table, "results": results}, ensure_ascii=False, indent=1))
    else:
        columns = list(table["total"])
        print("group | " + " | ".join(columns))
        for group, row in table.items():
            print(f"{group} | " + " | ".join(str(row[name]) for name in columns))
        for row in results:
            if not row["pass"]:
                print("FAIL", row["case_id"], row["status"], row["outcomes"], end=" ")
                print(row["evidence_errors"], row["note_errors"], "order" * row["order_dependent"])
    return 0 if all(row["pass"] for row in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
