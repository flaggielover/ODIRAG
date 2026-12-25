"""Page coverage at the boundary between native PDF extraction and OCR."""

from hashlib import sha256
from unittest.mock import AsyncMock

import pymupdf
import pytest

from app.models import Attachment
from app.ocr import OcrResult
from app.parsers.pdf import PdfParser
from app.services.parsing import ParsingService


def _pdf(layout: list[str]) -> bytes:
    with pymupdf.open() as doc:
        for i, kind in enumerate(layout):
            page = doc.new_page()
            if kind in ("scan", "numbered", "illustrated"):
                image = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 80, 80), False)
                image.clear_with(170)
                page.insert_image(page.rect, pixmap=image)
            if kind in ("native", "illustrated"):
                page.insert_text((15, 45), f"Public records of transport policy and funding {i}")
                page.insert_text((15, 72), f"Complete application instructions for region {i}")
            if kind == "numbered":
                page.insert_text((25, 35), str(i + 1))
        return doc.tobytes()


@pytest.mark.parametrize("position", [0, 1, 2])
@pytest.mark.parametrize("scan", ["scan", "numbered"])
def test_one_scanned_page_cannot_borrow_its_neighbours_text(position, scan):
    layout = ["native", "native"]
    layout.insert(position, scan)
    artifact = PdfParser().parse(_pdf(layout))
    assert len(artifact.pages) == 3
    assert len(artifact.text) > 3 * 20
    assert artifact.requires_ocr


@pytest.mark.parametrize("other", ["blank", "illustrated", "native"])
def test_non_scan_pages_retain_native_path(other):
    artifact = PdfParser().parse(_pdf(["native", other]))
    assert not artifact.requires_ocr
    assert len(artifact.pages) == 2


def _source(tmp_path, layout):
    path = tmp_path / "notice.pdf"
    data = _pdf(layout)
    path.write_bytes(data)
    item = Attachment(
        id=7,
        file_hash=sha256(data).hexdigest(),
        attachment_name=path.name,
        source_url="https://example.org/notice.pdf",
        local_path=str(path),
    )
    repo = AsyncMock()
    repo.get_attachment.return_value = item
    return item, repo


@pytest.mark.parametrize("count", [0, 1, 3])
@pytest.mark.parametrize("status", ["success", "partial"])
async def test_inconsistent_pdf_page_count_never_publishes_or_caches(tmp_path, count, status):
    item, repo = _source(tmp_path, ["scan", "scan"])
    engine = AsyncMock(name="fixture")
    engine.name, engine.version = "fixture", "1"
    engine.recognize.side_effect = [
        OcrResult("unmapped", ("page",) * count, status),
        OcrResult("one\ftwo", ("one", "two")),
    ]
    service = ParsingService(repo, ocr_provider=engine)
    with pytest.raises(ValueError, match="OCR failed"):
        await service.parse_attachment(7)
    assert item.parse_status == item.ocr_status == "failed"
    assert item.requires_ocr and item.error_code == "OCR_PAGE_COUNT_MISMATCH"
    assert item.parsed_text is None and item.page_count == 2
    assert (await service.parse_attachment(7)).text == "one\ftwo"
    assert (await service.parse_attachment(7)).text == "one\ftwo"
    assert engine.recognize.await_count == 2


async def test_old_native_cache_does_not_hide_scan_when_ocr_is_disabled(tmp_path):
    item, repo = _source(tmp_path, ["native", "scan"])
    item.parser, item.parser_version = "PdfParser", "1"
    item.parsed_text, item.parse_status = "old\f", "parsed"
    with pytest.raises(ValueError, match="requires OCR"):
        await ParsingService(repo).parse_attachment(7)
    assert item.parse_status == "failed" and item.requires_ocr
    assert item.error_code == "OCR_PROVIDER_UNAVAILABLE"
