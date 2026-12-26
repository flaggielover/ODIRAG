"""R4 offline baseline. Scores rank answers, they need not be probabilities."""

from __future__ import annotations

import json
import math
import random
from collections.abc import Sequence

from app.evaluation.risk_coverage import risk_coverage

GRID = (0.0, 0.25, 0.5, 0.75, 0.9, 0.95)
TARGET = 0.10
DELTA = 0.05
Row = tuple[float, bool]  # confidence, supported


def _unit(x: float) -> bool:
    return type(x) in (int, float) and 0 <= x <= 1


def evaluate(rows: Sequence[Row], threshold: float | None) -> dict:
    if threshold is not None and not _unit(threshold):
        raise ValueError("invalid threshold")
    if not rows or any(not _unit(s) or type(y) is not bool for s, y in rows):
        raise ValueError("expected nonempty scored binary observations")
    labels = [y for s, y in rows if threshold is not None and s >= threshold]
    wrong = labels.count(False)
    return {
        "accepted": len(labels),
        "errors": wrong,
        "coverage": len(labels) / len(rows),
        "risk": wrong / len(labels) if labels else None,
    }


def calibrate(
    rows: Sequence[Row],
    grid: Sequence[float] = GRID,
    target: float = TARGET,
    delta: float = DELTA,
) -> dict:
    """One-sided Hoeffding bounds, simultaneous over a predeclared finite grid."""
    if not grid or not all(_unit(t) for t in grid) or len(set(grid)) != len(grid):
        raise ValueError("invalid grid")
    if not _unit(target) or not _unit(delta) or not 0 < delta < 1:
        raise ValueError("invalid risk or failure probability")
    points = []
    selected = None
    for t in sorted(grid):
        point = evaluate(rows, t)
        upper = None
        if n := point["accepted"]:
            penalty = math.sqrt((math.log(len(grid)) - math.log(delta)) / (2 * n))
            upper = min(1.0, point["risk"] + penalty)
            if upper <= target and selected is None:
                selected = t  # lowest qualifying threshold maximizes coverage
        points.append({"threshold": t, "upper": upper, **point})
    return {"threshold": selected, "grid": points}


def simulation(seed: int = 20261226, n: int = 5000) -> dict:
    rng = random.Random(seed)

    def sample(shift: float) -> list[Row]:
        return [
            (score, rng.random() >= (1 - score) ** 2 + shift)
            for score in (rng.random() for _ in range(n))
        ]

    fit = calibrate(sample(0))
    reports = {}
    for name, shift in (("iid", 0.0), ("drift", 0.18)):
        rows = sample(shift)
        curve = risk_coverage([s for s, _ in rows], [y for _, y in rows])
        reports[name] = {
            "selected": evaluate(rows, fit["threshold"]),
            "fixed_0.5": evaluate(rows, 0.5),
            "all": evaluate(rows, 0.0),
            "aurc": curve["aurc"],
        }
    return {
        "simulation_only": True,
        "seed": seed,
        "n_per_split": n,
        "target": TARGET,
        "delta": DELTA,
        "calibration": fit,
        "evaluation": reports,
    }


if __name__ == "__main__":
    print(json.dumps(simulation(), allow_nan=False, indent=2))
