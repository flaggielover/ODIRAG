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


def tsv(*lines):
    rows = ["header"]
    for index, words in enumerate(lines):
        rows.extend(
            f"5\t1\t1\t1\t{index}\t{i}\t0\t0\t0\t0\t{score}\t{word}"
            for i, (word, score) in enumerate(words)
        )
    return "\n".join(rows).encode()


def test_tsv_boundaries_preserve_policy_and_distinct_numbers():
    from app.cleaners import clean_text
    from app.policy_intelligence import PolicyFactExtractor

    first = "本 办 法 自 2020 年 1 月 1 日 起 施行 ， 有 效 期 五 年 。"
    second = "《港口 补助 办 法 》 同 时 废止 。"
    raw = tsv(*[[(w, 95) for w in line.split()] for line in (first, second, "REPORT A 15 000")])
    text, _ = parse_tsv(raw)
    reference = "本办法自2020年1月1日起施行，有效期五年。\n《港口补助办法》同时废止。"
    assert text == reference + "\nREPORT A 15 000"
    extractor = PolicyFactExtractor()
    record = extractor.extract("src", clean_text(text.rsplit("\n", 1)[0]), title="航运办法")
    assert record == extractor.extract("src", clean_text(reference), title="航运办法")
    assert "validity_period" in record.facts and len(record.relations) == 1


@pytest.mark.parametrize(
    "score,code",
    [(53, "OCR_LOW_CONFIDENCE"), (0, "OCR_LOW_CONFIDENCE"), (None, "OCR_EMPTY_PAGE"), (85, None)],
)
async def test_token_floor_and_no_tokens(monkeypatch, tmp_path, score, code):
    from types import SimpleNamespace

    from app.ocr import tesseract_worker as worker

    provider = local(monkeypatch, tmp_path)
    sample = tsv() if score is None else tsv([("A" * 30, 99), ("金骆", score)])
    monkeypatch.setattr(worker, "_images", lambda *_: [b"png"])
    monkeypatch.setattr(worker.subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout=sample))
    payload = worker.read_document("fake", "png", provider.options.model_dump(), b"img")
    if code:
        assert payload["pages"] == [""]
    monkeypatch.setattr(provider, "_run", AsyncMock(return_value=json.dumps(payload).encode()))
    result = await provider.recognize(b"x", file_type="png", filename="")
    assert result.error_code == code
    assert bool(result.text) == (code is None)
    if score is not None:
        assert result.page_confidences[0] > 0.90


@pytest.mark.parametrize(
    "code,retry",
    [("OCR_TIMEOUT", True), ("OCR_INVALID_DOCUMENT", False), ("OCR_LOW_CONFIDENCE", False)],
)
async def test_parser_failure_is_audited_without_text(monkeypatch, tmp_path, code, retry):
    from app.models import Attachment
    from app.ocr.base import OcrResult
    from app.services.parsing import ParsingService

    engine = local(monkeypatch, tmp_path)
    failed = OcrResult("", ("", ""), status="failed", error_code=code, retryable=retry)
    monkeypatch.setattr(engine, "recognize", AsyncMock(return_value=failed))
    path = tmp_path / "test.png"
    path.write_bytes(b"img")
    item = Attachment(
        id=1,
        attachment_name="test.png",
        source_url="https://example.org/test.png",
        local_path=str(path),
    )
    repo = AsyncMock()
    repo.get_attachment.return_value = item
    with pytest.raises(ValueError, match="attachment OCR failed"):
        await ParsingService(repo, ocr_provider=engine).parse_attachment(1)
    assert (item.error_code, item.retryable) == (code, retry)
    assert item.ocr_page_count == 2 and item.parsed_text is None
    assert item.extracted_text_length == item.ocr_text_length == 0
    repo.commit.assert_awaited()


