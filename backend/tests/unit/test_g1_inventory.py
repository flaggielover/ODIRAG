"""G1 inventory integrity and real pytest subprocess outcomes."""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

TOOL = Path(__file__).parents[3] / "scripts/eval"


@pytest.fixture
def inventory(monkeypatch):
    monkeypatch.syspath_prepend(str(TOOL))
    return importlib.import_module("g1_inventory")


def _digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _row(outcome="passed", strict=True, reason="known"):
    marks = [{"strict": strict, "reason": _digest(reason.encode())}] if outcome == "xfail" else []
    return {"outcome": outcome, "marks": marks}


def _sample(**updates):
    payload = {
        "schema": "g1-inventory-v1",
        "lane": "sqlite",
        "exit": 0,
        "complete": True,
        "items": {"a" * 64: _row(), "b" * 64: _row("xfail"), "c" * 64: _row("skipped")},
    }
    payload.update(updates)
    return payload


def _check(inventory, b):
    a = json.dumps(_sample()).encode()
    return inventory.compare(a, b, _digest(a), _digest(b))


def test_count_cannot_mask_swapped_xfail(inventory):
    sample = _sample()
    sample["items"].update({"a" * 64: _row("xfail"), "b" * 64: _row()})
    out = _check(inventory, json.dumps(sample).encode())
    assert out["findings"]["new_or_changed_xfail"] == ["a" * 64]
    assert out["xfail_to_pass"] == 1
    assert out["review_required"]
    assert not out["g1_authorized"] and not out["release_authorized"]


@pytest.mark.parametrize(
    "row,flag",
    [
        (_row("xfail", strict=False), "invalid_candidate"),
        (_row("xfail", reason="changed"), "new_or_changed_xfail"),
        (_row("skipped"), "new_skip"),
        (_row("failed"), "invalid_candidate"),
        (_row("incomplete"), "invalid_candidate"),
        (_row("xpass"), "invalid_candidate"),
        ({"marks": [], "outcome": "xfail"}, "invalid_candidate"),
        ({"marks": _row("xfail")["marks"], "outcome": "passed"}, "invalid_candidate"),
    ],
)
def test_required_review(inventory, row, flag):
    sample = _sample()
    sample["items"]["b" * 64] = row
    report = _check(inventory, json.dumps(sample).encode())
    assert report["review_required"] and report["findings"][flag] == ["b" * 64]


def test_missing_and_skipped_tests_need_review(inventory):
    sample = _sample()
    del sample["items"]["a" * 64]
    sample["items"]["d" * 64] = _row("skipped")
    report = _check(inventory, json.dumps(sample).encode())
    assert report["findings"]["new_skip"] == ["d" * 64]
    assert report["findings"]["missing"] == ["a" * 64]


def test_true_pass_and_extra_coverage_do_not_grant_release(inventory):
    sample = _sample()
    sample["items"].update({"b" * 64: _row(), "c" * 64: _row(), "d" * 64: _row()})
    out = _check(inventory, json.dumps(sample).encode())
    assert not out["review_required"]
    assert out["xfail_to_pass"] == 1
    assert not out["g1_authorized"] and not out["release_authorized"]


@pytest.mark.parametrize(
    "update",
    [
        {"lane": "postgres-2.0"},
        {"complete": 1},
        {"exit": False},
        {"exit": 1},
        {"complete": False},
        {"items": {}},
        {"extra": True},
        {"items": {"test_name": _row()}},
        {"items": {"a" * 64: _row("xfail", strict=1)}},
        {"items": {"a" * 64: {"outcome": "passed", "reason": "case", "marks": []}}},
    ],
)
def test_wrong_lane_incomplete_or_malformed(inventory, update):
    with pytest.raises(ValueError):
        _check(inventory, json.dumps(_sample(**update)).encode())


def test_duplicate_nested_key(inventory):
    raw = json.dumps(_sample()).replace('"strict": true', '"strict": false,"strict": true')
    with pytest.raises(ValueError):
        _check(inventory, raw.encode())


def test_cli_rejects_unpinned_input_without_disclosure(inventory, tmp_path, capsys):
    a = tmp_path / "secret-name"
    b = tmp_path / "candidate"
    first = json.dumps(_sample()).encode()
    second = json.dumps(_sample(items={"a" * 64: _row()})).encode()
    a.write_bytes(first)
    b.write_bytes(second)
    args = [
        "--baseline",
        str(a),
        "--candidate",
        str(b),
        "--expect-baseline-sha256",
        _digest(first),
        "--expect-candidate-sha256",
        _digest(second),
    ]
    assert inventory.main(args) == 1
    assert "secret-name" not in capsys.readouterr().out
    b.write_bytes(second + b" ")
    assert inventory.main(args) == 2
    assert "secret-name" not in capsys.readouterr().err


