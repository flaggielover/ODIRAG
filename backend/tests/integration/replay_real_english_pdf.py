"""Local Tesseract exercise. English synthetic pages only, no formal score."""

from __future__ import annotations

import json
import time

import pymupdf
import pytest
from sqlalchemy import select

from app.models import Chunk
from app.ocr.local import LocalOcrProvider, OcrSettings
from tests.integration import test_attachment_evidence as fixture
from tests.integration.replay_ocr_pages import _parse, _unbound
from tests.integration.test_attachment_snapshot import _rebuild


def render(path, pages, native):
    with pymupdf.open() as doc:
        for i, text in enumerate(pages, 1):
            page = doc.new_page(width=540, height=300)
            if i in native:
                page.insert_text((20, 90), text, fontsize=14)
            else:
                with pymupdf.open() as temp:
                    p = temp.new_page(width=540, height=300)
                    if text:
                        p.insert_text((20, 90), text, fontsize=19)
                    page.insert_image(page.rect, pixmap=p.get_pixmap(dpi=200))
        doc.save(path)
    with pymupdf.open(path) as doc:
        assert len(doc) == len(pages)
        for i, p in enumerate(doc, 1):
            assert p.get_text().strip() == (pages[i - 1] if i in native else "")
            assert len(p.get_images()) == int(i not in native)


class Observed(LocalOcrProvider):
    result = None
    duration_ms = None

    async def recognize(self, content, **kwargs):
        assert self.expected == content and self.result is None
        start = time.perf_counter()
        self.result = await super().recognize(content, **kwargs)
        self.duration_ms = round(1000 * (time.perf_counter() - start), 3)
        return self.result


@pytest.mark.parametrize("target", ["ODIRAG RESEARCH REPORT", "ANNUAL RESEARCH REPORT"])
@pytest.mark.parametrize("position", [1, 2, 3])
@pytest.mark.parametrize("mode", ["scan", "mixed", "empty_scan", "empty_mixed"])
async def test_real_engine(
    app, client, auth_headers, tmp_path, monkeypatch, target, position, mode
):
    monkeypatch.setattr(fixture, "QUERY", target)
    pages = ["ALPHA SCHEDULE", "OMEGA SCHEDULE"]
    native = []
    if "mixed" in mode:
        native = [1 if position != 1 else 2]
        pages[0] = "PUBLIC TRANSPORT PLAN FOR THE NORTHERN DISTRICT"
    if "empty" in mode:
        pages[1] = ""
    pages.insert(position - 1, target)
    path = tmp_path / "proof.pdf"
    render(path, pages, native)
    doc, aid = await fixture._seed(app, client, auth_headers)
    provider = Observed(OcrSettings(provider="local", languages="eng", min_confidence=0.85))
    provider.expected = path.read_bytes()
    status, ocr, count = await _parse(app, aid, path, provider)
    before = await fixture._request(client, auth_headers, "chat")
    await _rebuild(client, auth_headers, doc)
    async with app.state.database.session_factory() as session:
        records = (
            await session.execute(
                select(Chunk.page_number, Chunk.content)
                .where(Chunk.attachment_id == aid)
                .order_by(Chunk.page_number)
            )
        ).all()
    debug = await fixture._request(client, auth_headers, mode="hybrid_rerank")
    answer = await fixture._request(client, auth_headers, "chat")
    channels = [
        sorted(h["metadata"]["page_number"] for h in debug[k] if h["metadata"].get("attachment_id"))
        for k in ("bm25_results", "vector_results")
    ]
    citations = answer["citations"]
    wrong = _unbound(pages, citations)
    target_cites = [c["page"] for c in citations if c["quote"] == target]
    result = provider.result
    row = dict(
        source=pages,
        mode=mode,
        position=position,
        native=native,
        engine=provider.version,
        ms=provider.duration_ms,
        slots=result.pages if result else None,
        confidence=result.page_confidences if result else None,
        error=result.error_code if result else None,
        parse=status,
        ocr=ocr,
        count=count,
        prior_blocked=before["refusal"] and not before["citations"],
        chunks=[list(r) for r in records],
        channels=channels,
        refused=answer["refusal"],
        cited=[c["page"] for c in citations],
        target_cites=target_cites,
        unbound=wrong,
    )
    print("LOCAL_PAGE", json.dumps(row, sort_keys=True))
    assert row["prior_blocked"] and target not in before["answer"]
    assert result is not None and not wrong
    if "empty" in mode or result.status != "success":
        assert status in {"failed", "partial"} and not records and not any(channels)
        assert not citations and answer["refusal"] and target not in answer["answer"]
        assert "empty" in mode and result.error_code == "OCR_EMPTY_PAGE"
        assert result.status == status == "partial"
        return
    assert status == "parsed" and count == 3 and list(records) == list(enumerate(pages, 1))
    assert all(position in channel for channel in channels)
    assert not answer["refusal"] and target_cites == [position]
