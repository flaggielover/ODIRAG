"""Exercise the offline manifest gate with synthetic data only."""

import asyncio
import json
import runpy
from pathlib import Path

import pytest

from app.ocr.base import OcrResult

LINE = "测试金额 50 元"
OK = OcrResult(LINE, (LINE,))
STRATA = {"clear": 15, "degraded": 10, "table": 5, "mixed": 5, "image": 5}


def _manifest(directory, layer, *, absolute=False):
    directory.mkdir()
    path = directory / "manifest.jsonl"
    with path.open("w", encoding="utf-8") as stream:
        for name, count in STRATA.items():
            for i in range(count):
                file = directory / f"{name}-{i}.png"
                fault = name == layer and i == 0
                file.write_bytes(b"fault" if fault else file.name.encode())
                row = dict(
                    file=str(file) if absolute and fault else file.name,
                    layer=name,
                    fields=[LINE],
                    text=LINE,
                    human_checked=True,
                )
                print(json.dumps(row), file=stream)
    return path


class _Synthetic:
    version = "synthetic"

    def __init__(self, fault):
        self.fault = fault

    async def recognize(self, raw, **kwargs):
        await asyncio.sleep(0)
        return self.fault if raw == b"fault" else OK


@pytest.fixture
def evaluate(monkeypatch):
    script = Path(__file__).resolve().parents[3] / "scripts/eval/ocr_sample.py"
    run = runpy.run_path(str(script))["evaluate"]

    def with_fault(fault):
        monkeypatch.setitem(run.__globals__, "offline_provider", lambda options: _Synthetic(fault))
        return run

    return with_fault


@pytest.mark.parametrize("layer", STRATA)
@pytest.mark.parametrize("error", ["OCR_PAGE_LIMIT", "OCR_TIMEOUT", "OCR_INVALID_DOCUMENT"])
async def test_unverified_page_blocks_gate_without_losing_denominator(
    tmp_path, evaluate, capsys, layer, error
):
    run = evaluate(OcrResult("", status="failed", error_code=error))
    assert not await run(_manifest(tmp_path / "fixture", layer))
    output = capsys.readouterr().out
    assert LINE not in output and str(tmp_path) not in output
    stats = json.loads(output)["layers"][layer]
    assert stats["unverified_pages"] == stats["failed"] == stats["rejected_pages"] == 1
    assert stats["fields"] == stats["pages"] == STRATA[layer]
    assert stats["raw_correct"] == STRATA[layer] - 1


@pytest.mark.parametrize("fault", [OcrResult(LINE), OcrResult(LINE, ("other",))])
async def test_unverified_text_never_gets_credit(tmp_path, evaluate, capsys, fault):
    assert not await evaluate(fault)(_manifest(tmp_path / "fixture", "image"))
    stats = json.loads(capsys.readouterr().out)["layers"]["image"]
    assert stats["unverified_pages"] == stats["rejected_fields"] == 1
    assert stats["raw_correct"] == stats["correct"] == 4


async def test_verified_single_page_rejection_keeps_existing_scoring(tmp_path, evaluate, capsys):
    run = evaluate(OcrResult("", ("",), status="failed", error_code="OCR_LOW_CONFIDENCE"))
    assert await run(_manifest(tmp_path / "fixture", "degraded"))
    stats = json.loads(capsys.readouterr().out)["layers"]["degraded"]
    assert stats["unverified_pages"] == 0
    assert stats["failed"] == stats["rejected_fields"] == 1
    assert stats["raw_field_accuracy"] == 0.9


async def test_independent_manifests_do_not_share_failures(tmp_path, evaluate):
    run = evaluate(OcrResult("", status="failed", error_code="OCR_TIMEOUT"))
    good = _manifest(tmp_path / "good", None)
    bad = _manifest(tmp_path / "bad", "table")
    assert await asyncio.gather(run(good), run(bad)) == [True, False]


async def test_multiple_pages_and_absolute_paths_stay_out(tmp_path, evaluate):
    run = evaluate(OcrResult(LINE, (LINE, LINE)))
    with pytest.raises(ValueError, match="one page"):
        await run(_manifest(tmp_path / "multi", "clear"))
    with pytest.raises(ValueError, match="invalid page input"):
        await evaluate(OK)(_manifest(tmp_path / "absolute", "clear", absolute=True))
