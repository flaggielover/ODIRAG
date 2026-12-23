import asyncio
import json
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from app.ocr.local import LocalOcrProvider, OcrSettings, offline_provider
from app.ocr.tesseract_worker import parse_tsv


def local(monkeypatch, tmp_path, **kw):
    for name in ["fake", "chi_sim.traineddata", "eng.traineddata"]:
        (tmp_path / name).write_bytes(b"fake")
    monkeypatch.setattr("shutil.which", lambda _: str(tmp_path / "fake"))
    return LocalOcrProvider(OcrSettings(provider="local", tessdata=tmp_path, **kw))


def test_disabled_and_identity(monkeypatch, tmp_path):
    assert offline_provider(OcrSettings()) is None
    assert (
        local(monkeypatch, tmp_path).version
        != local(monkeypatch, tmp_path, min_confidence=0.9).version
    )
    monkeypatch.setattr("shutil.which", lambda _: None)
    with pytest.raises(RuntimeError):
        offline_provider(OcrSettings(provider="local"))


@pytest.mark.parametrize(
    "fields",
    [
        dict(provider="remote"),
        dict(languages="../x"),
        dict(max_pages=51),
        dict(timeout_s=0),
        dict(min_confidence=0),
    ],
)
def test_invalid_options(fields):
    with pytest.raises(ValidationError):
        OcrSettings(**fields)


def test_parse_tsv():
    raw = "header\n5\t1\t1\t1\t1\t1\t0\t0\t0\t0\t95\t市政府\n"
    assert parse_tsv(raw.encode()) == ("市政府", 0.95)
    with pytest.raises(ValueError):
        parse_tsv(raw.replace("95", "nan").encode())


@pytest.mark.parametrize(
    ("data", "status", "text"),
    [
        ({"error": "OCR_PAGE_LIMIT"}, "failed", ""),
        ({"error": "sensitive"}, "failed", ""),
        ({"pages": ["secret"], "confidence": [0.8]}, "failed", ""),
        ({"pages": ["secret"], "confidence": []}, "failed", ""),
        ({"pages": ["secret"], "confidence": [1.1]}, "failed", ""),
        (
            {"pages": ["safe", "secret", "end"], "confidence": [0.85, 0.1, 1]},
            "partial",
            "safe\f\fend",
        ),
        ({"pages": ["ok"], "confidence": [0.99]}, "success", "ok"),
    ],
)
async def test_private_pages(monkeypatch, tmp_path, data, status, text):
    provider = local(monkeypatch, tmp_path)
    monkeypatch.setattr(provider, "_run", AsyncMock(return_value=json.dumps(data).encode()))
    result = await provider.recognize(b"x", file_type="pdf", filename="private")
    assert (result.status, result.text) == (status, text)
    assert "secret" not in str(result) and "sensitive" not in str(result)


async def test_deadline_and_cancellation(monkeypatch, tmp_path):
    provider = local(monkeypatch, tmp_path, timeout_s=0.02)

    async def blocked(*args):
        await asyncio.Event().wait()

    monkeypatch.setattr(provider, "_run", blocked)

    async def one():
        return await provider.recognize(b"x", file_type="png", filename="")

    results = await asyncio.gather(one(), one())
    assert all(r.retryable and r.error_code == "OCR_TIMEOUT" for r in results)
    task = asyncio.create_task(one())
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not provider._slot.locked()


def test_scoring_counts_rejected_pages_and_never_matches_a_partial_amount():
    import runpy
    from pathlib import Path

    score = runpy.run_path(str(Path(__file__).resolve().parents[3] / "scripts/eval/ocr_sample.py"))[
        "metrics"
    ]
    expected = "补助 50 元"
    assert score(expected, "补助 500 元", [expected])["correct"] == 0
    assert score(expected, "", [expected])["edits"] == 5
    assert score(expected, "补助50元", [expected])["correct"] == 1
    with pytest.raises(ValueError):
        score(expected, "补助50元", ["50"])


