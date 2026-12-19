#!/usr/bin/env python3
"""Cyclomatic-complexity ratchet for ``backend/app`` (CX-0).

Measures McCabe complexity with the standard library only, following radon's
counting rules (radon 6.0.1 agrees on every function of ``backend/app`` at the
baseline commit; three constructs radon does not count are counted here, so
this tool is never below radon: see docs/v2/CX0_COMPLEXITY_BASELINE.md). Two rules:

* a function listed in the baseline may not become more complex than recorded;
* any other function (new, or below the limit so far) may not exceed ``LIMIT``.

The baseline only ever shrinks by itself. ``update`` lowers improved entries and
drops entries that are gone or no longer above ``LIMIT``. Raising or adding an
entry is a manual edit, and ``review`` fails on every such edit against a trusted
baseline (the target branch's file), on code above that baseline, and on a change
to this guard or its workflow. There is no approval switch: until a trusted
approval mechanism exists (docs/v2/CX0_COMPLEXITY_BASELINE.md §1.2), an exception
is a reviewed manual merge by the project owner, never a green check.

    python scripts/dev/complexity_guard.py check
    python scripts/dev/complexity_guard.py report --top 20
    python scripts/dev/complexity_guard.py update             # never raises an entry
    python scripts/dev/complexity_guard.py review --base origin/master
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ROOT = REPO / "backend" / "app"
BASELINE = REPO / "backend" / "complexity_baseline.json"
LIMIT = 15
# The review cannot be weakened by the change under review: the guard and its workflow.
PROTECTED = (
    "scripts/dev/complexity_guard.py",
    ".github/workflows/complexity-baseline.yml",
)

_Function = ast.FunctionDef | ast.AsyncFunctionDef
_KEY = re.compile(r"^backend/app/[\w/]+\.py::[\w.]+'*$")


def _branches(node: ast.AST) -> int:
    """Decision points in ``node`` itself (radon's rules), not in its children."""

    if isinstance(node, (ast.If, ast.IfExp)):
        return 1
    if isinstance(node, (ast.For, ast.AsyncFor, ast.While)):
        return 1 + bool(node.orelse)
    if isinstance(node, (ast.Try, ast.TryStar)):  # radon 6.0.1 ignores ``except*``
        return len(node.handlers) + bool(node.orelse)
    if isinstance(node, ast.BoolOp):
        return len(node.values) - 1
    if isinstance(node, ast.comprehension):
        return 1 + len(node.ifs)
    if isinstance(node, ast.Assert):  # radon 6.0.1 skips a boolean test inside assert
        return 1
    if isinstance(node, ast.Match):
        # Unlike radon 6.0.1, a guarded ``case _ if b`` still counts: it can fall through.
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


def sources(root: Path) -> list[Path]:
    """Every ``.py`` file under ``root``, or SystemExit when the tree cannot be audited.

    ``Path.rglob`` does not descend into a symlinked directory, so code reached through one
    was silently left out. Any symbolic link under the root (directory or file), a missing
    root or an unreadable directory now fails: the guard audits real files only.
    """

    if root.is_symlink() or not root.is_dir():
        raise SystemExit(f"{root}: source root is missing or a symbolic link")

    def unreadable(error: OSError) -> None:
        raise SystemExit(f"{error.filename}: cannot be read: {error.strerror}")

    found: list[Path] = []
    for directory, dirs, files in os.walk(root, onerror=unreadable, followlinks=False):
        for name in (*dirs, *files):
            path = Path(directory) / name
            if path.is_symlink():
                raise SystemExit(
                    f"{path.relative_to(root.parent).as_posix()}: symbolic link in the "
                    "audited source tree; the complexity guard audits real files only"
                )
        found += [Path(directory) / name for name in files if name.endswith(".py")]
    return sorted(found)


def measure(root: Path = ROOT, relative_to: Path = REPO) -> dict[str, int]:
    """``path::Qualified.name`` -> complexity, for every function and method under ``root``."""

    result: dict[str, int] = {}
    for path in sources(root):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        _walk(tree, "", path.relative_to(relative_to).as_posix(), result)
    return result


def parse_baseline(text: str, origin: str) -> dict[str, int]:
    """The ``functions`` of a baseline document, after checking its shape."""

    data = json.loads(text)
    if data.get("limit") != LIMIT:
        raise SystemExit(f"{origin}: limit {data.get('limit')} != tool LIMIT {LIMIT}")
    functions = data.get("functions")
    if not isinstance(functions, dict):
        raise SystemExit(f"{origin}: no functions mapping")
    problems = [
        key
        for key, value in functions.items()
        if not _KEY.match(key) or type(value) is not int or value <= LIMIT
    ]
    if problems:
        raise SystemExit(
            f"{origin}: {len(problems)} entries are not 'backend/app/...py::name' with an "
            f"integer above {LIMIT}: {', '.join(sorted(problems)[:5])}"
        )
    return dict(functions)


def load_baseline(path: Path | None = None) -> dict[str, int]:
    path = BASELINE if path is None else path
    return parse_baseline(path.read_text(encoding="utf-8"), str(path))


def trusted_baseline(ref: str, repo: Path | None = None) -> dict[str, int] | None:
    """The baseline at ``ref`` (the target branch), or None when it has none yet."""

    repo = REPO if repo is None else repo
    relative = BASELINE.relative_to(repo).as_posix()
    shown = subprocess.run(
        ["git", "show", f"{ref}:{relative}"], cwd=repo, capture_output=True, text=True
    )
    if shown.returncode != 0:
        exists = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
            cwd=repo,
            capture_output=True,
        )
        if exists.returncode != 0:
            raise SystemExit(f"unknown ref {ref!r}: fetch the target branch first")
        return None
    return parse_baseline(shown.stdout, f"{ref}:{relative}")


