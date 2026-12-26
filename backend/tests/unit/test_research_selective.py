"""Offline statistical baseline. No private evaluation data."""

import math
from pathlib import Path

import pytest


@pytest.fixture
def risk(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "scripts/research"))
    import selective_risk

    return selective_risk


def test_correction_ties_and_coverage(risk):
    rows = [(0.9, True)] * 1000 + [(0.4, False)] * 1000
    result = risk.calibrate(rows, (0.9, 0.0, 0.8))
    assert result == risk.calibrate(rows[::-1], (0.8, 0.9, 0.0))
    assert result["threshold"] == 0.8
    assert result["grid"][1]["upper"] == pytest.approx(math.sqrt(math.log(60) / 2000))
    assert risk.evaluate(rows, 0.9)["coverage"] == 0.5
    assert risk.evaluate(rows, 0.0)["risk"] == 0.5


def test_small_sample_and_empty_acceptance_are_not_zero_risk(risk):
    rows = [(0.5, True)]
    result = risk.calibrate(rows, (0.5, 0.9))
    assert result["threshold"] is None
    assert result["grid"][1]["upper"] is None
    assert risk.evaluate(rows, None)["risk"] is None


@pytest.mark.parametrize("rows", [[], [(0.2, 1)], [(True, False)], [(math.nan, True)], [(2, True)]])
def test_invalid_observations(risk, rows):
    with pytest.raises(ValueError):
        risk.calibrate(rows)


@pytest.mark.parametrize("grid", [(), (0, 0), (math.inf,), (0.3, -0.1)])
def test_invalid_grid(risk, grid):
    with pytest.raises(ValueError):
        risk.calibrate([(0.1, True)], grid)


@pytest.mark.parametrize("delta", [0, 1, False, math.nan])
def test_invalid_delta(risk, delta):
    with pytest.raises(ValueError):
        risk.calibrate([(0.1, True)], delta=delta)


def test_drift_is_reported_without_refitting(risk):
    report = risk.simulation()
    assert report == risk.simulation()
    assert report["evaluation"]["iid"]["selected"]["risk"] < report["target"]
    assert report["evaluation"]["drift"]["selected"]["risk"] > report["target"]
