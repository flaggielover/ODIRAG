"""Score the commencement date of a policy after later notices (WP-POL, POL-2).

usage (from backend/): python ../scripts/eval/policy_commencement_score.py [CASES.jsonl] [--json]

Works on the public development set and, unchanged, on a sealed set with the same
schema (docs/v2/WP_POL2_CONTRACT.md). A case asks from which day one policy applies,
given all documents of the case, and belongs to one of three classes:

* ``must_decide``: exactly the expected date; abstaining is an error too;
* ``must_abstain``: no date; any date is an error;
* ``may_abstain``: the expected date or no date.

An abstention is never counted as a correct decision. A wrong date listed in the case's
``stale`` dates is counted apart, as an outdated date. ``status`` lists days on which
``status_as_of`` must agree with the answer; the days are not checked when a case that
may abstain does. Every order of the documents must give the same answer.
Exit code 1 when any case fails.

``--before`` scores the date read from the policy's own records alone, which is what
the package offered before POL-2. It exists for the comparison in the contract.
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
DEV_SET = ROOT / "data/evaluation/v2/policy_intelligence/pol2_dev_v1.jsonl"

CLASSES = ("must_decide", "must_abstain", "may_abstain")
ABSTAINED = frozenset({"unknown", "repeal_unresolved"})
OUTCOMES = (
    "correct_decision",
    "outdated_date",
    "other_wrong_date",
    "safe_abstention",
    "over_abstention",
)
WRONG = frozenset({"outdated_date", "other_wrong_date", "over_abstention"})
# The corpus is never complete: that no notice was found is all that can be said.
OVERCLAIMS = ("未改期", "没有改期", "未曾改期", "未延期", "没有延期")


def load_cases(path: Path) -> list[dict[str, Any]]:
    cases = [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n") if line]
    identifiers = Counter(case["case_id"] for case in cases)
    if repeated := [name for name, count in identifiers.items() if count > 1]:
        raise SystemExit(f"repeated case ids: {repeated}")
    if unknown := [case["case_id"] for case in cases if case["class"] not in CLASSES]:
        raise SystemExit(f"unknown class in: {unknown}")
    return cases


def outcome(case: dict[str, Any], answered: str | None) -> str:
    if answered is None:
        return "over_abstention" if case["class"] == "must_decide" else "safe_abstention"
    if case["class"] != "must_abstain" and answered == case["effective_on"]:
        return "correct_decision"
    return "outdated_date" if answered in case.get("stale", []) else "other_wrong_date"


def _own_date(base: Any, title: str) -> dict[str, Any]:
    record = base.merged(title)
    fact = None if record is None else record.get("effective_on")
    known = fact is not None and isinstance(fact.value, date)
    return {
        "effective_on": fact.value.isoformat() if known else None,
        "evidence": [item.as_dict() for item in fact.evidence] if known else [],
        "notes": [],
    }


def _answer(documents: list[dict[str, Any]], case: dict[str, Any], before: bool) -> dict[str, Any]:
    from app.policy_intelligence.extraction import PolicyFactExtractor
    from app.policy_intelligence.temporal import PolicyKnowledgeBase

    base = PolicyKnowledgeBase(
        [
            PolicyFactExtractor().extract(
                doc["document_id"],
                doc["text"],
                title=doc["title"],
                kind=doc.get("kind"),
            )
            for doc in documents
        ]
    )
    answer = (
        _own_date(base, case["title"]) if before else base.commencement_of(case["title"]).as_dict()
    )
    answer["status"] = {
        item["as_of"]: base.status_as_of(
            case["title"], date.fromisoformat(item["as_of"])
        ).status.value
        for item in case.get("status", [])
    }
    return answer


def _evidence_errors(case: dict[str, Any], answer: dict[str, Any]) -> list[str]:
    """Quotes that are not in the document they cite, and required quotes not cited."""

    texts = {doc["document_id"]: doc["text"] for doc in case["documents"]}
    errors = [
        f"misattributed: {item['quote'][:30]}"
        for item in answer["evidence"]
        if texts.get(item["document_id"], "")[item["start"] : item["end"]] != item["quote"]
    ]
    if case["class"] == "may_abstain" and answer["effective_on"] is None:
        return errors
    for needed in case.get("evidence", []):
        if not any(
            item["document_id"] == needed["document_id"] and needed["quote"] in item["quote"]
            for item in answer["evidence"]
        ):
            errors.append(f"not cited: {needed['document_id']}:{needed['quote'][:30]}")
    return errors


def _status_errors(case: dict[str, Any], answer: dict[str, Any]) -> list[str]:
    if case["class"] == "may_abstain" and answer["effective_on"] is None:
        return []
    return [
        f"{item['as_of']}: {answer['status'][item['as_of']]}, expected {item['expect']}"
        for item in case.get("status", [])
        if answer["status"][item["as_of"]] != item["expect"]
        and not (item["expect"] == "unknown" and answer["status"][item["as_of"]] in ABSTAINED)
    ]


def score_case(case: dict[str, Any], *, before: bool = False) -> dict[str, Any]:
    orders = [
        _answer(list(order), case, before) for order in itertools.permutations(case["documents"])
    ]
    first = orders[0]
    notes = "\n".join(first["notes"])
    result = {
        "case_id": case["case_id"],
        "group": case["group"],
        "class": case["class"],
        "effective_on": first["effective_on"],
        "outcomes": sorted({outcome(case, item["effective_on"]) for item in orders}),
        "order_dependent": any(item != first for item in orders),
        "evidence_errors": _evidence_errors(case, first),
        "status_errors": _status_errors(case, first),
        "note_errors": [
            *(f"missing: {text}" for text in case.get("notes_include", []) if text not in notes),
            *(
                f"present: {text}"
                for text in (*OVERCLAIMS, *case.get("notes_exclude", []))
                if text in notes
            ),
        ],
        "notes": first["notes"],
    }
    result["pass"] = not (
        WRONG & set(result["outcomes"])
        or result["order_dependent"]
        or result["evidence_errors"]
        or result["status_errors"]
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
            "order_dependent": sum(row["order_dependent"] for row in rows),
            **{
                name: sum(bool(row[name]) for row in rows)
                for name in ("evidence_errors", "status_errors", "note_errors")
            },
        }
    return table


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("cases", nargs="?", type=Path, default=DEV_SET)
    parser.add_argument("--json", action="store_true", help="print every result as JSON")
    parser.add_argument("--before", action="store_true", help="score the policy's own date only")
    args = parser.parse_args(argv)
    results = [score_case(case, before=args.before) for case in load_cases(args.cases)]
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
                print(
                    "FAIL",
                    row["case_id"],
                    row["effective_on"],
                    row["outcomes"],
                    end=" ",
                )
                print(
                    row["evidence_errors"],
                    row["status_errors"],
                    row["note_errors"],
                    end=" ",
                )
                print("order" * row["order_dependent"])
    return 0 if all(row["pass"] for row in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
