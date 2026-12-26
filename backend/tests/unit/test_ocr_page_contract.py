"""Negative controls for the isolated decision comparator, not an OCR benchmark."""

import json
import runpy
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "scripts/eval/ocr_page_contract.py"


@pytest.fixture
def check(tmp_path, monkeypatch):
    tool = runpy.run_path(str(SCRIPT))
    path = tmp_path / "observations.jsonl"
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), str(path)])
    observations = {
        key: json.dumps({"id": key, **expected}) for key, expected in tool["_load_matrix"]().items()
    }

    def run(rows):
        path.write_text("\n".join(rows) + "\n", encoding="utf-8")
        return tool["main"]()

    return observations, run


def test_comparator_accepts_exact_match_in_any_order(check):
    rows, run = check
    assert run(reversed(rows.values())) == 0


@pytest.mark.parametrize(
    "case, field, value",
    [
        ("stamp-noisy-jpeg", "notice", []),
        ("first-gap", "cited", [1]),
        ("middle-gap", "readable", [1, 2, 3]),
        ("two-gaps", "missing", [4, 1]),
        ("two-gaps", "notice", [1, 1, 4]),
        ("deny-amount", "decision", "excerpt"),
        ("deny-stale-vector", "cited", [1]),
        ("deny-withdrawn", "notice", [3]),
        ("invalid-lost-slot", "status", "partial"),
        ("read-error", "decision", "normal"),
    ],
)
def test_detects_each_mismatched_field(check, capsys, case, field, value):
    rows, run = check
    rows[case] = json.dumps({**json.loads(rows[case]), field: value})
    assert run(rows.values()) == 1
    assert capsys.readouterr().err == f"{case} {field}\n"


def test_rejects_omission_duplicate_and_foreign_rows(check, capsys):
    rows, run = check
    assert run([*rows.values(), rows["first-gap"]]) == 2
    del rows["first-gap"]
    assert run(rows.values()) == 1
    assert "first-gap absent" in capsys.readouterr().err
    rows["x"] = json.dumps({**json.loads(rows["middle-gap"]), "id": "private-text"})
    assert run(rows.values()) == 2
    assert "private-text" not in capsys.readouterr().err


@pytest.mark.parametrize("invalid", [True, 1.0, "1", None])
def test_no_page_number_coercion(check, invalid):
    rows, run = check
    key = "stamp-alpha-png"
    rows[key] = json.dumps({**json.loads(rows[key]), "cited": [invalid]})
    assert run(rows.values()) == 2


@pytest.mark.parametrize(
    "prefix",
    ['"id": "other",', '"quote": "private-text",', " " * 4096, "not-json"],
)
def test_rejects_ambiguous_or_extra_input(check, capsys, prefix):
    rows, run = check
    key = "middle-gap"
    rows[key] = "{" + prefix + rows[key][1:]
    assert run(rows.values()) == 2
    assert "private-text" not in capsys.readouterr().err


def test_modified_matrix_rejected(check, monkeypatch, tmp_path):
    rows, run = check
    changed = tmp_path / "matrix.jsonl"
    changed.write_bytes(b"{}\n")
    tool = runpy.run_path(str(SCRIPT))
    monkeypatch.setitem(tool["main"].__globals__, "MATRIX", changed)
    assert run(rows.values()) == 0
    assert tool["main"]() == 2