def _run(directory, source, *extra):
    path = directory / "result.json"
    tests = directory / "tests"
    tests.mkdir(exist_ok=True)
    (tests / "test_demo.py").write_text("import pytest\n" + source, encoding="utf-8")
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "-p",
        "g1_inventory",
        "--g1-output",
        str(path),
        "--g1-lane",
        "sqlite",
        *extra,
    ]
    env = {
        **os.environ,
        "PYTHONPATH": str(TOOL),
        "PYTEST_ADDOPTS": "",
        "ODIRAG_TEST_POSTGRES_URL": "",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        "PYTEST_PLUGINS": "",
    }
    # pytest-cov uses os.pathsep for auto-discovery. In the temporary
    # directory this would silently switch from branch to line coverage.
    if env.get("COV_CORE_CONFIG") == os.pathsep:
        env["COV_CORE_CONFIG"] = str(Path(__file__).resolve().parents[2] / "pyproject.toml")
    run = subprocess.run(cmd, cwd=directory, env=env, capture_output=True, text=True, timeout=30)
    return run.returncode, path


_DEMO = """
def test_first():
    pass

@pytest.mark.xfail(reason="opaque-reason", strict=True)
def test_second():
    assert False

def test_third():
    pytest.skip("opaque-skip")
"""


def test_real_run_protects_input_and_does_not_overwrite(inventory, tmp_path):
    code, path = _run(tmp_path, _DEMO)
    assert code == 0
    raw = path.read_bytes()
    assert path.stat().st_mode & 0o777 == 0o600
    assert b"test_second" not in raw and b"opaque" not in raw
    out = inventory.compare(raw, raw, _digest(raw), _digest(raw))
    assert out["baseline_count"] == 3 and not out["review_required"]
    assert {r["outcome"] for r in json.loads(raw)["items"].values()} == {
        "passed",
        "skipped",
        "xfail",
    }
    code, _ = _run(tmp_path, "def test_empty(): pass")
    assert code != 0 and path.read_bytes() == raw


@pytest.mark.parametrize(
    "source,extra",
    [
        (_DEMO, ("-k", "first")),
        (_DEMO, ("--collect-only",)),
        (_DEMO.replace("assert False", "assert True"), ()),
        (_DEMO.replace("strict=True", "strict=True, run=False"), ()),
        (_DEMO.replace("strict=True", "strict=True, condition=True"), ()),
    ],
)
def test_partial_or_changed_collection_is_not_accepted(inventory, tmp_path, source, extra):
    _, path = _run(tmp_path, source, *extra)
    raw = path.read_bytes()
    with pytest.raises(ValueError):
        inventory.compare(raw, raw, _digest(raw), _digest(raw))


@pytest.mark.parametrize(
    "changes",
    [
        (
            "@pytest.mark.xfail(strict=True, reason='abc')\ndef test_actual(): pytest.xfail('abc')",
            (),
        ),
        (
            "@pytest.mark.xfail(strict=True, reason='abc')\ndef test_one(): assert True",
            ("--runxfail",),
        ),
        ("@pytest.mark.xfail(True, strict=True, reason='abc')\ndef test_two(): assert False", ()),
        ("def test_dynamic(): pytest.xfail('dynamic')", ()),
    ],
)
def test_nonstandard_xfail_does_not_get_a_clean_inventory(inventory, tmp_path, changes):
    source, extra = changes
    code, path = _run(tmp_path, source, *extra)
    assert code == 0
    raw = path.read_bytes()
    try:
        result = inventory.compare(raw, raw, _digest(raw), _digest(raw))
    except ValueError:
        return
    assert result["review_required"]


def test_xfail_cannot_mask_unrelated_runtime_error(inventory, tmp_path):
    code, path = _run(tmp_path, _DEMO.replace("assert False", "raise RuntimeError('wrong cause')"))
    assert code == 0
    assert not json.loads(path.read_bytes())["complete"]


def test_no_stdout_on_unknown_schema_or_type(inventory, tmp_path, capsys):
    base = tmp_path / "arbitrary"
    base.write_text('{"items": "must never appear in output"}')
    pin = _digest(base.read_bytes())
    code = inventory.main(
        [
            "--baseline",
            str(base),
            "--candidate",
            str(base),
            "--expect-baseline-sha256",
            pin,
            "--expect-candidate-sha256",
            pin,
        ]
    )
    out = capsys.readouterr()
    assert code == 2 and not out.out and "arbitrary" not in out.err


@pytest.mark.parametrize(
    "version, lane, expected",
    [
        ("2.0.52", "postgres-2.0", True),
        ("2.1.10", "postgres-2.1", True),
        ("2.0.52", "postgres-2.1", False),
        ("2.10.0", "postgres-2.1", False),
        ("2.1.10", "sqlite", False),
    ],
)
def test_declared_lane_matches_runtime(inventory, monkeypatch, version, lane, expected):
    monkeypatch.delenv("ODIRAG_TEST_POSTGRES_URL", raising=False)
    assert inventory._lane_matches("sqlite")
    assert not inventory._lane_matches("postgres-2.0")
    monkeypatch.setenv("ODIRAG_TEST_POSTGRES_URL", "postgresql://fixture.invalid/isolated")
    monkeypatch.setattr("importlib.metadata.version", lambda _: version)
    assert inventory._lane_matches(lane) is expected
