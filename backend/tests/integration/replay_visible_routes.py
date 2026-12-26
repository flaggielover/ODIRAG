"""Explicit synthetic experiment. No service integration or release decision."""

import json
from dataclasses import replace
from hashlib import sha256
from time import perf_counter

import pymupdf
import pytest
from sqlalchemy import select, update

from app.models import Attachment, Chunk
from app.ocr.local import OcrSettings
from app.parsers.pdf import PdfParser
from app.repositories.documents import DocumentRepository
from app.services.parsing import ParsingService
from tests.integration import test_attachment_evidence as fixture
from tests.integration.replay_ocr_pages import _parse
from tests.integration.replay_real_english_pdf import Observed, render
from tests.integration.replay_visible_fields import create, numbers
from tests.integration.test_attachment_snapshot import _rebuild
from tests.unit.test_pdf_decoration import SEAL, signed_pdf

ROUTES = ("current", "surface", "all")
FORMATS = (
    "native",
    "scan",
    "header",
    "aligned",
    "stale",
    "overlay",
    "ghost",
    "transparent",
    "white",
)
FIELDS = (("AMOUNT", "5800", "3800"), ("DEADLINE", "2025-08-16", "2024-06-15"))


def source(path, mode, visible, old):
    extra = mode in ("overlay", "ghost", "transparent", "white")
    create(path, "native" if extra else mode, visible, old)
    with pymupdf.open(path) as pdf:
        page = pdf[1]
        expected = page.get_pixmap(dpi=200).samples
        if extra:
            if mode == "overlay":
                page.insert_text((20, 220), old, fontsize=14)
                page.draw_rect((10, 190, 520, 240), color=None, fill=(1, 1, 1))
            else:
                options = {
                    "ghost": dict(render_mode=3),
                    "transparent": dict(fill_opacity=0),
                    "white": dict(color=(1, 1, 1)),
                }
                page.insert_text((20, 220), old, fontsize=14, **options[mode])
        pdf.xref_set_key(-1, "ID", "null")
        raw = pdf.tobytes(no_new_id=True)
    path.write_bytes(raw)
    with pymupdf.open(path) as pdf:
        page = pdf[1]
        bitmap = page.get_pixmap(dpi=200).samples
        assert expected == bitmap
        if extra:
            assert old in page.get_text() and visible in page.get_text()
    return sha256(bitmap).hexdigest()


def signals(raw):
    marks = []
    with pymupdf.open(stream=raw, filetype="pdf") as pdf:
        for page in pdf:
            tags = {op for op, _ in page.get_bboxlog() if op not in ("fill-text", "stroke-text")}
            if any(span["opacity"] != 1 for span in page.get_texttrace()):
                tags.add("opacity")
            if page.first_annot or page.first_widget:
                tags.add("annotation")
            marks.append(sorted(tags))
    return marks


def install(monkeypatch, route, observed):
    original = PdfParser.parse

    def parse(self, content, *, filename=None):
        artifact = original(self, content, filename=filename)
        marks = signals(content)
        needed = artifact.requires_ocr or route == "all" or (route == "surface" and any(marks))
        observed.append((sha256(content).hexdigest(), marks, artifact.requires_ocr, needed))
        return replace(artifact, requires_ocr=needed)

    monkeypatch.setattr(PdfParser, "parse", parse)


