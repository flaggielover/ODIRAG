"""Explicit red/green OCR fault replay. See docs/v2/OCR_PAGE_REPLAY.md."""

from dataclasses import dataclass

import pymupdf
import pytest
from sqlalchemy import select, update

from app.models import Attachment, Chunk
from app.ocr import OcrResult
from app.repositories.documents import DocumentRepository
from app.services.parsing import ParsingService
from tests.integration.test_attachment_evidence import QUERY, _change, _request, _seed
from tests.integration.test_attachment_snapshot import _rebuild

LEFT = "ALPHA SCHEDULE"
RIGHT = "OMEGA SCHEDULE"
COVER = "PUBLIC TRANSPORT PLAN AND TIMETABLE FOR THE NORTHERN DISTRICT"
ALL_SCAN = (QUERY, LEFT)
CENTER = (LEFT, QUERY, RIGHT)
MIXED = (COVER, QUERY, RIGHT)
LEAF = (QUERY, COVER)


@dataclass(frozen=True)
class Case:
    # Each item is an independently authored physical page; no slot is inferred
    # from the provider output. Native page numbers use the PDF's 1-based order.
    source: tuple[str, ...]
    slots: tuple[str, ...]
    cite: int | None = None
    native: tuple[int, ...] = ()
    status: str = "success"
    text: str | None = None
    overlay: bool = False


CASES = {
    "correct-first": Case(ALL_SCAN, ALL_SCAN, 1),
    "correct-last": Case(ALL_SCAN[::-1], ALL_SCAN[::-1], 2),
    "correct-middle": Case(CENTER, CENTER, 2),
    "valid-repetition": Case((LEFT, QUERY, LEFT), (LEFT, QUERY, LEFT), 2),
    "explicit-partial": Case(ALL_SCAN, ALL_SCAN, status="partial"),
    "empty-first": Case(ALL_SCAN[::-1], ("", QUERY)),
    "empty-middle": Case((LEFT, RIGHT, QUERY), (LEFT, "", QUERY)),
    "empty-last": Case(ALL_SCAN, (QUERY, "")),
    "lost": Case(ALL_SCAN, (QUERY,)),
    "extra": Case(ALL_SCAN, (*ALL_SCAN, RIGHT)),
    "missing-all": Case(ALL_SCAN, (), text=QUERY),
    "disagree": Case(ALL_SCAN, ALL_SCAN, text=f"{RIGHT}\f{LEFT}"),
    "swapped": Case(ALL_SCAN[::-1], ALL_SCAN),
    "shifted": Case(CENTER, (QUERY, RIGHT, LEFT)),
    "duplicate": Case(CENTER, (QUERY, QUERY, RIGHT)),
    "nonempty-replacement": Case(CENTER, (LEFT, QUERY, "UNRELATED CONTENT")),
    # Native / scan / native, matching the page layout of #64 invalid-* rows.
    "mixed-control": Case((QUERY, LEFT, RIGHT), (QUERY, LEFT, RIGHT), 1, native=(1, 3)),
    "mixed-lost": Case((QUERY, LEFT, RIGHT), (QUERY, RIGHT), native=(1, 3)),
    "mixed-extra": Case((QUERY, LEFT, RIGHT), (QUERY, LEFT, RIGHT, "OTHER"), native=(1, 3)),
    "mixed-swapped": Case((QUERY, LEFT, RIGHT), (LEFT, QUERY, RIGHT), native=(1, 3)),
    "mixed-disagree": Case(
        (QUERY, LEFT, RIGHT),
        (QUERY, LEFT, RIGHT),
        native=(1, 3),
        text="OTHER\fALPHA SCHEDULE\fOMEGA SCHEDULE",
    ),
    "sparse-mixed": Case(CENTER, CENTER, 2, native=(1, 3)),
    "dense-mixed": Case(MIXED, MIXED, 2, native=(1, 3)),
    "native-stale": Case((QUERY, COVER, RIGHT), (QUERY, COVER, ""), native=(1, 2)),
    "scan-first": Case((LEFT, COVER, QUERY), ("", COVER, QUERY), native=(2, 3)),
    "dense-overlay": Case((QUERY, COVER + "\n" + RIGHT), (QUERY, ""), native=(1, 2), overlay=True),
    "dense-incomplete": Case(LEAF, (QUERY, ""), native=(1,), status="partial"),
}


def _write_pdf(path, case):
    # Rasterize the literal text for scan pages. The provider is a stub and
    # receives the PDF bytes but never the labels for any physical page.
    with pymupdf.open() as pdf:
        for page_number, label in enumerate(case.source, 1):
            page = pdf.new_page()
            if page_number in case.native:
                if not case.overlay or page_number != 2:
                    page.insert_text((35, 90), label)
                    continue
                heading, label = label.split("\n")
                page.insert_text((35, 90), heading)
            with pymupdf.open() as buffer:
                scan = buffer.new_page()
                scan.insert_text((35, 90), label)
                assert scan.get_text().strip() == label
                box = pymupdf.Rect(0, 200, 400, 800) if case.overlay else page.rect
                page.insert_image(box, pixmap=scan.get_pixmap())
        pdf.save(path)
    with pymupdf.open(path) as check:
        assert len(check) == len(case.source)
        for n, page in enumerate(check, 1):
            if n in case.native:
                assert page.get_text().strip() == case.source[n - 1].split("\n")[0]
                if case.overlay and n == 2:
                    assert len(page.get_images()) == 1
            else:
                assert not page.get_text().strip() and len(page.get_images()) == 1