async def test_bad_images_permanent_before_engine_launch(monkeypatch, tmp_path):
    import pymupdf

    engine = local(monkeypatch, tmp_path)
    with pymupdf.open() as doc:
        pix = doc.new_page(width=50, height=50).get_pixmap()
        png = pix.tobytes()
        jpg = pix.tobytes("jpeg")
    for data in (b"bad", png[:12], png[:-5], png[:40] + bytes([png[40] ^ 1]) + png[41:], jpg[:-2]):
        result = await engine.recognize(data, file_type="png", filename="")
        assert result.error_code == "OCR_INVALID_DOCUMENT" and not result.retryable
    for data in (png, jpg):
        result = await engine.recognize(data, file_type="png", filename="")
        assert result.error_code == "OCR_WORKER_FAILED" and result.retryable


def test_scoring_visible_spaces_and_false_accepts():
    import runpy
    from pathlib import Path

    score = runpy.run_path(str(Path(__file__).resolve().parents[3] / "scripts/eval/ocr_sample.py"))[
        "metrics"
    ]
    line = "有效期五年"
    result = score(line, "有 效 期 五 年", [line])
    assert result["raw_edits"] == 4 and result["edits"] == 0
    assert result["raw_correct"] == 0 and result["correct"] == 1
    assert result["false_accepts"] == 1 and result["rejected_fields"] == 0
    rejected = score(line, "", [line])
    assert rejected["false_accepts"] == 0 and rejected["rejected_fields"] == 1
    with pytest.raises(ValueError):
        score(line, " " * 10001, [line])


@pytest.mark.parametrize(
    "line,allowed",
    [
        ("补助金额150007", False),
        ("金额：１２３４", False),
        ("补贴金额 1 500 元", False),
        ("金额1500元，金额2000", False),
        ("经费金额：250.5万元", True),
        ("金额 1,500 元", True),
        ("金额为￥800", True),
        ("2026年1月1日", True),
        ("REPORT A 15 000", True),
    ],
)
def test_ambiguous_amount_is_never_repaired(monkeypatch, line, allowed):
    from types import SimpleNamespace

    from app.ocr import tesseract_worker as worker

    monkeypatch.setattr(worker, "_images", lambda *_: [b"png"])
    sample = tsv([(line, 99)])
    monkeypatch.setattr(worker.subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout=sample))
    payload = worker.read_document("fake", "png", OcrSettings().model_dump(), b"img")
    assert payload["pages"] == ([line] if allowed else [""])


async def test_native_pdf_ocr_cache_reuse_and_invalidation(monkeypatch, tmp_path):
    import pymupdf

    from app.models import Attachment
    from app.services.parsing import ParsingService

    path = tmp_path / "scan.pdf"

    def scan(width):
        with pymupdf.open() as doc:
            doc.new_page(width=width, height=200)
            path.write_bytes(doc.tobytes())

    scan(200)
    engine = local(monkeypatch, tmp_path)
    payload = {"pages": ["approved"], "confidence": [0.95]}
    recognize = AsyncMock(return_value=json.dumps(payload).encode())
    monkeypatch.setattr(engine, "_run", recognize)
    item = Attachment(
        id=1,
        attachment_name=path.name,
        source_url="https://example.org/scan.pdf",
        local_path=str(path),
    )
    repo = AsyncMock()
    repo.get_attachment.return_value = item
    parser = ParsingService(repo, ocr_provider=engine)
    first = await parser.parse_attachment(1)
    assert item.extraction_method == "pdf_ocr" and item.parser == "ocr"
    assert (await parser.parse_attachment(1)).text == first.text == "approved"
    assert recognize.await_count == 1
    monkeypatch.setattr(engine, "version", "other-revision")
    await parser.parse_attachment(1)
    assert recognize.await_count == 2 and item.ocr_version == "other-revision"
    scan(204)
    await parser.parse_attachment(1)
    assert recognize.await_count == 3
    await parser.parse_attachment(1, force=True)
    assert recognize.await_count == 4


@pytest.mark.parametrize("zero", ["〇", "○", "◯"])
def test_tsv_chinese_zero_preserves_date_and_evidence(zero):
    from app.policy_intelligence import PolicyFactExtractor

    line = f"本办法自二{zero}二{zero}年一月一日起施行，有效期五年。"
    text, _ = parse_tsv(tsv([(char, 95) for char in line]))
    assert text == line
    extract = PolicyFactExtractor().extract
    record = extract("src", text, title="航运办法")
    assert record == extract("src", line, title="航运办法")
    # Preserve the glyph. Only U+3007 has an exact date in the frozen extractor.
    assert ("effective_on" if zero == "〇" else "effective_on_written") in record.facts
    assert "validity_period" in record.facts


