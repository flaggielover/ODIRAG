"""Check one case of the synthetic policy-intelligence regression set.

A case (``data/evaluation/v2/policy_intelligence/regression_dev_v1.jsonl``) holds
short synthetic documents and expectations of four types:

* ``fact``: a field of one document's record has this value (``None`` = absent);
* ``repeal``: an attribute of the document's only repeal relation;
* ``status``: ``status_as_of`` gives this status (optionally with a jurisdiction);
* ``conflicts``: number of conflicts (and of those with a resolution).

The expected values encode design decisions of the v2 extractor; the set is a
development regression check, not gold data and not a generalisation measure.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from app.policy_intelligence.conflicts import detect_conflicts
from app.policy_intelligence.extraction import PolicyFactExtractor
from app.policy_intelligence.models import PolicyRecord, RelationKind
from app.policy_intelligence.temporal import PolicyKnowledgeBase


def _plain(value: Any) -> Any:
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    if hasattr(value, "value") and not isinstance(value, (str, int)):
        return value.value  # enums
    return value


def _repeal_attribute(record: PolicyRecord, name: str) -> Any:
    repeals = [item for item in record.relations if item.kind is RelationKind.REPEALS]
    if len(repeals) != 1:
        return f"{len(repeals)} repeal relations"
    if name == "transition_count":
        return len(repeals[0].transition)
    return _plain(getattr(repeals[0], name))


def check_case(case: dict[str, Any]) -> list[dict[str, Any]]:
    """One row per expectation: expected, actual and whether they agree."""

    extractor = PolicyFactExtractor()
    records = {
        doc["document_id"]: extractor.extract(
            doc["document_id"],
            doc["text"],
            title=doc.get("title") or "",
            kind=doc.get("document_kind"),
        )
        for doc in case["documents"]
    }
    kb = PolicyKnowledgeBase(list(records.values()))
    rows = []
    for expect in case["expect"]:
        kind = expect["type"]
        actual: Any
        if kind == "fact":
            actual = _plain(records[expect["document_id"]].value(expect["field"]))
        elif kind == "repeal":
            actual = _repeal_attribute(records[expect["document_id"]], expect["field"])
        elif kind == "status":
            assessment = kb.status_as_of(
                expect["title"],
                date.fromisoformat(expect["as_of"]),
                jurisdiction=expect.get("jurisdiction"),
            )
            actual = assessment.status.value
        elif kind == "conflicts":
            conflicts = detect_conflicts(list(records.values()))
            actual = len(conflicts)
            if "resolved" in expect:
                actual = [actual, sum(item.resolution is not None for item in conflicts)]
        else:
            raise ValueError(f"unknown expectation type {kind!r}")
        expected = expect.get("status", expect.get("value", expect.get("count")))
        if kind == "conflicts" and "resolved" in expect:
            expected = [expect["count"], expect["resolved"]]
        rows.append(
            {
                "case_id": case["case_id"],
                "finding": case["finding"],
                "expect": expect,
                "actual": actual,
                "pass": actual == expected,
            }
        )
    return rows
