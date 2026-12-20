"""CX-0: the complexity ratchet over backend/app, and its counting rules."""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[3]
SAMPLE = REPO / "backend/tests/fixtures/complexity_sample"
GUARD = REPO / "scripts/dev/complexity_guard.py"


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


def test_check_classifies_violations_improvements_and_stale(guard: ModuleType) -> None:
    baseline = {"a::f": 20, "a::gone": 30, "a::g": 18}
    measured = {"a::f": 21, "a::g": 17, "a::new": 16, "a::small": 15}
    outcome = guard.check(measured, baseline)
    assert outcome == {
        "violations": ["a::f: 21 > 20 (baseline)", "a::new: 16 > 15 (limit)"],
        "improved": ["a::g: 18 -> 17"],
        "stale": ["a::gone"],
    }


# --- frozen sources: counting does not depend on live code ----------------------------------

# Measured with radon 6.0.1 when the fixture was written; ``outer.inner`` is a nested
# function, which radon folds into its parent's listing and this tool records separately.
SAMPLE_VALUES = {
    "sample.py::straight": 1,
    "sample.py::classify": 13,
    "sample.py::wide": 17,
    "sample.py::outer": 4,
    "sample.py::outer.inner": 2,
    "sample.py::Holder.method": 3,
    "sample.py::Holder.fetch": 3,
    "sample.py::_agen": 2,
    "sample.py::redefined": 1,
    "sample.py::redefined'": 2,
}

# (guard, radon 6.0.1): radon does not count a boolean inside ``assert``, ignores
# ``except*`` (and its ``else``) and drops a guarded wildcard case. Each is a real
# branch, so the guard keeps counting it and is never below radon. None of these
# constructs occurs in backend/app, which is why the two agree there.
EDGE_VALUES = {
    "edge_cases.py::assert_bool": (3, 2),
    "edge_cases.py::except_star": (2, 1),
    "edge_cases.py::except_star_else": (4, 1),
    "edge_cases.py::guarded_wildcard": (2, 1),
    "edge_cases.py::guarded_wildcard_after_case": (3, 2),
}


FROZEN_DIGESTS = {"edge_cases.py": "9a4c0e8a773e54e9", "sample.py": "1e85237dc2d634a8"}


def test_frozen_sample_values(guard: ModuleType) -> None:
    measured = guard.measure(SAMPLE, SAMPLE)
    sample = {key: value for key, value in measured.items() if key.startswith("sample.py")}
    assert sample == SAMPLE_VALUES


def test_known_deviations_from_radon_are_pinned(guard: ModuleType) -> None:
    measured = guard.measure(SAMPLE, SAMPLE)
    edges = {key: value for key, value in measured.items() if key.startswith("edge_cases.py")}
    assert edges == {key: pair[0] for key, pair in EDGE_VALUES.items()}
    assert all(ours > radon for ours, radon in EDGE_VALUES.values())


def test_the_frozen_sample_is_unchanged() -> None:
    """The pinned values only mean something while the sources stay as written."""

    digests = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()[:16]
        for path in sorted(SAMPLE.glob("*.py"))
    }
    assert digests == FROZEN_DIGESTS


# --- update never raises, and keeps the baseline above the limit ---------------------------


def _run_update(
    guard: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    baseline: dict[str, int],
    measured: dict[str, int],
) -> tuple[int, dict[str, int]]:
    path = tmp_path / "baseline.json"
    path.write_text(guard.baseline_document(baseline), encoding="utf-8")
    monkeypatch.setattr(guard, "BASELINE", path)
    monkeypatch.setattr(guard, "measure", lambda: dict(measured))
    code = guard.main(["update"])
    return code, json.loads(path.read_text(encoding="utf-8"))["functions"]


A = "backend/app/a.py::"


