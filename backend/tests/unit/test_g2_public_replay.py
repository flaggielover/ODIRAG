"""Exercise the offline comparator only, never grade human cases."""

from __future__ import annotations

import importlib
import json
from pathlib import Path

import pytest


@pytest.fixture
def tool(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[3] / "scripts/eval"))
    return importlib.import_module("g2_public_replay")


def _demo():
    item = {"case_id": "public-1", "passed": True, "details": {"hit": 1}}
    settings = {"metadata": {"applied_parameters": {"n": 3}}}
    metrics = {"p50_latency_ms": 1, "p95_latency_ms": 2, "success": 1}
    row = {"metrics": metrics, "cases": [item], **settings}
    return {
        "config": {"lower_is_better": ["p50_latency_ms", "p95_latency_ms"]},
        "baseline": row,
        "candidate": row,
        "has_regression": False,
        "candidate_failures": [],
        "comparisons": [
            {"name": name, "candidate": val, "baseline": val, "delta": 0, "regression": False}
            for name, val in metrics.items()
        ],
    }


@pytest.fixture
def pair(tmp_path, monkeypatch, tool):
    old, new = tmp_path / "old", tmp_path / "new"
    identity = "1" * 40 + " " + "2" * 40
    scores = [
        {
            "results": [
                {"case_id": "a", "pass": True, "outcomes": ["correct_decision"]},
                {"case_id": "b", "pass": True, "outcomes": ["safe_abstention"]},
            ]
        }
        for _ in tool.SUITES
    ]
    demo = _demo()
    for parent, label in ((old, tool.FROZEN), (new, identity)):
        (parent / "demo").mkdir(parents=True)
        (parent / "id").write_text(label)
        for name, score in zip(tool.SUITES, scores, strict=True):
            (parent / f"{name}.json").write_text(json.dumps(score))
        (parent / "demo/experiment.json").write_text(json.dumps(demo))
    monkeypatch.setattr(tool, "POLICY", tool._digest(scores))
    params = [demo[k]["metadata"]["applied_parameters"] for k in tool.VARIANTS]
    monkeypatch.setattr(tool, "CONFIG", tool._digest([demo["config"], *params]))
    monkeypatch.setattr(tool, "DEMO", tool._digest(tool._demo(demo)))
    return old, new, identity


def _change(root, mutate, path="demo/experiment.json"):
    source = root / path
    value = json.loads(source.read_text())
    mutate(value)
    source.write_text(json.dumps(value))


def test_equal_pairs_never_authorize(tool, pair):
    report = tool.compare(*pair)
    assert not any(report["changes"].values())
    assert not report["review_required"]
    assert not report["g2_authorized"] and not report["release_authorized"]


def test_equal_counts_can_hide_a_new_abstention(tool, pair):
    def swap(suite):
        a, b = suite["results"]
        a["outcomes"], b["outcomes"] = b["outcomes"], a["outcomes"]

    _change(pair[1], swap, "codex_a.json")
    report = tool.compare(*pair)
    assert report["review_required"] and report["changes"]["policy_report"]
    assert report["policy"]["codex_a"]["newly_abstained"] == ["a"]
    assert report["policy"]["codex_a"]["changed"] == ["a", "b"]


@pytest.mark.parametrize("root", [0, 1])
@pytest.mark.parametrize("mutation", ["missing", "extra", "duplicate", "bool"])
def test_exact_case_coverage(tool, pair, root, mutation):
    def change(r):
        items = r["results"]
        if mutation == "missing":
            items.pop()
        if mutation == "extra":
            items.append({"case_id": "x", "pass": True})
        if mutation == "duplicate":
            items[0]["case_id"] = "b"
        if mutation == "bool":
            items[0]["pass"] = 1

    _change(pair[root], change, "dev_v1.json")
    with pytest.raises(ValueError):
        tool.compare(*pair)


def test_known_failure_cannot_be_hidden_by_unchanged_summary(tool, pair):
    _change(pair[1], lambda r: r["results"][0].update({"pass": False}), "dev_r4.json")
    report = tool.compare(*pair)
    assert report["policy"]["dev_r4"]["failures"] == ["a"] and report["review_required"]


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d.update(has_regression=0),
        lambda d: d["candidate"]["metadata"]["applied_parameters"].update(n=99),
        lambda d: d["config"].update(lower_is_better=[]),
        lambda d: d["comparisons"].pop(),
        lambda d: d["comparisons"].append(d["comparisons"][0]),
        lambda d: d["comparisons"][0].update(delta=1),
        lambda d: d["comparisons"][0].update(candidate=True),
        lambda d: d["candidate"]["metrics"].update(p95_latency_ms=False),
        lambda d: d["candidate"]["metrics"].update(p95_latency_ms=float("nan")),
        lambda d: d["candidate"]["metrics"].update(p95_latency_ms=0),
        lambda d: d.update(candidate_failures={}),
        lambda d: d["candidate"]["cases"].clear(),
    ],
)
def test_bad_demo_is_never_clean(tool, pair, mutate):
    _change(pair[1], mutate)
    with pytest.raises(ValueError):
        tool.compare(*pair)


def _slow(d):
    d["candidate"]["metrics"].update(p95_latency_ms=4)
    d["comparisons"][1].update(candidate=4, delta=2, regression=True)


def test_clock_regression_is_not_absorbed_by_content_equality(tool, pair):
    _change(pair[1], _slow)
    with pytest.raises(ValueError):
        tool.compare(*pair)
    _change(pair[1], lambda d: d.update(has_regression=True))
    report = tool.compare(*pair)
    assert report["changes"]["within_run_regression"]
    assert not report["changes"]["demo_non_latency"]
    assert report["clocks"]["trial"]["regression_metrics"] == ["p95_latency_ms"]
    assert report["review_required"]


def test_per_item_changes_in_demo_visible(tool, pair):
    _change(pair[1], lambda d: d["candidate"]["cases"][0]["details"].update(hit=0))
    report = tool.compare(*pair)
    assert report["demo"]["candidate"]["changed"] == ["public-1"]
    assert report["changes"]["demo_non_latency"]


@pytest.mark.parametrize("raw", ['{"x":{"y":1,"y":2}}', '{"x":NaN}', '{"x":1e500}', "[]", ""])
def test_invalid_report_leaks_nothing(tool, pair, raw, capsys):
    base, trial, info = pair
    (trial / "dev_r3.json").write_text(raw.replace("x", "sensitive-string"))
    commit, tree = info.split()
    assert (
        tool.main([str(base), str(trial), "--expected-commit", commit, "--expected-tree", tree])
        == 2
    )
    out = capsys.readouterr().out
    assert "sensitive-string" not in out and str(trial) not in out
    assert not json.loads(out)["g2_authorized"]


def test_wrong_tree_rejected(tool, pair):
    (pair[1] / "id").write_text(tool.FROZEN)
    with pytest.raises(ValueError):
        tool.compare(*pair)


@pytest.mark.parametrize("shared", [None, "demo/experiment.json", "codex_a.json"])
def test_reports_must_be_collected_separately(tool, pair, shared):
    old, new, identity = pair
    if shared:
        (new / shared).unlink()
        (new / shared).hardlink_to(old / shared)
    else:
        new, identity = old, tool.FROZEN
    with pytest.raises(ValueError):
        tool.compare(old, new, identity)
