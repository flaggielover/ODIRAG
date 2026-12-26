"""Audit the frozen WP-0 evidence. Success means faithful reporting, not approval."""

import json
import runpy
from copy import deepcopy
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
BASE = runpy.run_path(str(ROOT / "scripts/dev/isolated_baseline.py"))
RESULTS = ROOT / "docs/v2/results"
HISTORIC = json.loads((RESULTS / "wp0_manifest.json").read_text())
ARCHIVE = json.loads((RESULTS / "wp0_rebuild_d96a403.json").read_text())


def _audit_experiment(experiment, configuration):
    config = yaml.safe_load(configuration["experiment"])
    assert experiment["config"] == config
    assert config["regression_tolerance"] == 0.0
    a, b = (experiment[key]["metrics"] for key in ("baseline", "candidate"))
    checks = experiment["comparisons"]
    assert len(checks) == len(a) == len(b) == 15
    assert {c["name"] for c in checks} == a.keys() == b.keys()
    for check in checks:
        key = check["name"]
        assert (check["baseline"], check["candidate"]) == (a[key], b[key])
        assert check["delta"] == b[key] - a[key]
        worse = b[key] > a[key] if key in config["lower_is_better"] else b[key] < a[key]
        assert check["regression"] is worse
    assert experiment["has_regression"] is any(c["regression"] for c in checks)


def _audit_pair(pair):
    manifest = pair["manifest"]
    runs = [pair["run-1"], pair["run-2"]]
    for key in (
        "revision",
        "configuration",
        "config_hash",
        "source_hash",
        "corpus_generation",
        "result_hash",
    ):
        assert manifest[key] == HISTORIC[key]
    assert BASE["compare"](runs) == manifest["result_hash"]
    assert len(manifest["latency_ms"]) == len(manifest["regression_flags"]) == 2
    for i, run in enumerate(runs):
        suites = list(run["fixed"].values())
        assert len(suites) == 6 and sum(s["cases"] for s in suites) == 396
        assert all(s["passed"] == s["cases"] for s in suites)
        exp = run["experiment"]
        _audit_experiment(exp, manifest["configuration"])
        assert manifest["regression_flags"][i] is exp["has_regression"]
        assert manifest["latency_ms"][i] == {
            name: [exp[name]["metrics"][metric] for metric in BASE["LATENCY"]]
            for name in ("baseline", "candidate")
        }


def test_four_isolated_runs_report_the_observed_regression():
    for pair in ARCHIVE.values():
        _audit_pair(pair)
    original, replay = (ARCHIVE[k]["manifest"] for k in ("new-run", "replay"))
    BASE["verify"](replay, original)
    assert (
        original["image"]
        == "sha256:ffb7f0d605dbb81ebd1fb33fe79602b8b9f3772323ddb2526b52e901534b8da5"
    )
    assert (
        original["runner_sha256"]
        == "eb88e324f7acf62f28293dddfa3dafa3d9fa1f56dacb9cc70f914f9f605b56eb"
    )
    assert original["regression_flags"] == [False, True]
    assert replay["regression_flags"] == [False, False]


@pytest.mark.parametrize(
    "tamper", ["flag", "latency", "comparison", "config", "missing", "fixed", "cases"]
)
def test_reject_altered_record(tamper):
    pair = deepcopy(ARCHIVE["new-run"])
    exp = pair["run-2"]["experiment"]
    if tamper == "flag":
        pair["manifest"]["regression_flags"][1] = exp["has_regression"] = False
    elif tamper == "latency":
        exp["candidate"]["metrics"]["p50_latency_ms"] = 1
    elif tamper == "comparison":
        next(c for c in exp["comparisons"] if c["regression"])["regression"] = False
    elif tamper == "config":
        exp["config"]["regression_tolerance"] = 1.0
    elif tamper == "missing":
        exp["comparisons"].pop()
    elif tamper == "fixed":
        next(iter(pair["run-2"]["fixed"].values()))["cases"] += 1
    else:
        exp["candidate"]["cases"].clear()
    with pytest.raises((AssertionError, ValueError)):
        _audit_pair(pair)