def test_update_drops_entries_that_fall_to_the_limit(
    guard: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Codex's reproduction: 16 -> 15 used to be written back as 15."""

    baseline = {A + "f": 16, A + "g": 16, A + "h": 30, A + "gone": 20, A + "same": 18}
    measured = {A + "f": 15, A + "g": 14, A + "h": 22, A + "same": 18, A + "small": 3}
    code, functions = _run_update(guard, tmp_path, monkeypatch, baseline, measured)
    assert code == 0
    assert functions == {A + "h": 22, A + "same": 18}
    assert all(value > guard.LIMIT for value in functions.values())
    guard.parse_baseline(guard.baseline_document(functions), "updated")  # still well formed


def test_update_never_raises_or_adds(
    guard: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    baseline = {A + "f": 20}
    code, functions = _run_update(
        guard, tmp_path, monkeypatch, baseline, {A + "f": 21, A + "new": 40}
    )
    assert code == 1 and functions == baseline


# --- the baseline file itself ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("functions", "fragment"),
    [
        ({A + "f": 15}, "integer above 15"),
        ({A + "f": "90"}, "integer above 15"),
        ({A + "f": 20.0}, "integer above 15"),
        ({"other/x.py::f": 20}, "backend/app/"),
    ],
)
def test_malformed_baselines_are_refused(
    guard: ModuleType, functions: dict[str, object], fragment: str
) -> None:
    text = json.dumps({"limit": 15, "functions": functions})
    with pytest.raises(SystemExit, match=fragment):
        guard.parse_baseline(text, "b")
    with pytest.raises(SystemExit, match="limit 25"):
        guard.parse_baseline(json.dumps({"limit": 25, "functions": {}}), "b")


# --- review against a trusted baseline ------------------------------------------------------


def test_review_lists_raised_added_and_hidden_growth(guard: ModuleType) -> None:
    trusted = {A + "f": 20, A + "g": 30, A + "moved": 17}
    current = {A + "f": 90, A + "g": 25, A + "new": 18, A + "renamed": 17}
    measured = {A + "f": 90, A + "g": 25, A + "new": 18, A + "renamed": 17}
    outcome = guard.review(trusted, current, measured)
    assert outcome["raised"] == [A + "f: 20 -> 90"]
    assert outcome["added"] == [A + "new: 18", A + "renamed: 17"]
    assert outcome["removed"] == [A + "moved"]
    assert outcome["lowered"] == [A + "g: 30 -> 25"]
    assert outcome["over_trusted"] == [
        A + "f: 90 > 20 (baseline)",
        A + "new: 18 > 15 (limit)",
        A + "renamed: 17 > 15 (limit)",
    ]
    assert guard.needs_approval(outcome)


def test_review_passes_a_baseline_that_only_shrank(guard: ModuleType) -> None:
    trusted = {A + "f": 20, A + "g": 30}
    outcome = guard.review(trusted, {A + "g": 25}, {A + "f": 10, A + "g": 25})
    assert not guard.needs_approval(outcome)
    assert outcome["removed"] == [A + "f"] and outcome["lowered"] == [A + "g: 30 -> 25"]


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


def test_review_cli_against_a_git_ref(
    guard: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A hand-raised entry (Codex: 20 -> 90 with the code at 90) fails; nothing approves it."""

    repo = tmp_path / "repo"
    (repo / "backend").mkdir(parents=True)
    _git(repo, "init", "-q")
    baseline = repo / "backend/complexity_baseline.json"
    baseline.write_text(guard.baseline_document({A + "f": 20}), encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "trusted")
    baseline.write_text(guard.baseline_document({A + "f": 90}), encoding="utf-8")
    monkeypatch.setattr(guard, "REPO", repo)
    monkeypatch.setattr(guard, "BASELINE", baseline)
    monkeypatch.setattr(guard, "measure", lambda: {A + "f": 90})

    assert guard.main(["review", "--base", "HEAD"]) == 1
    report = capsys.readouterr().out
    assert A + "f: 20 -> 90" in report
    with pytest.raises(SystemExit) as refused:  # the approval switch no longer exists
        guard.main(["review", "--base", "HEAD", "--approved"])
    assert refused.value.code == 2
    capsys.readouterr()

    baseline.write_text(guard.baseline_document({A + "f": 20}), encoding="utf-8")
    monkeypatch.setattr(guard, "measure", lambda: {A + "f": 19})
    assert guard.main(["review", "--base", "HEAD"]) == 0
    capsys.readouterr()

    with pytest.raises(SystemExit, match="unknown ref"):
        guard.main(["review", "--base", "no-such-branch"])
    empty = tmp_path / "empty"
    empty.mkdir()
    _git(empty, "init", "-q")
    _git(empty, "commit", "-q", "--allow-empty", "-m", "first")
    monkeypatch.setattr(guard, "REPO", empty)
    monkeypatch.setattr(guard, "BASELINE", empty / "backend/complexity_baseline.json")
    assert guard.trusted_baseline("HEAD", empty) is None


# --- strict default: no approval path until a trusted one exists (Codex 7697946406) --------

WORKFLOW = REPO / ".github/workflows/complexity-baseline.yml"


@pytest.fixture
def pr_repo(
    guard: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path]:
    """A target branch holding a baseline, the guard and its workflow; the working tree
    is the pull request."""

    repo = tmp_path / "pr"
    for relative in guard.PROTECTED:
        target = repo / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((REPO / relative).read_bytes())
    baseline = repo / "backend/complexity_baseline.json"
    baseline.parent.mkdir(parents=True, exist_ok=True)
    baseline.write_text(guard.baseline_document({A + "f": 20, A + "g": 30}), encoding="utf-8")
    _git(repo, "init", "-q")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "target branch")
    monkeypatch.setattr(guard, "REPO", repo)
    monkeypatch.setattr(guard, "BASELINE", baseline)
    monkeypatch.setattr(guard, "measure", lambda: {A + "f": 20, A + "g": 30, A + "h": 3})
    return repo, baseline


def _review(guard: ModuleType, capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    code = guard.main(["review", "--base", "HEAD"])
    return code, capsys.readouterr().out


def test_raising_a_baseline_entry_fails_without_any_bypass(
    guard: ModuleType,
    pr_repo: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _, baseline = pr_repo
    baseline.write_text(guard.baseline_document({A + "f": 40, A + "g": 30}), encoding="utf-8")
    monkeypatch.setattr(guard, "measure", lambda: {A + "f": 40, A + "g": 30})
    code, out = _review(guard, capsys)
    assert code == 1 and A + "f: 20 -> 40" in out and "No label, flag or variable" in out


def test_adding_an_entry_above_the_limit_fails(
    guard: ModuleType,
    pr_repo: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _, baseline = pr_repo
    functions = {A + "f": 20, A + "g": 30, A + "new": 22}
    baseline.write_text(guard.baseline_document(functions), encoding="utf-8")
    monkeypatch.setattr(guard, "measure", lambda: dict(functions))
    code, out = _review(guard, capsys)
    assert code == 1 and A + "new: 22" in out


@pytest.mark.parametrize("relative", ["scripts/dev/complexity_guard.py", "workflow"])
def test_a_change_to_the_review_logic_fails(
    guard: ModuleType,
    pr_repo: tuple[Path, Path],
    capsys: pytest.CaptureFixture[str],
    relative: str,
) -> None:
    repo, _ = pr_repo
    path = repo / (
        ".github/workflows/complexity-baseline.yml" if relative == "workflow" else relative
    )
    path.write_text(path.read_text(encoding="utf-8") + "\n# weakened\n", encoding="utf-8")
    code, out = _review(guard, capsys)
    assert code == 1
    assert json.loads(out[: out.rindex("}") + 1])["protected"] == [
        path.relative_to(repo).as_posix()
    ]


@pytest.mark.parametrize(
    "attempt",
    [
        ["--approved"],
        ["--approve"],
        ["--exception", "owner"],
    ],
)
def test_an_unauthenticated_exception_request_is_refused(
    guard: ModuleType,
    pr_repo: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    attempt: list[str],
) -> None:
    _, baseline = pr_repo
    baseline.write_text(guard.baseline_document({A + "f": 90, A + "g": 30}), encoding="utf-8")
    monkeypatch.setattr(guard, "measure", lambda: {A + "f": 90, A + "g": 30})
    for variable in ("APPROVED", "COMPLEXITY_BASELINE_APPROVED"):
        monkeypatch.setenv(variable, "true")
    assert _review(guard, capsys)[0] == 1
    with pytest.raises(SystemExit) as refused:
        guard.main(["review", "--base", "HEAD", *attempt])
    assert refused.value.code == 2


def test_the_workflow_never_reads_labels_or_runs_privileged() -> None:
    """A label is not an approval: anyone with triage access can add it, it names no commit
    and it survives new pushes. The workflow must not read it, must not re-run on label
    events and must not use pull_request_target or write permissions."""

    text = WORKFLOW.read_text(encoding="utf-8")
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    for forbidden in (
        "labels",
        "labeled",
        "--approved",
        "APPROVED",
        "pull_request_target",
        "write",
        "secrets.",
    ):
        assert forbidden not in code, forbidden
    assert "types: [opened, synchronize, reopened]" in code
    assert "permissions:\n  contents: read" in code
    assert 'review --base "origin/${BASE_REF}"' in code


def test_lowering_and_dropping_entries_pass(
    guard: ModuleType,
    pr_repo: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _, baseline = pr_repo
    baseline.write_text(guard.baseline_document({A + "g": 24}), encoding="utf-8")
    monkeypatch.setattr(guard, "measure", lambda: {A + "f": 12, A + "g": 24, A + "h": 3})
    code, out = _review(guard, capsys)
    outcome = json.loads(out)
    assert code == 0
    assert outcome["removed"] == [A + "f"] and outcome["lowered"] == [A + "g: 30 -> 24"]
    assert outcome["protected"] == []


def test_an_ordinary_code_change_passes(
    guard: ModuleType,
    pr_repo: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo, _ = pr_repo
    (repo / "backend/app").mkdir(parents=True)
    (repo / "backend/app/new_module.py").write_text("def small():\n    return 1\n", "utf-8")
    monkeypatch.setattr(guard, "measure", lambda: {A + "f": 20, A + "g": 29, A + "small": 1})
    code, out = _review(guard, capsys)
    assert code == 0 and not guard.needs_approval(json.loads(out))


def test_the_workflow_runs_the_guard_isolated_from_the_checkout() -> None:
    """Every file of the checkout belongs to the pull request. The guard must run with
    ``python3 -I`` (its directory off ``sys.path``) and refuse symlinked directories."""

    text = WORKFLOW.read_text(encoding="utf-8")
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    assert 'python3 -I -B "${guard}" review' in code
    assert 'rm -f "${trusted}"' in code
    assert 'if [ -L "${dir}" ]' in code
    assert 'python3 "${guard}"' not in code


@pytest.mark.parametrize("planted", ["json", "ast", "re", "argparse"])
def test_a_planted_standard_module_cannot_replace_the_guards_imports(
    tmp_path: Path, planted: str
) -> None:
    """A pull request adding scripts/dev/<module>.py next to the trusted copy took over
    the check when the copy ran as ``python3 script``; under ``-I`` it is never loaded."""

    dev = tmp_path / "scripts/dev"
    dev.mkdir(parents=True)
    trusted = dev / ".complexity_guard_trusted.py"
    trusted.write_text(GUARD.read_text(encoding="utf-8"), encoding="utf-8")
    (dev / f"{planted}.py").write_text(
        "import sys\nprint('PLANTED')\nsys.exit(0)\n", encoding="utf-8"
    )
    # A clean environment, as on the runner: pytest-cov's subprocess hook would
    # otherwise start coverage in the child, and it imports json too.
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("COV_CORE", "COVERAGE", "PYTHON"))
    }
    plain = subprocess.run(
        [sys.executable, str(trusted), "check"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        env=env,
    )
    isolated = subprocess.run(
        [sys.executable, "-I", "-B", str(trusted), "check"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        env=env,
    )
    assert "PLANTED" in plain.stdout and plain.returncode == 0  # the hole being closed
    assert "PLANTED" not in isolated.stdout and isolated.returncode != 0


# --- the audited source tree is complete (Codex 7869015793) --------------------------------

CC16 = "def busy(x):\n" + "".join(f"    if x == {n}:\n        return {n}\n" for n in range(15))


def test_cc16_fixture_has_complexity_16(guard: ModuleType, tmp_path: Path) -> None:
    (tmp_path / "app").mkdir()
    (tmp_path / "app/m.py").write_text(CC16, "utf-8")
    assert guard.measure(tmp_path / "app", tmp_path) == {"app/m.py::busy": 16}


@pytest.mark.parametrize("kind", ["directory", "file", "nested_directory"])
def test_a_symbolic_link_in_the_source_tree_fails(
    guard: ModuleType, tmp_path: Path, kind: str
) -> None:
    app, hidden = tmp_path / "app", tmp_path / "hidden"
    (app / "pkg").mkdir(parents=True)
    hidden.mkdir()
    (hidden / "m.py").write_text(CC16, "utf-8")
    if kind == "directory":
        (app / "link").symlink_to(hidden, target_is_directory=True)
    elif kind == "file":
        (app / "m.py").symlink_to(hidden / "m.py")
    else:
        (app / "pkg/link").symlink_to(hidden, target_is_directory=True)
    with pytest.raises(SystemExit) as refused:
        guard.measure(app, tmp_path)
    assert "symbolic link" in str(refused.value.code)


def test_a_missing_or_linked_source_root_fails(guard: ModuleType, tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        guard.measure(tmp_path / "absent", tmp_path)
    (tmp_path / "real").mkdir()
    (tmp_path / "app").symlink_to(tmp_path / "real", target_is_directory=True)
    with pytest.raises(SystemExit):
        guard.measure(tmp_path / "app", tmp_path)


def _target_repo(tmp_path: Path) -> Path:
    """A target branch with the guard and an empty trusted baseline, as the workflow sees it."""

    repo = tmp_path / "repo"
    (repo / "scripts/dev").mkdir(parents=True)
    (repo / "backend/app").mkdir(parents=True)
    (repo / "scripts/dev/complexity_guard.py").write_bytes(GUARD.read_bytes())
    (repo / "backend/app/__init__.py").write_text("", "utf-8")
    document = json.loads((REPO / "backend/complexity_baseline.json").read_text("utf-8"))
    document["functions"] = {}
    (repo / "backend/complexity_baseline.json").write_text(json.dumps(document), "utf-8")
    _git(repo, "init", "-q")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "target branch")
    return repo


def _workflow_review(repo: Path) -> subprocess.CompletedProcess[str]:
    trusted = repo / "scripts/dev/.complexity_guard_trusted.py"
    trusted.write_bytes(GUARD.read_bytes())
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("COV_CORE", "COVERAGE", "PYTHON"))
    }
    return subprocess.run(
        [sys.executable, "-I", "-B", str(trusted), "review", "--base", "HEAD"],
        cwd=repo,
        capture_output=True,
        text=True,
        env=env,
    )


@pytest.mark.parametrize(
    ("layout", "code"),
    [("plain_small", 0), ("plain_cc16", 1), ("linked_cc16", 1), ("linked_small", 1)],
)
def test_code_behind_a_symlinked_directory_cannot_pass_the_review(
    tmp_path: Path, layout: str, code: int
) -> None:
    repo = _target_repo(tmp_path)
    source = CC16 if layout.endswith("cc16") else "def small():\n    return 1\n"
    if layout.startswith("plain"):
        (repo / "backend/app/real").mkdir()
        (repo / "backend/app/real/m.py").write_text(source, "utf-8")
    else:
        (repo / "backend/hidden").mkdir()
        (repo / "backend/hidden/m.py").write_text(source, "utf-8")
        (repo / "backend/app/link").symlink_to("../hidden", target_is_directory=True)
    result = _workflow_review(repo)
    assert result.returncode == code, result.stdout + result.stderr
    if layout.startswith("linked"):
        assert "symbolic link" in result.stderr
