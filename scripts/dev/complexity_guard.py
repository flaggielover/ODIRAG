#!/usr/bin/env python3
"""Cyclomatic-complexity ratchet for ``backend/app`` (CX-0).

Measures McCabe complexity with the standard library only, following radon's
counting rules (radon 6.0.1 agrees on every function of ``backend/app`` at the
baseline commit; see docs/v2/CX0_COMPLEXITY_BASELINE.md). Two rules:

* a function listed in the baseline may not become more complex than recorded;
* any other function (new, or below the limit so far) may not exceed ``LIMIT``.

A function that became simpler may be ratcheted down with ``update``; the
baseline never grows by itself: raising an entry is a reviewed edit.

    python scripts/dev/complexity_guard.py check
    python scripts/dev/complexity_guard.py report --top 20
    python scripts/dev/complexity_guard.py update      # only lowers entries / drops removed ones
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ROOT = REPO / "backend" / "app"
BASELINE = REPO / "backend" / "complexity_baseline.json"
LIMIT = 15

_Function = ast.FunctionDef | ast.AsyncFunctionDef


def _branches(node: ast.AST) -> int:
    """Decision points in ``node`` itself (radon's rules), not in its children."""

    if isinstance(node, (ast.If, ast.IfExp)):
        return 1
    if isinstance(node, (ast.For, ast.AsyncFor, ast.While)):
        return 1 + bool(node.orelse)
    if isinstance(node, (ast.Try, ast.TryStar)):
        return len(node.handlers) + bool(node.orelse)
    if isinstance(node, ast.BoolOp):
        return len(node.values) - 1
    if isinstance(node, ast.comprehension):
        return 1 + len(node.ifs)
    if isinstance(node, ast.Assert):
        return 1
    if isinstance(node, ast.Match):
        return len(node.cases) - bool(
            node.cases
            and isinstance(node.cases[-1].pattern, ast.MatchAs)
            and node.cases[-1].pattern.pattern is None
            and node.cases[-1].guard is None
        )
    return 0


def complexity(function: _Function) -> int:
    """1 + decision points in the body (lambdas included); nested defs count separately."""

    total = 1
    stack: list[ast.AST] = [*function.body]
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        total += _branches(node)
        stack.extend(ast.iter_child_nodes(node))
    return total


def _walk(node: ast.AST, prefix: str, relative: str, result: dict[str, int]) -> None:
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            name = f"{prefix}{child.name}"
            key = f"{relative}::{name}"
            while key in result:  # redefinition (e.g. under a condition)
                key += "'"
            result[key] = complexity(child)
            _walk(child, f"{name}.", relative, result)
        elif isinstance(child, ast.ClassDef):
            _walk(child, f"{prefix}{child.name}.", relative, result)
        else:
            _walk(child, prefix, relative, result)


def measure(root: Path = ROOT) -> dict[str, int]:
    """``path::Qualified.name`` -> complexity, for every function and method under ``root``."""

    result: dict[str, int] = {}
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        _walk(tree, "", path.relative_to(REPO).as_posix(), result)
    return result


def load_baseline(path: Path = BASELINE) -> dict[str, int]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("limit") != LIMIT:
        raise SystemExit(f"{path}: limit {data.get('limit')} != tool LIMIT {LIMIT}")
    return {key: int(value) for key, value in data["functions"].items()}


def check(measured: dict[str, int], baseline: dict[str, int]) -> dict[str, list[str]]:
    violations, improved, stale = [], [], []
    for key, value in sorted(measured.items()):
        ceiling = baseline.get(key, LIMIT)
        if value > ceiling:
            origin = "baseline" if key in baseline else "limit"
            violations.append(f"{key}: {value} > {ceiling} ({origin})")
        elif key in baseline and value < baseline[key]:
            improved.append(f"{key}: {baseline[key]} -> {value}")
    for key in sorted(set(baseline) - set(measured)):
        stale.append(key)
    return {"violations": violations, "improved": improved, "stale": stale}


def baseline_document(functions: dict[str, int]) -> str:
    data = {
        "tool": "scripts/dev/complexity_guard.py",
        "metric": "McCabe cyclomatic complexity, radon 6.0.1 counting rules",
        "limit": LIMIT,
        "rule": "listed functions may not exceed their value; others may not exceed limit",
        "functions": dict(sorted(functions.items())),
    }
    return json.dumps(data, ensure_ascii=False, indent=1) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check")
    report = sub.add_parser("report")
    report.add_argument("--top", type=int, default=20)
    sub.add_parser("update", help="lower improved entries and drop removed ones")
    init = sub.add_parser("init", help="write a baseline of every function above the limit")
    init.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)

    measured = measure()
    if args.command == "init":
        if BASELINE.exists() and not args.force:
            print(f"{BASELINE} exists; use update, or init --force for a reviewed reset")
            return 1
        above = {key: value for key, value in measured.items() if value > LIMIT}
        BASELINE.write_text(baseline_document(above), encoding="utf-8")
        print(f"{len(above)} functions above {LIMIT} recorded")
        return 0
    if args.command == "report":
        ranked = sorted(measured.items(), key=lambda item: (-item[1], item[0]))
        for key, value in ranked[: args.top]:
            print(f"{value:4d}  {key}")
        values = list(measured.values())
        print(
            f"functions={len(values)} mean={sum(values) / len(values):.2f} "
            f"above_{LIMIT}={sum(v > LIMIT for v in values)} above_25={sum(v > 25 for v in values)}"
        )
        return 0
    baseline = load_baseline()
    outcome = check(measured, baseline)
    if args.command == "update":
        if outcome["violations"]:
            print("\n".join(outcome["violations"]))
            print("refusing to update while there are violations")
            return 1
        lowered = {
            key: min(value, measured[key]) for key, value in baseline.items() if key in measured
        }
        BASELINE.write_text(baseline_document(lowered), encoding="utf-8")
        print(f"lowered {len(outcome['improved'])}, dropped {len(outcome['stale'])}")
        return 0
    print(json.dumps(outcome, ensure_ascii=False, indent=1))
    return 1 if outcome["violations"] else 0


if __name__ == "__main__":
    sys.exit(main())
