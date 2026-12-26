"""Audit two local reports for the frozen WP-0 public fixtures. Never sign a gate."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any

SUITES = ("codex_a", "codex_b", "dev_r2", "dev_r3", "dev_r4", "dev_v1")
VARIANTS = ("baseline", "candidate")
TIMES = ("p50_latency_ms", "p95_latency_ms")
FROZEN = (
    "fab6325940570ae47ec3043e5a374ef3f6147010 0cea62504d46299c0c98a4e8303ac0bca7d9f294"
)
POLICY = "d8753308ed0bd300ef7c635522a5b65a68e94b053f4db2c945ad9cb19f175076"
DEMO = "655bd4377d3df97f7741cb104ae56047da2b25d18b0b61654fcbfe0e31700c16"
CONFIG = "d52376959ea74a77264d18eb2e6825c87c86b8124395dd06e9ff23305d50d039"
Row = dict[str, Any]


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def _unique(items: list[tuple[str, Any]]) -> Row:
    if len(dict(items)) != len(items):
        raise ValueError("duplicate key")
    return dict(items)


def _read(path: Path) -> Row:
    value = json.loads(path.read_bytes(), object_pairs_hook=_unique)
    if not isinstance(value, dict):
        raise ValueError("not a report")
    _digest(
        value
    )  # Reject nonfinite numbers, including overflow inside a nested field.
    return value


def _items(rows: Any) -> dict[str, Row]:
    if not isinstance(rows, list) or not rows:
        raise ValueError("missing rows")
    result = {}
    for row in rows:
        key = row["case_id"]
        if not isinstance(key, str) or not key or key in result:
            raise ValueError("invalid or repeated case")
        result[key] = row
    return result


def _pair(left: list[Row], right: list[Row], field: str) -> Row:
    old, new = _items(left), _items(right)
    if new.keys() != old.keys():
        raise ValueError("case set changed")
    changed, failures, abstentions = [], [], []
    for key, previous in old.items():
        row = new[key]
        if previous[field] is not True or type(row[field]) is not bool:
            raise ValueError("invalid pass flag")
        if not row[field]:
            failures.append(key)
        if _digest(row) != _digest(previous):
            changed.append(key)
        if "correct_decision" in previous.get(
            "outcomes", []
        ) and "safe_abstention" in row.get("outcomes", []):
            abstentions.append(key)
    return dict(
        cases=len(old), failures=failures, changed=changed, newly_abstained=abstentions
    )


def _demo(demo: Row) -> Row:
    if (
        _digest(
            [
                demo["config"],
                *[demo[k]["metadata"]["applied_parameters"] for k in VARIANTS],
            ]
        )
        != CONFIG
    ):
        raise ValueError("demo configuration drift")
    return {
        name: {
            "cases": demo[name]["cases"],
            "metrics": {
                k: v for k, v in demo[name]["metrics"].items() if k not in TIMES
            },
        }
        for name in VARIANTS
    }


def _latency(demo: Row) -> Row:
    times = {}
    for label in VARIANTS:
        values = [demo[label]["metrics"][k] for k in TIMES]
        if any(type(v) not in (int, float) or not math.isfinite(v) for v in values):
            raise ValueError("invalid timing")
        if not 0 <= values[0] <= values[1]:
            raise ValueError("inverted timing")
        times[label] = dict(zip(TIMES, values, strict=True))
    return times


def _metric_change(pair: Row, a: float, b: float, lower: bool) -> bool:
    if any(
        type(v) not in (int, float)
        for v in (a, b, pair["baseline"], pair["candidate"], pair["delta"])
    ):
        raise ValueError("invalid metric")
    worse = b > a if lower else b < a
    if (pair["baseline"], pair["candidate"], pair["delta"]) != (a, b, b - a):
        raise ValueError("inconsistent metric values")
    if pair["regression"] is not worse:
        raise ValueError("inconsistent comparison")
    return bool(worse)


def _clock_check(demo: Row) -> Row:
    times = _latency(demo)
    comparisons = _items(
        [{**row, "case_id": row["name"]} for row in demo["comparisons"]]
    )
    before, after = (demo[k]["metrics"] for k in VARIANTS)
    if not comparisons.keys() == before.keys() == after.keys():
        raise ValueError("comparison coverage changed")
    regressions = []
    for key, pair in comparisons.items():
        lower = key in demo["config"]["lower_is_better"]
        if _metric_change(pair, before[key], after[key], lower):
            regressions.append(key)
    if not isinstance(demo["candidate_failures"], list):
        raise ValueError("missing failure list")
    flag = demo["has_regression"]
    if type(flag) is not bool or (regressions and not flag):
        raise ValueError("invalid regression flag")
    return dict(latency_ms=times, regression_metrics=regressions, has_regression=flag)


def _load(root: Path, identity: str) -> tuple[list[Row], Row]:
    if not re.fullmatch("[0-9a-f]{40} [0-9a-f]{40}", identity):
        raise ValueError("invalid identity")
    if (root / "id").read_text().strip() != identity:
        raise ValueError("unexpected identity")
    return [_read(root / f"{suite}.json") for suite in SUITES], _read(
        root / "demo" / "experiment.json"
    )


def compare(reference: Path, candidate: Path, identity: str) -> Row:
    paths = ["id", "demo/experiment.json", *(f"{suite}.json" for suite in SUITES)]
    if any((reference / p).samefile(candidate / p) for p in paths):
        raise ValueError("shared replay artifact")
    old, base = _load(reference, FROZEN)
    new, trial = _load(candidate, identity)
    if _digest(old) != POLICY or _digest(_demo(base)) != DEMO:
        raise ValueError("reference changed")
    policy = {
        key: _pair(a["results"], b["results"], "pass")
        for key, a, b in zip(SUITES, old, new, strict=True)
    }
    demo = {k: _pair(base[k]["cases"], trial[k]["cases"], "passed") for k in VARIANTS}
    if base["baseline"]["metrics"].keys() != trial["baseline"]["metrics"].keys():
        raise ValueError("unexpected metric set")
    clocks = {"reference": _clock_check(base), "trial": _clock_check(trial)}
    changes = {
        "policy_report": _digest(new) != POLICY,
        "demo_non_latency": _digest(_demo(trial)) != DEMO,
        "demo_failures": bool(
            base["candidate_failures"] or trial["candidate_failures"]
        ),
        "within_run_regression": any(row["has_regression"] for row in clocks.values()),
    }
    return dict(
        scope="wp0_public_only",
        reference=FROZEN,
        candidate=identity,
        reference_digest=_digest([old, base]),
        candidate_digest=_digest([new, trial]),
        policy=policy,
        demo=demo,
        clocks=clocks,
        changes=changes,
        review_required=any(changes.values()),
        g2_authorized=False,
        release_authorized=False,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--expected-commit", required=True)
    parser.add_argument("--expected-tree", required=True)
    args = parser.parse_args(argv)
    try:
        report = compare(
            args.reference,
            args.candidate,
            f"{args.expected_commit} {args.expected_tree}",
        )
    except (
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        OverflowError,
        OSError,
        RecursionError,
    ):
        print(
            json.dumps(
                dict(
                    error="invalid_public_replay",
                    g2_authorized=False,
                    release_authorized=False,
                )
            )
        )
        return 2
    print(json.dumps(report, sort_keys=True, allow_nan=False))
    return int(report["review_required"])


if __name__ == "__main__":
    raise SystemExit(main())