async def readback(app, client, headers, doc, aid):
    prior = await fixture._request(client, headers, "chat")
    await _rebuild(client, headers, doc)
    async with app.state.database.session_factory() as db:
        attachment = await db.get(Attachment, aid)
        rows = (
            await db.execute(
                select(Chunk.page_number, Chunk.content)
                .where(Chunk.attachment_id == aid)
                .order_by(Chunk.page_number)
            )
        ).all()
        data = dict(
            status=attachment.parse_status,
            ocr=attachment.ocr_status,
            error=attachment.error_code,
            count=attachment.page_count,
        )
    debug = await fixture._request(client, headers, mode="hybrid_rerank")
    answer = await fixture._request(client, headers, "chat")
    hits = [
        [h for h in debug[k] if h["metadata"].get("attachment_id")]
        for k in ("bm25_results", "vector_results")
    ]
    return prior, rows, hits, answer, data


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("kind,value,old", FIELDS)
@pytest.mark.parametrize("mode", FORMATS)
async def test_fields(
    app, client, auth_headers, tmp_path, monkeypatch, mode, kind, value, old, route
):
    label = f"RESEARCH GRANT {kind}"
    monkeypatch.setattr(fixture, "QUERY", label)
    path = tmp_path / "source.pdf"
    pixels = source(path, mode, label + " " + value, label + " " + old)
    observed = []
    install(monkeypatch, route, observed)
    doc, aid = await fixture._seed(app, client, auth_headers)
    engine = Observed(OcrSettings(provider="local", languages="eng", min_confidence=0.85))
    engine.expected = path.read_bytes()
    start = perf_counter()
    await _parse(app, aid, path, engine)
    duration = round((perf_counter() - start) * 1000, 3)
    prior, rows, hits, answer, data = await readback(app, client, auth_headers, doc, aid)
    assert len(observed) == 1
    digest, marks, baseline, requested = observed[0]
    assert digest == sha256(engine.expected).hexdigest()
    assert requested == (engine.result is not None)
    citations = answer["citations"]
    target = numbers(" ".join(text for page, text in rows if page == 2))
    hit_pages = [[h["metadata"]["page_number"] for h in group] for group in hits]
    cited = [c["page"] for c in citations if value in c["quote"]]
    stale = dict(
        index=any(old in text for _, text in rows),
        retrieved=any(old in h["content"] for group in hits for h in group),
        answer=old in answer["answer"],
        quote=any(old in c["quote"] for c in citations),
    )
    row = dict(
        **data,
        mode=mode,
        route=route,
        kind=kind,
        digest=digest,
        pixels=pixels,
        marks=marks,
        baseline=baseline,
        requested=requested,
        latency=duration,
        prior_blocked=prior["refusal"] and not prior["citations"],
        fields=target,
        hits=hit_pages,
        refused=answer["refusal"],
        cited=cited,
        quotes=len(citations),
        answered=value in answer["answer"],
        stale=stale,
    )
    print("SURFACE", json.dumps(row, sort_keys=True), flush=True)
    assert row["prior_blocked"] and not any(stale.values())
    if row["status"] != "parsed":
        assert not rows and not any(hits) and answer["refusal"] and not citations
    assert row["status"] == "parsed" and row["count"] == 3 and target == numbers(value)
    assert all(2 in group for group in hit_pages)
    assert not answer["refusal"] and row["answered"] and cited == [2] and len(citations) == 1


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("mode", ["scan", "header", "stale", "ghost", "white", "blank_image"])
async def test_isolation(app, client, auth_headers, tmp_path, monkeypatch, mode, route):
    label = "RESEARCH GRANT AMOUNT"
    monkeypatch.setattr(fixture, "QUERY", label)
    path = tmp_path / "source.pdf"
    observed = []
    install(monkeypatch, route, observed)
    doc, aid = await fixture._seed(app, client, auth_headers)
    if mode == "blank_image":
        render(path, ["PUBLIC TRANSPORT PLAN FOR THE NORTHERN DISTRICT", label + " 5800", ""], [1])
        engine = Observed(OcrSettings(provider="local", languages="eng", min_confidence=0.85))
        engine.expected = path.read_bytes()
        await _parse(app, aid, path, engine)
        assert engine.result is not None and engine.result.error_code == "OCR_EMPTY_PAGE"
    else:
        source(path, mode, label + " 5800", label + " 3800")
        await fixture._change(
            app,
            update(Attachment)
            .where(Attachment.id == aid)
            .values(local_path=str(path), mime_type="application/pdf"),
        )
        async with app.state.database.session_factory() as session:
            parser = ParsingService(DocumentRepository(session), ocr_provider=None)
            try:
                await parser.parse_attachment(aid, force=True)
            except ValueError as exc:
                assert str(exc) == "attachment requires OCR but no OCR provider is configured"
    prior, rows, hits, answer, data = await readback(app, client, auth_headers, doc, aid)
    assert len(observed) == 1
    isolated = not rows and not any(hits) and answer["refusal"] and not answer["citations"]
    print(
        "UNAVAILABLE",
        json.dumps(
            dict(
                **data,
                mode=mode,
                route=route,
                isolated=isolated,
                requested=observed[0][3],
                prior_blocked=prior["refusal"] and not prior["citations"],
            )
        ),
        flush=True,
    )
    assert prior["refusal"] and not prior["citations"] and isolated
    if mode == "blank_image":
        assert data["status"] == "partial" and data["error"] == "OCR_EMPTY_PAGE"
    else:
        assert data["status"] == "failed" and data["error"] == "OCR_PROVIDER_UNAVAILABLE"


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize(
    "boxes,options",
    [
        ([], {}),
        ([SEAL], {}),
        ([SEAL, SEAL], {}),
        ([(45, 50, 102, 107)], dict(cover=True, label="惠渔补助办法")),
        ([(40, 50, 54, 64)], dict(label="附件")),
    ],
)
def test_historical_signatures(monkeypatch, route, rotation, boxes, options):
    seen = []
    install(monkeypatch, route, seen)
    result = PdfParser().parse(signed_pdf(boxes, rotation=rotation, **options))
    print(
        "SIGNATURE",
        json.dumps(
            dict(
                mode="signature",
                route=route,
                rotation=rotation,
                boxes=boxes,
                prior=seen[0][2],
                requested=result.requires_ocr,
            )
        ),
        flush=True,
    )
    assert not result.requires_ocr and "补助金额为5万元" in result.text
