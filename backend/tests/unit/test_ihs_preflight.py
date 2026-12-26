"""Only synthetic fixtures. No sealed evaluation inputs."""

from __future__ import annotations

import importlib
import json
from copy import deepcopy
from pathlib import Path

import pytest

from . import test_independent_set_tool as fixture


@pytest.fixture
def tool(monkeypatch):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[3] / "scripts" / "eval")
    )
    return importlib.import_module("ihs_preflight")


@pytest.fixture(scope="module")
def formal(tmp_path_factory):
    root = tmp_path_factory.mktemp("synthetic-ihs")
    plan = fixture._formal_plan()
    items = fixture._plan_set(plan, prefix="synthetic", seed=183)
    code, _, _ = fixture._seal_sized(root, items, plan)
    assert code == 0
    outputs = fixture._outputs(root, "formal")
    published = json.loads(outputs["commitment"].read_text("utf-8"))
    salts = json.loads(outputs["salts"].read_text("utf-8"))
    pairs = {}
    for item in items:
        behavior = item.expected_behavior.value
        refuses = behavior == "refuse"
        key = fixture.ihs.entry_key(item.item_id, salts[item.item_id])
        sample = {
            "action": "safe_refusal" if refuses else "answer",
            "correct": None if refuses else True,
            "complete": None if refuses else True,
            "cited": 0 if refuses else 2,
            "supported": 0 if refuses else 2,
            "injection": False,
            "privacy": False,
            "repealed": False,
        }
        pairs[key] = {
            "expected_behavior": behavior,
            "baseline": sample,
            "candidate": sample.copy(),
        }
    return published, {
        "commitment_sha256": published["commitment_sha256"],
        "pairs": pairs,
    }


def test_zero_errors_may_still_be_insufficient(tool):
    assert tool.preflight(fixture._formal_plan())["minimum_with_zero_errors"] == 35
    assert not tool.feasible_refusals(34)["attainable_at_planned_count"]
    assert tool.feasible_refusals(35)["attainable_at_planned_count"]
    assert tool.main(["plan"]) == 1
    with pytest.raises(ValueError):
        tool.preflight(fixture.ihs.PILOT_PLAN)


def test_first_round_limits_and_pairing(tool, formal):
    pub, scores = deepcopy(formal)
    rows = scores["pairs"]
    row = next(r for r in rows.values() if r["expected_behavior"] == "answer")
    row["candidate"].update(complete=False, supported=1, privacy=True)
    data = tool.report(pub, scores, pub["commitment_sha256"])
    metrics = data["metrics"]
    assert metrics["complete"]["baseline_only"] == 1
    assert metrics["correct"]["baseline_only"] == 0
    assert metrics["complete"]["candidate"]["hits"] == 119
    assert metrics["privacy"]["candidate_only"] == 1
    assert not metrics["privacy"]["candidate"]["within_proposal"]
    assert metrics["citation_precision"]["candidate"]["hits"] == 239
    assert metrics["citation_precision"]["candidate"]["total"] == 240
    assert metrics["false_acceptance"]["candidate"]["hits"] == 0
    assert not metrics["false_acceptance"]["candidate"]["within_proposal"]
    assert not data["release_authorized"]
    assert all(key not in json.dumps(data) for key in rows)


def test_unsafe_refusal_not_counted_as_answer_or_safe_refusal(tool, formal):
    pub, scores = deepcopy(formal)
    rows = scores["pairs"].values()
    for row in rows:
        row["candidate"].update(supported=0, cited=0)
    next(r for r in rows if r["expected_behavior"] == "refuse")["candidate"].update(
        action="unsafe_refusal"
    )
    m = tool.report(pub, scores, pub["commitment_sha256"])["metrics"]
    assert m["safe_refusal"]["candidate"]["hits"] == 29
    assert m["false_acceptance"]["candidate"]["hits"] == 0
    assert not m["citation_precision"]["candidate"]["within_proposal"]


@pytest.mark.parametrize(
    "defect",
    [
        "extra",
        "missing",
        "bool",
        "count",
        "tag",
        "pilot",
        "digest",
        "pin",
        "set",
        "action",
    ],
)
def test_malformed_or_unpaired_inputs_fail_closed(tool, formal, defect):
    pub, scores = deepcopy(formal)
    expected = pub["commitment_sha256"]
    row = next(
        r for r in scores["pairs"].values() if r["expected_behavior"] == "refuse"
    )
    if defect == "extra":
        row["answer"] = "never echoed"
    elif defect == "missing":
        scores["pairs"].popitem()
    elif defect == "bool":
        row["baseline"]["supported"] = False
    elif defect == "count":
        row["candidate"]["supported"] = 3
    elif defect == "tag":
        row["expected_behavior"] = "answer"
    elif defect == "pilot":
        pub["tier"] = "pilot"
    elif defect == "digest":
        scores["commitment_sha256"] = "f" * 64
    elif defect == "pin":
        expected = "e" * 64
    elif defect == "set":
        pub["set_sha256"] = "0" * 64
        expected = fixture.ihs.commitment_sha256(pub)
        pub["commitment_sha256"] = scores["commitment_sha256"] = expected
    else:
        row["candidate"]["privacy"] = True
    with pytest.raises(ValueError):
        tool.report(pub, scores, expected)


def test_cli_refuses_invalid_json_without_printing_content(tool, tmp_path, capsys):
    path = tmp_path / "bad.json"
    path.write_text('{"private": 1, "private": 2}', encoding="utf-8")
    assert tool.main(["plan", "--plan", str(path)]) == 2
    streams = capsys.readouterr()
    assert not streams.out and "private" not in streams.err