async def test_isolated_parser_keeps_page_numbers_and_never_persists_rejected_page(
    monkeypatch, tmp_path
):
    from app.models import Attachment
    from app.services.parsing import ParsingService

    engine = local(monkeypatch, tmp_path)
    data = {"pages": ["approved", "private", "last"], "confidence": [0.98, 0.6, 0.99]}
    mocked = AsyncMock(return_value=json.dumps(data).encode())
    monkeypatch.setattr(engine, "_run", mocked)
    path = tmp_path / "test.png"
    path.write_bytes(b"image")
    item = Attachment(
        id=1,
        attachment_name="test.png",
        source_url="https://example.org/test.png",
        local_path=str(path),
    )
    repo = AsyncMock()
    repo.get_attachment.return_value = item
    parser = ParsingService(repo, ocr_provider=engine)
    record = await parser.parse_attachment(1)
    assert record.text == "approved\f\flast" and item.parsed_text == record.text
    assert item.ocr_provider == engine.name and item.ocr_version == engine.version
    assert item.ocr_page_count == 3 and item.ocr_status == "partial"
    assert item.extraction_method == "image_ocr"


def test_field_scoring_requires_one_distinct_annotation_and_hit_per_occurrence():
    import runpy
    from pathlib import Path

    score = runpy.run_path(str(Path(__file__).resolve().parents[3] / "scripts/eval/ocr_sample.py"))[
        "metrics"
    ]
    line = "补助50元"
    repeated = f"{line}\n{line}"
    assert score(repeated, line, [line, line])["correct"] == 1
    with pytest.raises(ValueError):
        score(line, line, [line, line])
    with pytest.raises(ValueError):
        score("一", "一", "一")


def test_static_webp_uses_bounded_native_decoder(monkeypatch):
    from base64 import b64decode
    from types import SimpleNamespace

    from app.ocr import tesseract_worker as worker

    # Single 4 x 3 white image. Stand in for libwebp when running API-only CI.
    raw = b64decode("UklGRiQAAABXRUJQVlA4IBgAAAAwAQCdASoEAAMAAgA0JaQAA3AA/vuUAAA=")
    calls = []

    def run(*args, **kwargs):
        calls.append(kwargs["input"])
        return SimpleNamespace(stdout=b"header\n5\t1\t1\t1\t1\t1\t0\t0\t0\t0\t95\tOK\n")

    monkeypatch.setattr(worker.subprocess, "run", run)
    opts = dict(tessdata="test", languages="chi_sim+eng", min_confidence=0.85, max_pages=1)
    monkeypatch.setattr(worker, "_webp_size", lambda data: (4, 3))

    def read(data):
        return worker.read_document("tesseract", "webp", opts, data)

    assert read(raw)["pages"] == ["OK"]
    for bad in [raw[:20], raw[:12] + b"VP8X" + raw[16:20] + b"\x02" + raw[21:], b"bad"]:
        with pytest.raises(ValueError):
            read(bad)
    monkeypatch.setattr(worker, "_webp_size", lambda data: (4096, 4096))
    with pytest.raises(ValueError):
        read(raw)
    assert calls == [raw]


async def test_cancel_reaps_native_child_before_returning(monkeypatch, tmp_path):
    import os
    import sys
    from pathlib import Path

    import pymupdf

    if sys.platform != "linux":
        pytest.skip("Linux process groups")
    local(monkeypatch, tmp_path)
    pidfile = tmp_path / "pid"
    fake = tmp_path / "fake"
    fake.write_text(f'#!/bin/sh\necho $$ > "{pidfile}"\nexec /bin/sleep 60\n')
    fake.chmod(0o700)
    provider = LocalOcrProvider(OcrSettings(provider="local", tessdata=tmp_path))
    with pymupdf.open() as document:
        document.new_page(width=100, height=100)
        pdf = document.tobytes()
    task = asyncio.create_task(provider.recognize(pdf, file_type="pdf", filename=""))

    def wait_for_pid():
        import time

        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if pidfile.exists() and pidfile.read_text().strip():
                return int(pidfile.read_text())
            time.sleep(0.01)
        raise TimeoutError("fake engine did not start")

    try:
        pid = await asyncio.to_thread(wait_for_pid)
        assert os.getpgid(pid) != os.getpgrp()
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert not await asyncio.to_thread(Path(f"/proc/{pid}").exists)
    assert not provider._slot.locked()
