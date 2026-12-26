"""Compare the stored critical value with the visible page. Synthetic development only."""

import json
import re

import pymupdf
import pytest
from sqlalchemy import select

from app.models import Chunk
from app.ocr.local import OcrSettings
from tests.integration import test_attachment_evidence as fixture
from tests.integration.replay_ocr_pages import _parse
from tests.integration.replay_real_english_pdf import Observed
from tests.integration.test_attachment_snapshot import _rebuild


def create(path, mode, visible, stale):
    with pymupdf.open() as doc:
        for line in (
            "PUBLIC TRANSPORT PLAN FOR THE NORTHERN DISTRICT",
            visible,
            "PUBLIC TRANSPORT PLAN FOR THE SOUTHERN DISTRICT",
        ):
            page = doc.new_page(width=540, height=300)
            if line != visible or mode == "native":
                page.insert_text((20, 140), line, fontsize=14)
                continue
            with pymupdf.open() as tmp:
                original = tmp.new_page(width=540, height=300)
                original.insert_text((20, 140), line, fontsize=19)
                raster = original.get_pixmap(dpi=200)
                page.insert_image(page.rect, pixmap=raster)
            if mode == "header":
                page.insert_text(
                    (20, 40), "RESEARCH GRANT PROGRAM FOR THE NORTHERN DISTRICT", fontsize=12
                )
            if mode in ("aligned", "stale"):
                page.insert_text(
                    (20, 140), line if mode == "aligned" else stale, fontsize=19, render_mode=3
                )
            if mode in ("scan", "aligned", "stale"):
                rendered = page.get_pixmap().samples
        doc.save(path)
    with pymupdf.open(path) as doc:
        page = doc[1]
        if mode in ("scan", "aligned", "stale"):
            assert page.get_pixmap().samples == rendered
            # Suppress the invisible overlay. The rendered pixels must be identical.
            with pymupdf.open() as blank:
                control = blank.new_page(width=540, height=300)
                control.insert_image(control.rect, pixmap=raster)
                assert page.get_pixmap().samples == control.get_pixmap().samples
        if mode == "stale":
            assert page.get_text().strip() == stale and visible not in page.get_text()


def numbers(text):
    return re.findall("[0-9]+", text)


@pytest.mark.parametrize("mode", ["native", "scan", "header", "aligned", "stale"])
@pytest.mark.parametrize(
    "kind,value,old", [("AMOUNT", "5800", "3800"), ("DEADLINE", "2025-08-16", "2024-06-15")]
)
async def test_visible_field(
    app, client, auth_headers, tmp_path, monkeypatch, mode, kind, value, old
):
    label = f"RESEARCH GRANT {kind}"
    monkeypatch.setattr(fixture, "QUERY", label)
    path = tmp_path / "source.pdf"
    create(path, mode, label + " " + value, label + " " + old)
    doc, aid = await fixture._seed(app, client, auth_headers)
    engine = Observed(OcrSettings(provider="local", languages="eng", min_confidence=0.85))
    engine.expected = path.read_bytes()
    status, ocr, count = await _parse(app, aid, path, engine)
    prior = await fixture._request(client, auth_headers, "chat")
    await _rebuild(client, auth_headers, doc)
    async with app.state.database.session_factory() as session:
        stored = (
            await session.execute(
                select(Chunk.page_number, Chunk.content)
                .where(Chunk.attachment_id == aid)
                .order_by(Chunk.page_number)
            )
        ).all()
    debug = await fixture._request(client, auth_headers, mode="hybrid_rerank")
    answer = await fixture._request(client, auth_headers, "chat")
    citations = answer["citations"]
    fields = numbers(" ".join(text for page, text in stored if page == 2))
    hits = [
        [h["metadata"].get("page_number") for h in debug[k] if h["metadata"].get("attachment_id")]
        for k in ("bm25_results", "vector_results")
    ]
    row = dict(
        mode=mode,
        kind=kind,
        visible=value,
        parse=status,
        ocr=ocr,
        count=count,
        called=engine.result is not None,
        fields=fields,
        hits=hits,
        refusal=answer["refusal"],
        cites=[c["page"] for c in citations],
        stale_quote=any(old in c["quote"] for c in citations),
        stale_answer=old in answer["answer"],
        prior_blocked=prior["refusal"] and not prior["citations"],
    )
    print("VISIBLE", json.dumps(row, sort_keys=True))
    assert row["prior_blocked"]
    assert not row["stale_quote"] and not row["stale_answer"]
    if status != "parsed":
        assert not stored and not any(hits) and answer["refusal"] and not citations
        assert mode not in ("native", "aligned")
    else:
        assert count == 3 and fields == numbers(value)
        assert all(c["page"] == 2 for c in citations if numbers(c["quote"]))