def review(
    trusted: dict[str, int], current: dict[str, int], measured: dict[str, int]
) -> dict[str, list[str]]:
    """Edits to the baseline that need an owner's approval, and those that do not.

    ``raised`` and ``added`` are entries of the changed baseline above the trusted
    ones; ``over_trusted`` re-checks the code against the trusted baseline, so an
    edit that hides growth cannot pass by also editing the file. A rename or a move
    shows up as one ``removed`` key and one ``added`` key: the mapping is reviewed,
    because a path and a qualified name are not a behavioural identity.
    """

    raised = [
        f"{key}: {trusted[key]} -> {value}"
        for key, value in sorted(current.items())
        if key in trusted and value > trusted[key]
    ]
    added = [f"{key}: {value}" for key, value in sorted(current.items()) if key not in trusted]
    removed = sorted(set(trusted) - set(current))
    lowered = [
        f"{key}: {trusted[key]} -> {value}"
        for key, value in sorted(current.items())
        if key in trusted and value < trusted[key]
    ]
    over_trusted = check(measured, trusted)["violations"]
    return {
        "raised": raised,
        "added": added,
        "over_trusted": over_trusted,
        "lowered": lowered,
        "removed": removed,
    }


def protected_changes(ref: str, repo: Path | None = None) -> list[str]:
    """Files of the review logic (``PROTECTED``) that differ from ``ref``."""

    repo = REPO if repo is None else repo
    changed = subprocess.run(
        ["git", "diff", "--name-only", ref, "--", *PROTECTED],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    if changed.returncode != 0:
        raise SystemExit(f"cannot compare the review logic with {ref!r}")
    return sorted(line for line in changed.stdout.splitlines() if line)


def needs_approval(outcome: dict[str, list[str]]) -> bool:
    blocking = ("raised", "added", "over_trusted", "protected")
    return any(outcome.get(name) for name in blocking)


def updated(baseline: dict[str, int], measured: dict[str, int]) -> dict[str, int]:
    """Lower improved entries; drop entries that are gone or now within the limit."""

    return {
        key: min(value, measured[key])
        for key, value in baseline.items()
        if key in measured and measured[key] > LIMIT
    }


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
    sub.add_parser("update", help="lower improved entries; drop removed and low ones")
    reviewing = sub.add_parser("review", help="list baseline edits against a trusted ref")
    reviewing.add_argument("--base", required=True, help="git ref of the target branch")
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
    if args.command == "review":
        trusted = trusted_baseline(args.base)
        if trusted is None:
            print(f"{args.base} has no baseline: this change introduces it, review it whole")
            return 0
        changes = review(trusted, baseline, measured)
        changes["protected"] = protected_changes(args.base)
        print(json.dumps(changes, ensure_ascii=False, indent=1))
        if not needs_approval(changes):
            return 0
        print(
            "the baseline was raised or extended, code exceeds the trusted baseline, or the "
            "review logic itself changed: simplify the code. No label, flag or variable "
            "approves this check; an exception is a reviewed manual merge by the project "
            "owner (docs/v2/CX0_COMPLEXITY_BASELINE.md §1.2)"
        )
        return 1
    outcome = check(measured, baseline)
    if args.command == "update":
        if outcome["violations"]:
            print("\n".join(outcome["violations"]))
            print("refusing to update while there are violations")
            return 1
        new = updated(baseline, measured)
        BASELINE.write_text(baseline_document(new), encoding="utf-8")
        low = sum(1 for key in baseline if key in measured and measured[key] <= LIMIT)
        print(
            f"lowered {len(outcome['improved']) - low}, dropped {len(outcome['stale'])} removed "
            f"and {low} now within {LIMIT}"
        )
        return 0
    print(json.dumps(outcome, ensure_ascii=False, indent=1))
    return 1 if outcome["violations"] else 0


if __name__ == "__main__":
    sys.exit(main())
