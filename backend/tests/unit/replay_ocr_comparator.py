"""Measurement limits of #64. These are comparator controls, never OCR observations."""

import json
import runpy
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "scripts/eval/ocr_page_contract.py"


@pytest.fixture
def compare(tmp_path, monkeypatch):
    # Explicitly require the isolated #64 tree. Never download or guess a comparator.
    assert SCRIPT.is_file(), "Replay in a checkout containing #64, see OCR_PAGE_REPLAY.md"
    checker = runpy.run_path(str(SCRIPT))
    known = checker["_load_matrix"]()
    path = tmp_path / "observations.jsonl"
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), str(path)])

    def run(key, **changes):
        # Frozen rows only exercise the comparison mechanism. No candidate ran.
        rows = [
            json.dumps({"id": k, **v, **(changes if k == key else {})}) for k, v in known.items()
        ]
        path.write_text("\n".join(rows) + "\n", encoding="utf-8")
        return checker["main"]()

    return run


@pytest.mark.parametrize("fault", ["lost-slot", "extra-slot", "swapped", "page-text-mismatch"])
def test_false_complete_report(compare, capsys, fault):
    key = "invalid-" + fault
    assert compare(key, status="complete", readable=[1, 2, 3], decision="normal", cited=[1]) == 1
    errors = capsys.readouterr().err.splitlines()
    assert errors == [f"{key} {field}" for field in ("status", "readable", "decision", "cited")]


@pytest.mark.parametrize("bad_pages", [[1], [2, 2], [2, 3], [3, 2], [0], [-1], [4], []])
def test_claimed_physical_page_must_match(compare, capsys, bad_pages):
    assert compare("ocr-fixed-rebuilt", cited=bad_pages) == 1
    assert capsys.readouterr().err == "ocr-fixed-rebuilt cited\n"


def test_actual_page_binding_is_out_of_band(compare, capsys):
    # A mutation of text-to-page binding cannot be reconstructed from a page
    # number alone. An observer must verify it before projecting the six fields.
    physical = ("INTRODUCTION", "TRANSPORT", "APPENDIX")
    for quote, valid in (("TRANSPORT", True), ("APPENDIX", False)):
        page = 2
        assert (physical[page - 1] == quote) is valid
        assert compare("ocr-fixed-rebuilt", cited=[page]) == 0
        assert "remain unverified" in capsys.readouterr().out
    # The v1 comparator must still reject extra data, even as a proposed remedy.
    assert compare("ocr-fixed-rebuilt", quote="APPENDIX") == 2
    assert "APPENDIX" not in capsys.readouterr().err
