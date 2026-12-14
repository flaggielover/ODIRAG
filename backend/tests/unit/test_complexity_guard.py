"""CX-0: the complexity ratchet over backend/app, and its counting rules."""

from __future__ import annotations

import ast
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="module")
def guard() -> ModuleType:
    path = REPO / "scripts/dev/complexity_guard.py"
    spec = importlib.util.spec_from_file_location("complexity_guard", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_no_function_in_backend_app_got_more_complex(guard: ModuleType) -> None:
    outcome = guard.check(guard.measure(), guard.load_baseline())
    assert outcome["violations"] == [], (
        "Cyclomatic complexity grew. Simplify the function, or raise its entry in "
        "backend/complexity_baseline.json as a reviewed change and say why in the PR: "
        + "; ".join(outcome["violations"])
    )


def test_baseline_has_no_stale_entries(guard: ModuleType) -> None:
    """A removed or renamed function must leave the baseline (``update`` drops it)."""

    assert guard.check(guard.measure(), guard.load_baseline())["stale"] == []


def test_baseline_only_lists_functions_above_the_limit(guard: ModuleType) -> None:
    data = json.loads(guard.BASELINE.read_text(encoding="utf-8"))
    assert data["limit"] == guard.LIMIT == 15
    assert all(value > guard.LIMIT for value in data["functions"].values())


def _cc(guard: ModuleType, source: str) -> int:
    (function,) = [n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef)]
    return int(guard.complexity(function))


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("def f():\n    return 1\n", 1),
        ("def f(a):\n    if a:\n        return 1\n    elif a > 1:\n        return 2\n", 3),
        ("def f(a):\n    for x in a:\n        pass\n    else:\n        pass\n", 3),
        ("def f(a):\n    while a:\n        pass\n", 2),
        ("def f(a, b, c):\n    return a and b or c\n", 3),
        ("def f(a):\n    return [x for x in a if x if x > 1]\n", 4),
        ("def f(a):\n    return 1 if a else 2\n", 2),
        (
            "def f():\n    try:\n        pass\n    except A:\n        pass\n"
            "    except B:\n        pass\n    else:\n        pass\n    finally:\n        pass\n",
            4,
        ),
        ("def f(a):\n    assert a\n", 2),
        ("def f(a):\n    with a:\n        pass\n", 1),
        ("def f(a):\n    return sorted(a, key=lambda x: x or 0)\n", 2),
        ("def f(a):\n    def g():\n        if a:\n            pass\n    return g\n", 1),
        (
            "def f(a):\n    match a:\n        case 1:\n            pass\n"
            "        case 2:\n            pass\n        case _:\n            pass\n",
            3,
        ),
    ],
)
def test_counting_rules_follow_radon(guard: ModuleType, source: str, expected: int) -> None:
    assert _cc(guard, source) == expected


def test_known_values_at_the_baseline(guard: ModuleType) -> None:
    """Spot values measured with radon 6.0.1 on master 8e633ae."""

    measured = guard.measure()
    extract = "backend/app/policy_intelligence/extraction.py::PolicyFactExtractor.extract"
    assert measured[extract] == 123
    assert measured["backend/app/evaluation/metrics.py::evaluate_samples"] == 62


def test_check_classifies_violations_improvements_and_stale(guard: ModuleType) -> None:
    baseline = {"a::f": 20, "a::gone": 30, "a::g": 18}
    measured = {"a::f": 21, "a::g": 17, "a::new": 16, "a::small": 15}
    outcome = guard.check(measured, baseline)
    assert outcome == {
        "violations": ["a::f: 21 > 20 (baseline)", "a::new: 16 > 15 (limit)"],
        "improved": ["a::g: 18 -> 17"],
        "stale": ["a::gone"],
    }
