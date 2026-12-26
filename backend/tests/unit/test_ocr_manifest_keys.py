"""Ambiguous OCR manifest rows must never reach recognition or the quality report."""

import json
import runpy
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "scripts/eval/ocr_sample.py"


@pytest.mark.parametrize(
    "duplicate",
    [
        '"fields":[]',
        '"human_checked":true',
        r'"human_chec\u006bed":true',
        '"layer":"clear"',
        '"file":"clear-0.png"',
        '"text":"金额5万元"',
        '"unpublished":"sensitive","unpublished":null',
        r'"metadata":[{"origin":"private","ori\u0067in":"public"}]',
    ],
)
async def test_duplicate_manifest_key_rejected_before_first_page(
    tmp_path, monkeypatch, capsys, duplicate
):
    evaluate = runpy.run_path(str(SCRIPT))["evaluate"]
    line = "金额5万元"
    output = SimpleNamespace(text=line, pages=(line,), status="success")
    recognize = AsyncMock(return_value=output)
    provider = SimpleNamespace(version="synthetic", recognize=recognize)
    monkeypatch.setitem(evaluate.__globals__, "offline_provider", lambda options: provider)
    path = tmp_path / "manifest.jsonl"
    rows = []
    for layer, count in {"image": 5, "degraded": 10, "table": 5, "mixed": 5, "clear": 15}.items():
        for i in reversed(range(count)):
            file = f"{layer}-{i}.png"
            (tmp_path / file).write_bytes(file.encode())
            row = dict(file=file, human_checked=True, text=line, fields=[line], layer=layer)
            rows.append(json.dumps(row))
    rows[-1] = rows[-1][:-1] + "," + duplicate + "}"
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"^duplicate OCR manifest key$"):
        await evaluate(path)
    recognize.assert_not_awaited()
    assert capsys.readouterr().out == ""


def test_duplicate_keys_fail_cli_without_echoing_private_content(tmp_path, monkeypatch, capsys):
    path = tmp_path / "private-manifest.jsonl"
    path.write_text(
        r'{"private-key":"private-page","private-\u006bey":""}' + "\n", encoding="utf-8"
    )
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), str(path)])
    with pytest.raises(SystemExit) as exc_info:
        runpy.run_path(str(SCRIPT), run_name="__main__")
    assert exc_info.value.code == 2
    streams = capsys.readouterr()
    assert streams.out == ""
    assert streams.err == "Invalid OCR manifest: duplicate JSON key\n"


@pytest.mark.parametrize("contents", [None, '{"private":"value","private":'])
def test_cli_input_errors_do_not_disclose_paths_or_rows(tmp_path, monkeypatch, capsys, contents):
    path = tmp_path / "private-manifest.jsonl"
    if contents is not None:
        path.write_text(contents, encoding="utf-8")
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), str(path)])
    with pytest.raises(SystemExit) as exc_info:
        runpy.run_path(str(SCRIPT), run_name="__main__")
    assert exc_info.value.code == 2
    streams = capsys.readouterr()
    assert streams.out == ""
    assert streams.err == "Check OCR manifest, page inputs and local OCR configuration\n"