class Provider:
    name = "synthetic"
    version = "probe-1"

    def __init__(self, path, case):
        self.expected = path.read_bytes()
        self.calls = 0
        text = case.text if case.text is not None else "\f".join(case.slots)
        self.response = OcrResult(text, case.slots, case.status)

    async def recognize(self, content, **kwargs):
        self.calls += 1
        assert content == self.expected
        return self.response


async def _parse(app, aid, path, provider):
    await _change(
        app,
        update(Attachment)
        .where(Attachment.id == aid)
        .values(local_path=str(path), mime_type="application/pdf"),
    )
    async with app.state.database.session_factory() as session:
        parser = ParsingService(DocumentRepository(session), ocr_provider=provider)
        try:
            await parser.parse_attachment(aid, force=True)
        except ValueError as exc:
            if str(exc) != "attachment OCR failed":
                raise
        item = await session.get(Attachment, aid)
        return item.parse_status, item.ocr_status, item.page_count


def _unbound(source, citations):
    """Compare each recorded quote to the fixture's physical page, never to OCR output."""
    return [
        item["page"]
        for item in citations
        if type(item["page"]) is not int
        or not 1 <= item["page"] <= len(source)
        or item["quote"] not in source[item["page"] - 1].split("\n")
    ]


async def _observe(app, client, auth_headers, tmp_path, name):
    case = CASES[name]
    path = tmp_path / "proof.pdf"
    _write_pdf(path, case)
    doc, aid = await _seed(app, client, auth_headers)
    provider = Provider(path, case)
    parse, ocr, pages = await _parse(app, aid, path, provider)
    before = await _request(client, auth_headers, "chat")
    await _rebuild(client, auth_headers, doc)
    async with app.state.database.session_factory() as session:
        rows = (
            await session.execute(
                select(Chunk.page_number, Chunk.content)
                .where(Chunk.attachment_id == aid)
                .order_by(Chunk.page_number)
            )
        ).all()
    debug = await _request(client, auth_headers, mode="hybrid_rerank")
    answer = await _request(client, auth_headers, "chat")
    cited = [c["page"] for c in answer["citations"]]
    channels = [
        sorted(
            h["metadata"]["page_number"] for h in debug[key] if h["metadata"].get("attachment_id")
        )
        for key in ("bm25_results", "vector_results")
    ]
    print(
        "PAGE",
        name,
        provider.calls,
        parse,
        ocr,
        pages,
        [n for n, _ in rows],
        channels,
        answer["refusal"],
        cited,
        [c["page"] for c in answer["citations"] if c["quote"] == QUERY],
        _unbound(case.source, answer["citations"]),
    )
    assert before["refusal"] and not before["citations"] and QUERY not in before["answer"]
    return case, parse, pages, rows, channels, answer, cited


@pytest.mark.parametrize(
    "name",
    [
        pytest.param(name, id=("sole-" if case.cite else "isolate-") + name)
        for name, case in CASES.items()
    ],
)
async def test_physical_pages_and_citations(app, client, auth_headers, tmp_path, name):
    """Retain the first probe including its stronger sole-citation expectation."""
    case, parse, pages, rows, channels, answer, cited = await _observe(
        app, client, auth_headers, tmp_path, name
    )
    if case.cite is None:
        assert answer["refusal"] and not cited and QUERY not in answer["answer"]
        assert not rows and not any(channels)
        assert parse in {"failed", "partial"}
        return
    assert not answer["refusal"] and cited == [case.cite]
    assert parse == "parsed" and pages == len(case.source)
    assert list(rows) == list(enumerate(case.source, 1))
    assert all(case.cite in channel for channel in channels)
    assert answer["citations"][0]["quote"] == case.source[case.cite - 1] == QUERY


@pytest.mark.parametrize("name", [name for name, case in CASES.items() if case.cite is not None])
async def test_all_citations_bound(app, client, auth_headers, tmp_path, name):
    """Each quote must bind, including additional citations in ordinary answers."""
    case, parse, pages, rows, channels, answer, cited = await _observe(
        app, client, auth_headers, tmp_path, name
    )
    assert parse == "parsed" and pages == len(case.source)
    assert list(rows) == list(enumerate(case.source, 1))
    assert all(case.cite in channel for channel in channels)
    assert not answer["refusal"] and cited
    assert not _unbound(case.source, answer["citations"])
    assert [c["page"] for c in answer["citations"] if c["quote"] == QUERY] == [case.cite]
