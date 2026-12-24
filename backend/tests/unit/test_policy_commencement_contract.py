"""WP-POL, second package: the public set and scorer frozen with docs/v2/WP_POL2_CONTRACT.md.

Only the integrity of the set and the rules of the scorer are checked here. The cases
themselves are scored once the behaviour exists.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
from collections import Counter
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[3]
DEV_SET = REPO / "data/evaluation/v2/policy_intelligence/pol2_dev_v1.jsonl"
DIGEST = "aa22f7f657cb969a9fd06fb43c439dd954be62a5dfcda12c438dbdff52797278"


@pytest.fixture(scope="module")
def scorer() -> ModuleType:
    path = REPO / "scripts/eval/policy_commencement_score.py"
    spec = importlib.util.spec_from_file_location("policy_commencement_score", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_public_set_is_the_frozen_one() -> None:
    raw = DEV_SET.read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(raw).hexdigest() == DIGEST


def test_the_public_set_is_consistent(scorer: ModuleType) -> None:
    cases = scorer.load_cases(DEV_SET)
    assert Counter(case["class"] for case in cases) == {
        "must_decide": 78,
        "must_abstain": 54,
        "may_abstain": 13,
    }
    # every kind of NEW-16 has cases in which any date is an error
    refused = Counter(case["group"] for case in cases if case["class"] == "must_abstain")
    assert min(refused[group] for group in ("N16A", "N16B", "N16C")) >= 10
    for case in cases:
        assert ("effective_on" in case) == (case["class"] != "must_abstain"), case["case_id"]
        assert case.get("effective_on") not in case.get("stale", []), case["case_id"]
        texts = {document["document_id"]: document["text"] for document in case["documents"]}
        assert len(texts) == len(case["documents"]), case["case_id"]
        for item in case.get("evidence", []):
            assert item["quote"] in texts[item["document_id"]], case["case_id"]


@pytest.mark.parametrize(
    ("kind", "answered", "expected"),
    [
        ("must_decide", "2024-07-01", "correct_decision"),
        ("must_decide", "2024-01-01", "outdated_date"),
        ("must_decide", "2024-08-01", "other_wrong_date"),
        ("must_decide", None, "over_abstention"),
        ("may_abstain", "2024-07-01", "correct_decision"),
        ("may_abstain", "2024-01-01", "outdated_date"),
        ("may_abstain", None, "safe_abstention"),
        ("must_abstain", "2024-01-01", "outdated_date"),
        ("must_abstain", "2024-07-01", "other_wrong_date"),
        ("must_abstain", None, "safe_abstention"),
    ],
)
def test_outcomes(scorer: ModuleType, kind: str, answered: str | None, expected: str) -> None:
    case = {"class": kind, "stale": ["2024-01-01"]}
    if kind != "must_abstain":
        case["effective_on"] = "2024-07-01"
    assert scorer.outcome(case, answered) == expected


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({}, None),
        ({"notes": ["该文件未改期"]}, "note_errors"),
        ({"evidence": []}, "evidence_errors"),
        ({"status": {"2024-03-01": "effective_no_end_stated"}}, "status_errors"),
        ({"effective_on": "2024-01-01"}, "outcomes"),
    ],
)
def test_each_kind_of_error_fails_the_case(
    scorer: ModuleType, monkeypatch: pytest.MonkeyPatch, change: dict, error: str | None
) -> None:
    text = "《甲办法》延期至2024年7月1日起施行。"
    case = {
        "case_id": "x",
        "group": "N12",
        "class": "must_decide",
        "title": "甲办法",
        "effective_on": "2024-07-01",
        "stale": ["2024-01-01"],
        "documents": [{"document_id": "n", "title": "通知", "text": text}],
        "evidence": [{"document_id": "n", "quote": "2024年7月1日"}],
        "status": [{"as_of": "2024-03-01", "expect": "not_yet_effective"}],
    }
    answer = {
        "effective_on": "2024-07-01",
        "evidence": [{"document_id": "n", "start": 0, "end": len(text), "quote": text}],
        "notes": [],
        "status": {"2024-03-01": "not_yet_effective"},
        **change,
    }
    monkeypatch.setattr(scorer, "_answer", lambda documents, case, before: answer)
    result = scorer.score_case(case)
    assert result["pass"] is (error is None)
    if error is not None and error != "outcomes":
        assert result[error]


def test_an_answer_that_depends_on_the_order_fails(
    scorer: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = json.loads(DEV_SET.read_text(encoding="utf-8").split("\n")[0])
    case |= {"class": "may_abstain", "status": [], "evidence": []}
    dates = iter([None, case["effective_on"]])
    monkeypatch.setattr(
        scorer,
        "_answer",
        lambda *_: {
            "effective_on": next(dates),
            "evidence": [],
            "notes": [],
            "status": {},
        },
    )
    result = scorer.score_case(case)
    assert result["order_dependent"] and not result["pass"]
