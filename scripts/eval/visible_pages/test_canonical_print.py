"""Synthetic controls for the opt-in, non-black or monospaced trial."""

from dataclasses import replace
from itertools import product

import pymupdf as pdf
import pytest
from physical import decide, inspect

NEW = "6410"
OLD = "3270"
LABEL = "SECOND PROGRAM AMOUNT "
TEXT = LABEL + NEW
DARK = (0.125, 0.18, 0.2)
TICKET = b"canonical print synthetic trial"


def fixture(face="cour", color=None, size=14, rotation=0, fault=None, text=TEXT):
    with pdf.open() as doc:
        p = doc.new_page(width=780, height=200)
        p.insert_text((12, 90), text, fontname=face, fontsize=size, color=color)
        p.set_rotation(rotation)
        if fault == "duplicate":
            p.insert_text((12, 90), text, fontname=face, fontsize=size, color=color)
        if fault in ("white", "transparent", "extra"):
            p.insert_text(
                (12, 150),
                LABEL + OLD,
                fontname=face,
                fontsize=size,
                color=(1, 1, 1) if fault == "white" else color,
                fill_opacity=0 if fault == "transparent" else 1,
            )
        if fault == "commands":
            doc.update_stream(p.get_contents()[0], p.read_contents() + b" q Q ")
        if fault == "font":
            doc.xref_set_key(p.get_fonts()[0][0], "Other", "/Unused")
        if fault == "resource":
            rid = int(doc.xref_get_key(p.xref, "Resources")[1].split()[0])
            doc.xref_set_key(rid, "Extra", "/Unused")
        if fault == "page":
            doc.xref_set_key(p.xref, "Other", "/Unused")
        if fault == "image":
            pix = pdf.Pixmap(pdf.csRGB, pdf.IRect(0, 0, 25, 25), False)
            pix.clear_with(255)
            p.insert_image(pdf.Rect(25, 10, 50, 35), pixmap=pix)
        if fault == "annotation":
            p.add_text_annot((12, 100), OLD)
        if fault == "line":
            p.draw_line((0, 100), (400, 100))
        a = doc.new_page(width=500, height=200)
        a.insert_text(
            (20, 90), "OTHER TRANSPORT ASSISTANCE TERMS AND CONDITIONS", fontsize=12
        )
        if fault == "sibling":
            a.insert_text((20, 160), LABEL + OLD, color=(1, 1, 1))
        return doc.tobytes()


def projected(raw):
    return inspect(raw, 2, ticket=TICKET, canonical=True)


@pytest.mark.parametrize(
    "rotation,face,color",
    list(product((0, 90, 180, 270), ("cour", "helv"), (DARK, (0.06, 0.13, 0.21)))),
)
def test_new_standard_controls(rotation, face, color):
    raw = fixture(face, color, rotation=rotation)
    previous = inspect(raw, 2, ticket=TICKET)
    assert previous.report.pages[0].state == "unread"
    record = projected(raw)
    assert record.report.pages[0].text == TEXT
    assert record.report.version != previous.report.version
    answer = decide(record, 1, len(LABEL), NEW)
    assert answer.visible.citation.text == NEW
    assert answer.audit.status == "complete" and not answer.release_authorized
    assert not decide(
        replace(record, trust=previous.trust), 1, len(LABEL), NEW
    ).visible.citation


@pytest.mark.parametrize(
    "size,allowed", [(6, False), (9.98, False), (10, True), (48, True), (48.1, False)]
)
def test_size(size, allowed):
    record = projected(fixture(size=size))
    assert (record.report.pages[0].state == "native") == allowed


@pytest.mark.parametrize(
    "color,allowed",
    [
        ((0.34,) * 3, True),
        ((0.36,) * 3, False),
        ((0.65,) * 3, False),
        ((1,) * 3, False),
    ],
)
def test_contrast(color, allowed):
    record = projected(fixture(color=color))
    assert (record.report.pages[0].state == "native") == allowed


@pytest.mark.parametrize(
    "fault",
    [
        "commands",
        "font",
        "resource",
        "page",
        "duplicate",
        "white",
        "transparent",
        "extra",
        "image",
        "annotation",
        "line",
    ],
)
@pytest.mark.parametrize("face", ["helv", "cour"])
def test_foreign_metadata_or_mark_never_in_slot(fault, face):
    raw = fixture(face, DARK, fault=fault)
    record = projected(raw)
    slot = record.report.pages[0]
    assert slot.state == "unread" and slot.text == ""
    assert not decide(record, 1, len(LABEL), NEW).visible.citation
    assert not decide(record, 1, len(LABEL), OLD).visible.citation
    if fault in ("commands", "font", "resource", "page", "white", "transparent"):
        assert record.pixels == projected(fixture(face, DARK)).pixels


def test_partial_keeps_page_boundary():
    with pytest.raises(ValueError, match="verified density"):
        projected(fixture(fault="sibling"))
    record = projected(
        fixture(fault="sibling", text=TEXT + " FOR ACCOUNTING YEAR 2025")
    )
    answer = decide(record, 1, len(LABEL), NEW)
    assert answer.audit.status == "partial" and answer.audit.decision == "excerpt"
    assert answer.visible.missing == (2,)
    assert answer.visible.citation.text == NEW and "第2页未核实" in answer.visible.text
    assert not decide(record, 1, len(LABEL), NEW, intent="amount").visible.citation
    assert not decide(record, 2, len(LABEL), OLD).visible.citation
    assert not record.report.pages[1].text


@pytest.mark.parametrize("flag", [None, 1, 0, "false", True.__class__])
def test_invalid_flag_never_enables_print(flag):
    with pytest.raises(ValueError, match="canonical"):
        inspect(fixture(), 2, ticket=TICKET, canonical=flag)


@pytest.mark.parametrize("color", [(0.7, 0.55, 0.14), (0.0, 0.15, 0.2, 0.7), (0.23,)])
def test_bright_or_non_rgb_is_never_projected(color):
    record = projected(fixture(color=color))
    assert not record.report.pages[0].text
    assert not decide(record, 1, len(LABEL), NEW).visible.citation


@pytest.mark.parametrize("fault", ["extra-stream", "long", "prefixed", "layer"])
def test_render_identical_is_not_enough(fault):
    raw = fixture()
    with pdf.open(stream=raw) as doc:
        page = doc[0]
        if fault == "extra-stream":
            ref = doc.get_new_xref()
            doc.update_object(ref, "<<>>")
            doc.update_stream(ref, b" q Q ")
            doc.xref_set_key(
                page.xref, "Contents", f"[{page.get_contents()[0]} 0 R {ref} 0 R]"
            )
        elif fault == "long":
            doc.update_stream(
                page.get_contents()[0], page.read_contents() + b" " * 16500
            )
        elif fault == "layer":
            doc.update_stream(
                page.get_contents()[0], b"/Span BMC " + page.read_contents() + b" EMC"
            )
        else:
            doc.update_stream(
                page.get_contents()[0], b"% alternate\n" + page.read_contents()
            )
        variant = doc.tobytes()
    projected_variant = projected(variant)
    assert projected_variant.pixels == projected(raw).pixels
    assert not projected_variant.report.pages[0].text


def test_every_render_is_budgeted(monkeypatch):
    import physical

    original = physical.snapshot
    seen = []

    def note(page, dpi):
        seen.append(dpi)
        return original(page, dpi)

    monkeypatch.setattr(physical, "snapshot", note)
    assert projected(fixture()).report.pages[0].text == TEXT
    assert seen == list(physical.SCALES) * 4
