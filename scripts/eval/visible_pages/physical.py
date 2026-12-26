"""Synthetic-only experiments with a frozen, offline decision API."""

import re
from dataclasses import dataclass
from hashlib import sha256
from math import ceil

import canonical_print as ink
import ocr_excerpt_trial as contract
import pymupdf as pdf
from app.ocr.tesseract_worker import MAX_PIXELS, _check_pdf
from app.parsers.pdf import PdfParser

FONTS = {"Heiti": "china-s", "Helvetica": "helv"}
ALLOWED = re.compile(r"[ -~一-鿿，。；、：《》！？（）]+")
SCALES = (145, 200)
TRIAL_VERSION = "projection-3"


@dataclass(frozen=True)
class Record:
    source: contract.Source
    report: contract.Report
    trust: contract.Trust
    reasons: tuple
    pixels: tuple
    baseline_ocr: bool


def stamp(data):
    return sha256(data).hexdigest()


def snapshot(page, dpi):
    pix = page.get_pixmap(dpi=dpi, alpha=False)
    if pix.width * pix.height > MAX_PIXELS:
        raise ValueError("pixels")
    return pix.width, pix.height, stamp(pix.samples_mv)


def preflight(doc, independent_count):
    if (
        doc.needs_pass
        or type(independent_count) is not int
        or not 1 <= doc.page_count == independent_count <= 50
    ):
        raise ValueError("page map")
    _check_pdf(doc)
    total = 0
    for p in doc:
        for dpi in SCALES:
            w, h = (ceil(x * dpi / 72) for x in (p.rect.width, p.rect.height))
            if min(w, h) < 1 or w * h > MAX_PIXELS:
                raise ValueError("pixels")
            total += w * h
    if total * 2 > 64_000_000:
        raise ValueError("trial budget")


def _check_warnings(doc):
    if pdf.TOOLS.mupdf_warnings() or doc.is_repaired:
        raise ValueError("decoder")


def _layout(page, text, trace, faces=FONTS):
    lines = [
        line
        for block in page.get_text("dict", flags=pdf.TEXTFLAGS_TEXT)["blocks"]
        for line in block["lines"]
    ]
    if not lines or len(lines) > 128 or len(text) > 4096:
        return None
    previous = 0
    result = []
    for line in lines:
        if line["dir"] != (1.0, 0.0) or line["wmode"] or len(line["spans"]) != 1:
            return None
        span = line["spans"][0]
        face = faces.get(span["font"])
        box = pdf.Rect(span["bbox"])
        if (
            not face
            or not 10 <= span["size"] <= 48
            or box not in page.mediabox
            or box.y0 <= previous
        ):
            return None
        previous = box.y1
        if not ALLOWED.fullmatch(span["text"]) or span["text"] != span["text"].strip():
            return None
        if face in ("helv", "cour") and not span["text"].isascii():
            return None
        font = pdf.Font(face)
        if any(
            not font.has_glyph(ord(char), fallback=False) for char in set(span["text"])
        ):
            return None
        result.append((span["origin"], span["text"], face, span["size"]))
    extracted = "\n".join(row[1] for row in result)
    painted = "".join(chr(ch[0]) for mark in trace for ch in mark["chars"])
    if text != extracted or painted != extracted.replace("\n", ""):
        return None
    return result


def _reconstruct(page, lines, original, mark=None):
    with pdf.open() as doc:
        out = doc.new_page(width=page.mediabox.width, height=page.mediabox.height)
        color = mark["color"] if mark and any(mark["color"]) else None
        for pt, content, face, sz in lines:
            if (
                out.insert_text(pt, content, fontname=face, fontsize=sz, color=color)
                != 1
            ):
                return False
        out.set_rotation(page.rotation)
        if mark and not ink.matches(page, out, lines[0][2]):
            return False
        rebuilt = tuple(snapshot(out, dpi) for dpi in SCALES)
        return original == rebuilt