@pytest.mark.parametrize("marker", [0xE1, 0xFE])
def test_main_jpeg_must_end_outside_thumbnail_or_comment(marker):
    import pymupdf

    from app.ocr.tesseract_worker import _check_image

    with pymupdf.open() as doc:
        jpg = doc.new_page(width=48, height=48).get_pixmap().tobytes("jpeg")
    payload = b"Exif\0\0" + jpg
    segment = bytes([255, marker]) + (len(payload) + 2).to_bytes(2, "big") + payload
    data = jpg[:2] + segment + jpg[2:]
    _check_image(data)
    for cut in [len(segment) + 2, len(data) - 10, len(data) - 2, len(data) - 1]:
        with pytest.raises(ValueError):
            _check_image(data[:cut])
    with pytest.raises(ValueError):
        _check_image(jpg[:2] + b"\xff\xe1\xff\xff" + jpg[2:])


def _scan_pdf(damage):
    import pymupdf

    with pymupdf.open() as doc:
        page = doc.new_page(width=230, height=240)
        for n in range(8):
            page.insert_text((15, 25 + n * 25), f"Policy section {n}")
        photo = page.get_pixmap().tobytes("jpeg")
    with pymupdf.open() as doc:
        page = doc.new_page(width=230, height=240)
        ref = page.insert_image(page.rect, stream=photo)
        if damage in {"jpeg", "array", "later"}:
            if damage == "later":
                doc.new_page(pno=0, width=40, height=40)
            doc.update_stream(ref, photo[: len(photo) * 92 // 100], compress=False)
            doc.xref_set_key(ref, "Filter", "[/DCTDecode]" if damage == "array" else "/DCTDecode")
        data = doc.tobytes(garbage=4, deflate=True)
        return data[:-40] if damage == "container" else data


@pytest.mark.parametrize("damage", ["container", "jpeg", "array", "later"])
async def test_truncated_pdf_is_permanent_before_ocr(monkeypatch, tmp_path, damage):
    # The executable is not runnable. Reaching it would be a retryable worker error.
    engine = local(monkeypatch, tmp_path)
    result = await engine.recognize(_scan_pdf(damage), file_type="pdf", filename="scan.pdf")
    assert result.error_code == "OCR_INVALID_DOCUMENT"
    assert not result.retryable and not result.text and not result.pages


def test_repacked_scan_and_multiple_scan_markers():
    from app.ocr.tesseract_worker import _check_jpeg, _images

    (image,) = _images("pdf", _scan_pdf(None), 1)
    assert image.startswith(b"\x89PNG")
    # Isolate marker traversal from pixel decoding. Two scans, a stuffed byte,
    # fill, restart and an intervening length-delimited table.
    start = b"\xff\xd8"
    scan = b"\xff\xda\x00\x02"
    table = b"\xff\xc4\x00\x04\xff\xd9"
    end = b"\xff\xd9"
    _check_jpeg(start + scan + b"p\xff\x00x\xff\xff\xd0y" + table + scan + b"z" + end)
    with pytest.raises(ValueError):
        _check_jpeg(start + table + end)
    with pytest.raises(ValueError):
        _check_jpeg(start + scan + table + b"not a marker" + end)
    with pytest.raises(ValueError, match="segment"):
        _check_jpeg(start + b"\xff\xe1\xff\xff" + end)


async def test_missing_cleaned_page_overrides_success_and_retains_retry(monkeypatch, tmp_path):
    from app.models import Attachment
    from app.ocr import OcrResult
    from app.services.parsing import ParsingService

    provider = local(monkeypatch, tmp_path)
    result = OcrResult("one", ("one", "  "), "success", retryable=True)
    monkeypatch.setattr(provider, "recognize", AsyncMock(return_value=result))
    path = tmp_path / "scan.jpg"
    path.write_bytes(b"image")
    item = Attachment(
        id=1,
        attachment_name=path.name,
        source_url="https://example.org/scan.jpg",
        local_path=str(path),
    )
    repo = AsyncMock()
    repo.get_attachment.return_value = item
    record = await ParsingService(repo, ocr_provider=provider).parse_attachment(1)
    assert item.parse_status == item.ocr_status == "partial"
    assert item.retryable and item.requires_ocr
    assert item.error_code == "OCR_PARTIAL" and record.metadata["ocr_missing_pages"] == [2]


def test_progressive_document_with_restart_intervals():
    from pathlib import Path

    from app.ocr.tesseract_worker import _check_jpeg, _images

    # Two synthetic lines of text, Pillow progressive JPEG, restart_marker_blocks=4.
    photo = (Path(__file__).parents[1] / "fixtures" / "ocr-restart.jpg").read_bytes()
    assert photo.count(b"\xff\xda") > 1
    assert b"\xff\xd0" in photo and b"\xff\x00" in photo
    (image,) = _images("jpg", photo, 1)
    assert image.startswith(b"\x89PNG")
    for cut in range(len(photo)):
        with pytest.raises(ValueError):
            _check_jpeg(photo[:cut])
    with pytest.raises(ValueError):
        _check_jpeg(b"xx" + photo[2:])


def _stream_pdf(encoding, damage, *, later=False):
    import zlib
    from pathlib import Path

    import pymupdf

    jpeg = (Path(__file__).parents[1] / "fixtures" / "ocr-restart.jpg").read_bytes()
    with pymupdf.open() as doc:
        page = doc.new_page(width=288, height=128)
        if later:
            page.insert_text((15, 30), "First page")
            page = doc.new_page(width=288, height=128)
        first = page.insert_image((0, 0, 144, 64), stream=jpeg)
        pix = pymupdf.Pixmap(jpeg)
        ref = page.insert_image((0, 64, 144, 128), pixmap=pix)
        assert [item[0] for item in page.get_images()] == [first, ref]
        data = jpeg[:-2] if damage == "jpeg" else jpeg
        if encoding == "flate":
            samples = pix.samples[:-144] if damage == "row" else pix.samples
            raw, filters = zlib.compress(samples), "/FlateDecode"
        elif encoding == "wrapped":
            raw, filters = zlib.compress(data), "[/FlateDecode/DCTDecode]"
        elif encoding == "hex":
            raw, filters = data.hex().encode() + b">", "[/ASCIIHexDecode/DCTDecode]"
        else:
            raw, filters = data, "/DCTDecode"
        if damage == "cut":
            raw = raw[: len(raw) * 92 // 100]
        if damage == "checksum":
            raw = raw[:-1] + bytes([raw[-1] ^ 1])
        if damage == "empty":
            raw = b""
        doc.update_stream(ref, raw, compress=False)
        doc.xref_set_key(ref, "Filter", filters)
        return doc.tobytes()


@pytest.mark.parametrize("encoding", ["flate", "dct", "wrapped", "hex"])
def test_two_complete_scan_images(encoding):
    from app.ocr.tesseract_worker import _images

    (image,) = _images("pdf", _stream_pdf(encoding, None), 1)
    assert image.startswith(b"\x89PNG")


@pytest.mark.parametrize(
    "encoding,damage",
    [
        ("flate", "cut"),
        ("flate", "checksum"),
        ("flate", "row"),
        ("dct", "jpeg"),
        ("dct", "empty"),
        ("wrapped", "cut"),
        ("wrapped", "jpeg"),
        ("hex", "jpeg"),
    ],
)
async def test_corrupt_second_scan_image(monkeypatch, tmp_path, encoding, damage):
    engine = local(monkeypatch, tmp_path)
    data = _stream_pdf(encoding, damage)
    result = await engine.recognize(data, file_type="pdf", filename="scan.pdf")
    assert result.error_code == "OCR_INVALID_DOCUMENT"
    assert not result.retryable and not result.text and not result.pages


def test_later_page_flate_is_checked_before_first_render():
    from app.ocr.tesseract_worker import _images

    with pytest.raises(ValueError):
        next(_images("pdf", _stream_pdf("flate", "cut", later=True), 2))


def test_decoder_diagnostics_never_prefix_json(monkeypatch, capsys):
    import io

    from app.ocr import tesseract_worker as worker

    def noisy(*args):
        print("bad page")
        raise ValueError

    monkeypatch.setattr(worker, "read_document", noisy)
    monkeypatch.setattr(worker.sys, "argv", ["worker", "fake", "pdf", "{}"])
    monkeypatch.setattr(worker.sys, "stdin", io.TextIOWrapper(io.BytesIO(b"pdf")))
    monkeypatch.setattr("resource.setrlimit", lambda *args: None)
    monkeypatch.setattr(worker.signal, "signal", lambda *args: None)
    worker.main()
    output = capsys.readouterr()
    assert json.loads(output.out) == {"error": "OCR_INVALID_DOCUMENT"}
    assert "bad page" in output.err


@pytest.mark.parametrize("keep", [True, False])
def test_pdf_inflate_bounds_and_integrity(keep):
    import zlib

    from app.ocr.tesseract_worker import _inflate

    plain = b"scan" * 300_000
    compressed = zlib.compress(plain)
    expected = plain if keep else b""
    assert _inflate(compressed, len(plain), keep=keep) == expected
    with pytest.raises(ValueError, match="oversized"):
        _inflate(compressed, len(plain) - 1, keep=keep)
    for malformed in (compressed[:-1], compressed + compressed, b"not zlib"):
        with pytest.raises(ValueError):
            _inflate(malformed, len(plain), keep=keep)


def test_empty_image_stream_and_decoder_warning_isolation(monkeypatch):
    import pymupdf

    from app.ocr import tesseract_worker as worker

    with pytest.raises(ValueError, match="empty PDF image"):
        next(worker._images("pdf", _stream_pdf("dct", "empty"), 1))
    sample = _stream_pdf("dct", None)
    render = worker.render

    def noisy(page, pdf):
        image = render(page, pdf)
        pymupdf.mupdf.fz_warn("truncated scan")
        return image

    with monkeypatch.context() as patch:
        patch.setattr(worker, "render", noisy)
        with pytest.raises(ValueError, match="PDF decoder warning"):
            next(worker._images("pdf", sample, 1))
    pymupdf.mupdf.fz_warn("previous document")
    assert next(worker._images("pdf", sample, 1)).startswith(b"\x89PNG")


@pytest.mark.parametrize("phase", ["__enter__", "communicate"])
def test_group_termination_reaps_engine_even_during_startup(phase):
    import subprocess
    import sys
    from pathlib import Path

    from app.ocr import tesseract_worker as worker

    if sys.platform != "linux":
        pytest.skip("Linux process groups")
    # Deliver a real group signal at the launch boundary, even when the
    # engine becomes runnable before Popen's context manager is active.
    probe = """
import os, runpy, signal, subprocess, sys

terminate = runpy.run_path(sys.argv[1])["_terminate"]
signal.signal(signal.SIGTERM, terminate)
assert os.getpgrp() == os.getpid()
children = []

def interrupt(child, *args, **kwargs):
    children.append(child)
    os.killpg(os.getpgrp(), signal.SIGTERM)
    raise AssertionError("expected SIGTERM")

setattr(subprocess.Popen, sys.argv[2], interrupt)
try:
    subprocess.run(["/bin/sleep", "60"], check=True, input=b"image")
except SystemExit as exc:
    assert exc.code == 128 + signal.SIGTERM
else:
    raise AssertionError("worker did not stop")

child, = children
try:
    os.waitpid(child.pid, os.WNOHANG)
except ChildProcessError:
    pass
else:
    child.wait()
    raise AssertionError("worker left its child for PID 1")
"""
    subprocess.run(
        [sys.executable, "-I", "-c", probe, str(Path(worker.__file__)), phase],
        start_new_session=True,
        check=True,
        timeout=5,
    )


@pytest.mark.parametrize(
    "line,allowed",
    [
        ("海政办 (2026) 175", False),
        ("甲发〔2023〕第２９８", False),
        ("乙函【２０２２】 12 3号", False),
        ("甲办〔2020〕12号、乙发〔2023〕10。", False),
        ("依据丙发〔2026〕第17，另行办理", False),
        ("甲发 [2019] 1 7", False),
        ("海政办 (2026) 17号", True),
        ("海政办〔2026〕第017号", True),
        ("甲发【２０２２】 １２３ 号", True),
        ("预算（2026）15000元", True),
        ("截止日期 2026年12月23日", True),
        ("统计表（2026）", True),
        ("REPORT (2026) 175", True),
    ],
)
async def test_ocr_reference_never_guesses_serial(monkeypatch, tmp_path, line, allowed):
    from types import SimpleNamespace

    from app.ocr import tesseract_worker as worker

    provider = local(monkeypatch, tmp_path)
    monkeypatch.setattr(worker, "_images", lambda *_: [b"png"])
    sample = tsv([(line, 99)])
    monkeypatch.setattr(worker.subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout=sample))
    payload = worker.read_document("fake", "png", OcrSettings().model_dump(), b"img")
    assert payload["pages"] == ([line] if allowed else [""])
    monkeypatch.setattr(provider, "_run", AsyncMock(return_value=json.dumps(payload).encode()))
    result = await provider.recognize(b"img", file_type="png", filename="")
    assert result.text == (line if allowed else "")
    assert result.status == ("success" if allowed else "failed")
    assert result.error_code == (None if allowed else "OCR_AMBIGUOUS_REFERENCE")
    assert not result.retryable


async def test_ocr_reference_isolates_whole_page_not_only_bad_line(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from app.ocr import tesseract_worker as worker

    provider = local(monkeypatch, tmp_path)
    scans = iter(
        [
            tsv([("前页", 99)]),
            tsv([("有效期五年", 99)], [("函〔2026〕175", 99)]),
            tsv([("后页", 99)]),
        ]
    )
    monkeypatch.setattr(worker, "_images", lambda *_: [b"a", b"b", b"c"])
    monkeypatch.setattr(
        worker.subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout=next(scans))
    )
    payload = worker.read_document("fake", "pdf", OcrSettings().model_dump(), b"img")
    assert payload["pages"] == ["前页", "", "后页"]
    monkeypatch.setattr(provider, "_run", AsyncMock(return_value=json.dumps(payload).encode()))
    result = await provider.recognize(b"img", file_type="pdf", filename="")
    assert result.status == "partial" and result.text == "前页\f\f后页"
    assert result.error_code == "OCR_AMBIGUOUS_REFERENCE" and not result.retryable


@pytest.mark.parametrize(
    "opening,matched", [("〔﹝", "〕﹞"), ("[［", "]］"), ("【", "】"), ("（(", "）)")]
)
def test_reference_bracket_families(opening, matched):
    from app.ocr.tesseract_worker import _ambiguous_reference

    for left in opening:
        for right in "〕﹞]］】）)":
            reference = f"甲发 {left} ２０２６ {right} 第 １７"
            assert _ambiguous_reference(reference)
            assert _ambiguous_reference(reference + " 号") == (right not in matched)


@pytest.mark.parametrize(
    "line",
    ["海政办【2026] 17号", "依据甲发〔2025〕12号、乙发（2026】第７号执行。"],
)
async def test_mismatched_reference_quarantines_its_page(monkeypatch, tmp_path, line):
    from types import SimpleNamespace

    from app.ocr import tesseract_worker as worker

    provider = local(monkeypatch, tmp_path)
    scans = iter([tsv([("预算（2026】15000元", 99)]), tsv([("收费标准", 99)], [(line, 99)])])
    monkeypatch.setattr(worker, "_images", lambda *_: [b"a", b"b"])
    monkeypatch.setattr(
        worker.subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout=next(scans))
    )
    payload = worker.read_document("fake", "pdf", OcrSettings().model_dump(), b"img")
    assert payload["pages"] == ["预算（2026】15000元", ""]
    monkeypatch.setattr(provider, "_run", AsyncMock(return_value=json.dumps(payload).encode()))
    result = await provider.recognize(b"img", file_type="pdf", filename="")
    assert result.status == "partial" and result.pages == ("预算（2026】15000元", "")
    assert result.error_code == "OCR_AMBIGUOUS_REFERENCE" and not result.retryable
