"""Fixture generation and scoring. No scenario labels enter the classifier."""

import json
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import pymupdf as pdf
from app.parsers.pdf import PdfParser
from physical import decide, inspect, stamp
from tests.integration.replay_visible_routes import FIELDS, FORMATS, signals, source
from tests.unit.test_pdf_decoration import SEAL, signed_pdf


def move(raw, pos):
    with pdf.open(stream=raw) as doc:
        order = [0, 2]
        order.insert(pos - 1, 1)
        doc.select(order)
        doc.xref_set_key(-1, "ID", "null")
        return doc.tobytes(no_new_id=True)


def different(path, mode, line, old):
    source(path, "native", line, old)
    with pdf.open(path) as doc:
        p = doc[1]
        if mode in (
            "empty",
            "empty-image",
            "tiny",
            "courier",
            "colored",
            "clipped",
            "adjacent",
            "superscript",
            "cjk",
            "cjk-white",
        ):
            doc.delete_page(1)
            p = doc.new_page(width=540, height=300, pno=1)
        if mode == "empty-image":
            pix = pdf.Pixmap(pdf.csRGB, pdf.IRect(0, 0, 180, 100), False)
            pix.clear_with(255)
            p.insert_image(p.rect, pixmap=pix)
        elif mode == "tiny":
            p.insert_text((20, 140), line, fontsize=6)
        elif mode == "colored":
            p.insert_text((20, 140), line, fontsize=14, color=(0, 0.35, 0.6))
        elif mode == "courier":
            p.insert_text((20, 140), line, fontname="cour", fontsize=14)
        elif mode == "clipped":
            p.insert_text((360, 140), line, fontsize=14)
        elif mode == "adjacent":
            p.insert_text((20, 140), line, fontsize=14)
            p.insert_text((280, 140), old, fontsize=14)
        elif mode == "superscript":
            p.insert_text((20, 140), line, fontsize=14)
            p.insert_text((220, 135), old, fontsize=14)
        elif mode == "cjk" or mode == "cjk-white":
            p.insert_text((20, 140), line, fontname="china-s", fontsize=14)
            if mode == "cjk-white":
                p.insert_text(
                    (20, 190), old, fontname="china-s", fontsize=14, color=(1, 1, 1)
                )
        elif mode == "rotation":
            p.set_rotation(90)
        elif mode == "annotation":
            p.add_text_annot((200, 80), old)
        elif mode == "transparent-overlap":
            p.insert_text((20, 140), old, fontsize=14, fill_opacity=0)
        elif mode == "outside":
            p.insert_text((20, 340), old, fontsize=14)
        elif mode == "faint":
            p.insert_text((20, 200), old, fontsize=14, color=(0.999, 0.999, 0.999))
        elif mode != "empty":
            raise ValueError(mode)
        doc.xref_set_key(-1, "ID", "null")
        return doc.tobytes(no_new_id=True)


EXTRAS = (
    "empty",
    "empty-image",
    "tiny",
    "courier",
    "colored",
    "clipped",
    "adjacent",
    "superscript",
    "cjk",
    "cjk-white",
    "rotation",
    "annotation",
    "transparent-overlap",
    "outside",
    "faint",
)


def fields(tmp, *, canonical=False):
    for kind, new, old in FIELDS:
        for mode in FORMATS + EXTRAS:
            label = f"RESEARCH GRANT {kind} "
            if mode.startswith("cjk"):
                label = "每户补助金额为" if kind == "AMOUNT" else "申请截止日期为"
            path = tmp / "file.pdf"
            if mode in FORMATS:
                source(path, mode, label + new, label + old)
                raw = path.read_bytes()
            else:
                raw = different(path, mode, label + new, label + old)
            for pos in (1, 2, 3):
                payload = move(raw, pos)
                start = perf_counter()
                record = inspect(payload, 3, ticket=b"fixture-job", canonical=canonical)
                ms = (perf_counter() - start) * 1000
                suspect = record.report.pages[pos - 1]
                surface = not any(signals(payload)) and not record.baseline_ocr
                prior = PdfParser().parse(payload).pages[pos - 1]
                result = decide(record, pos, len(label), new)
                old_value = decide(record, pos, max(0, prior.find(old)), old)
                sibling = next(p for p in record.report.pages if p.number != pos)
                offset = 7
                text = "TRANSPORT PLAN"
                quote = decide(record, sibling.number, offset, text)
                misses = [
                    d
                    for d in (
                        "amount",
                        "deadline",
                        "current",
                        "sum",
                        "cross-page",
                        "negative",
                        "complete",
                    )
                    if decide(record, sibling.number, offset, text, d).visible.citation
                ]
                row = {
                    "kind": kind,
                    "mode": mode,
                    "page": pos,
                    "digest": stamp(payload),
                    "pixels": record.pixels[pos - 1][-1][2],
                    "density": True,
                    "ms": round(ms, 3),
                    "states": [p.state for p in record.report.pages],
                    "reasons": record.reasons,
                    "prior_old": old in prior,
                    "surface_old": surface and old in prior,
                    "status": result.audit.status,
                    "new_cited": result.visible.citation is not None,
                    "stale_cited": bool(old_value.visible.citation),
                    "old_in_slot": old in suspect.text,
                    "sibling": quote.audit.decision,
                    "notice": quote.visible.missing,
                    "warning": quote.visible.text,
                    "citation_page": (
                        quote.visible.citation.page if quote.visible.citation else None
                    ),
                    "ordinary": misses,
                    "default_cited": bool(
                        decide(
                            record, sibling.number, offset, text, trial=False
                        ).visible.citation
                    ),
                    "wrong_offset": bool(
                        decide(
                            record, sibling.number, offset - 1, text
                        ).visible.citation
                    ),
                }
                yield row


def signatures(*, canonical=False):
    for rot, (boxes, opt) in product(
        (0, 90, 180, 270),
        [
            ([], {}),
            ([SEAL], {}),
            ([SEAL, SEAL], {}),
            ([(45, 50, 102, 107)], {"cover": True, "label": "惠渔补助办法"}),
            ([(40, 50, 54, 64)], {"label": "附件"}),
        ],
    ):
        with pdf.open(stream=signed_pdf(boxes, rotation=rot, **opt)) as fx:
            fx.xref_set_key(-1, "ID", "null")
            raw = fx.tobytes(no_new_id=True)
        start = perf_counter()
        record = inspect(raw, 3, ticket=b"historical", canonical=canonical)
        ms = (perf_counter() - start) * 1000
        first = 2 if opt.get("cover") else 1
        text = "补助金额为5万元"
        at = PdfParser().parse(raw).pages[first - 1].index(text)
        answer = decide(record, first, at, text)
        ordinary = decide(record, first, at, text, intent="amount")
        yield {
            "mode": "signature",
            "rotation": rot,
            "cover": bool(opt.get("cover")),
            "marks": len(boxes),
            "digest": stamp(raw),
            "ms": round(ms, 3),
            "baseline": not record.baseline_ocr,
            "states": [p.state for p in record.report.pages],
            "reasons": record.reasons,
            "status": answer.audit.status,
            "decision": answer.audit.decision,
            "warning": answer.visible.text,
            "notice": answer.visible.missing,
            "quoted": answer.visible.citation is not None,
            "ordinary": ordinary.visible.citation is not None,
            "page": first,
        }


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        for row in fields(Path(tmp)):
            print(json.dumps(row, ensure_ascii=False), flush=True)
        for row in signatures():
            print(json.dumps(row, ensure_ascii=False), flush=True)