def classify(page, cleaned, original, *, canonical=False):
    marks = page.get_bboxlog()
    traces = page.get_texttrace()
    if page.first_annot or page.first_widget or page.get_links():
        return "unread", "annotation"
    if (
        not marks
        and not traces
        and not cleaned
        and not page.get_contents()
        and not page.get_images()
    ):
        return "blank", "no-content"
    if (
        page.rotation not in (0, 90, 180, 270)
        or page.mediabox.x0 != 0
        or page.mediabox.y0 != 0
        or page.cropbox != page.mediabox
        or page.rect != page.mediabox * page.rotation_matrix
    ):
        return "unread", "layout"
    if any(op != "fill-text" for op, _ in marks) or not traces:
        return "unread", "drawing"
    if any(mark["type"] != 0 or mark["opacity"] != 1 for mark in traces):
        return "unread", "opacity"
    if not cleaned or cleaned != page.get_text().strip():
        return "unread", "cleaning"
    if canonical and ink.candidate(traces):
        return _print_line(page, cleaned, traces, original)
    lines = _layout(page, cleaned, traces)
    if not lines:
        return "unread", "layout"
    if not _reconstruct(page, lines, original):
        return "unread", "pixels"
    return "native", "matched"


def _print_line(page, cleaned, traces, original):
    mark = traces[0]
    lines = _layout(page, cleaned, traces, ink.FACES)
    if not lines or len(lines) != 1 or lines[0][2] != ink.FACES[mark["font"]]:
        return "unread", "layout"
    if not ink.strong_contrast(mark) or not _reconstruct(page, lines, original, mark):
        return "unread", "pixels"
    return "native", "canonical"


def inspect(raw, independent_count, *, ticket, canonical=False):
    """For these synthetic fixtures only. The caller creates the receipt at dispatch."""
    if type(canonical) is not bool:
        raise ValueError("canonical trial flag")
    if len(raw) > 32 * 1024 * 1024:
        raise ValueError("trial bytes")
    pdf.TOOLS.reset_mupdf_warnings()
    with pdf.open(stream=raw, filetype="pdf") as doc:
        preflight(doc, independent_count)
        original = tuple(tuple(snapshot(page, d) for d in SCALES) for page in doc)
        _check_warnings(doc)
        parsed = PdfParser().parse(raw)
        _check_warnings(doc)
        if (
            len(parsed.pages) != independent_count
            or sum(map(len, parsed.pages))
            < PdfParser().minimum_chars_per_page * independent_count
        ):
            raise ValueError("density")
        slots = []
        reasons = []
        for n, page in enumerate(doc):
            text = parsed.pages[n]
            state, reason = classify(page, text, original[n], canonical=canonical)
            slots.append(contract.Page(n + 1, state, text if state == "native" else ""))
            reasons.append(reason)
            _check_warnings(doc)
        # Do not let hidden text on an isolated page inflate document density.
        if (
            sum(len(slot.text) for slot in slots)
            < PdfParser().minimum_chars_per_page * independent_count
        ):
            raise ValueError("verified density")
    job = stamp(ticket)
    protocol = "print-1" if canonical else TRIAL_VERSION
    version = stamp(
        (protocol + "-" + pdf.VersionBind + "-" + PdfParser.version).encode()
    )
    report = contract.Report(stamp(raw), job, version, tuple(slots))
    pin = contract.fingerprint(report)
    source = contract.Source(stamp(raw), job, independent_count, True, True, pin)
    trust = contract.Trust(pin, pin, pin, True, True)
    return Record(
        source,
        report,
        trust,
        tuple(reasons),
        original,
        parsed.requires_ocr,
    )


def decide(record, n, offset, value, intent="quote", trial=True, can_warn=True):
    return contract.decide(
        record.source,
        record.report,
        record.trust,
        contract.Request(n, intent, trial, can_warn),
        contract.Quote(record.source.receipt, n, offset, value),
    )
