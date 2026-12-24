"""A native body does not make the missing scan of an annex indexable."""

from unittest.mock import AsyncMock

import pytest

from app.models import Attachment
from app.ocr import OcrResult
from app.repositories.documents import DocumentRepository
from app.repositories.indexing import IndexRepository
from app.services.parsing import ParsingService
from tests.integration.test_phase_g_data_debt import _document
from tests.unit.test_mixed_pdf import _pdf


async def test_mixed_pdf_requires_all_pages_before_indexing(app, tmp_path):
    path = tmp_path / "notice.pdf"
    path.write_bytes(_pdf(["native", "scan", "native"]))
    async with app.state.database.session_factory() as session:
        doc = await _document(session, "mixed-ocr")
        item = Attachment(
            document_id=doc.id,
            attachment_name=path.name,
            source_url="https://example.gov/notice.pdf",
            local_path=str(path),
            mime_type="application/pdf",
            download_status="completed",
        )
        session.add(item)
        await session.commit()
        repo = DocumentRepository(session)
        index = IndexRepository(session)
        with pytest.raises(ValueError, match="requires OCR"):
            await ParsingService(repo).parse_attachment(item.id)
        assert item.error_code == "OCR_PROVIDER_UNAVAILABLE"
        assert await index.list_indexable_attachments(doc.id) == []

        engine = AsyncMock()
        engine.name, engine.version = "fixture", "v1"
        engine.recognize.side_effect = [
            OcrResult("a\fc", ("a", "c")),
            OcrResult("a\f\fc", ("a", "", "c"), "partial", error_code="OCR_LOW_CONFIDENCE"),
            OcrResult("a\fb\fc", ("a", "b", "c")),
        ]
        parser = ParsingService(repo, ocr_provider=engine)
        with pytest.raises(ValueError, match="OCR failed"):
            await parser.parse_attachment(item.id)
        assert item.error_code == "OCR_PAGE_COUNT_MISMATCH"
        assert await index.list_indexable_attachments(doc.id) == []

        partial = await parser.parse_attachment(item.id)
        assert partial.metadata["ocr_missing_pages"] == [2]
        assert item.parsed_text == "a\f\fc"
        assert await index.list_indexable_attachments(doc.id) == []

        for force in (True, False):
            assert (await parser.parse_attachment(item.id, force=force)).text == "a\fb\fc"
            assert await index.list_indexable_attachments(doc.id) == [item]
        assert engine.recognize.await_count == 3
