from __future__ import annotations

import re
from collections import Counter
from importlib import import_module
from itertools import combinations
from math import ceil, isfinite
from typing import Any

from app.parsers.base import ParsedArtifact


class PdfParser:
    version = "5"

    def __init__(self, *, minimum_chars_per_page: int = 20) -> None:
        self.minimum_chars_per_page = minimum_chars_per_page

    def parse(self, content: bytes, *, filename: str | None = None) -> ParsedArtifact:
        del filename
        pymupdf = import_module("pymupdf")
        document: Any = pymupdf.open(stream=content, filetype="pdf")
        try:
            pages = [page.get_text("text").strip() for page in document]
            cleaned_pages = _remove_repeated_headers_and_footers(pages)
            total_chars = sum(len(page) for page in cleaned_pages)
            requires_ocr = bool(cleaned_pages) and total_chars < (
                len(cleaned_pages) * self.minimum_chars_per_page
            )
            # A dense text page can hide a scanned annex in the average.
            # Check sparse page layout before bounded image inspection.
            if not requires_ocr:
                requires_ocr = any(
                    _needs_page_ocr(document[index], text)
                    for index, text in enumerate(cleaned_pages)
                    if len(text) < self.minimum_chars_per_page
                )
            return ParsedArtifact(
                text="\n\n".join(page for page in cleaned_pages if page),
                pages=tuple(cleaned_pages),
                metadata={"page_count": len(cleaned_pages)},
                requires_ocr=requires_ocr,
            )
        finally:
            document.close()


def _remove_repeated_headers_and_footers(pages: list[str]) -> list[str]:
    if len(pages) < 2:
        return pages
    split_pages = [[line.strip() for line in page.splitlines() if line.strip()] for page in pages]
    first_counts = Counter(lines[0] for lines in split_pages if lines)
    last_counts = Counter(lines[-1] for lines in split_pages if lines)
    threshold = max(2, (len(pages) + 1) // 2)
    repeated_first = {line for line, count in first_counts.items() if count >= threshold}
    repeated_last = {line for line, count in last_counts.items() if count >= threshold}
    cleaned = []
    for lines in split_pages:
        if lines and lines[0] in repeated_first:
            lines = lines[1:]
        if lines and lines[-1] in repeated_last:
            lines = lines[:-1]
        cleaned.append("\n".join(lines))
    return cleaned


# Coordinates reported by get_image_info are relative to the unrotated page.
_Box = tuple[float, float, float, float]


_PAGE = re.compile(r"[-—]?\d{1,4}[-—]?")
_POINTS_PER_MM = 72 / 25.4


def _separate(a: _Box, b: _Box) -> bool:
    # Touching tiles can be a single scanned page. Duplicate placements
    # of the exact same box are collapsed before this test.
    x, y, u, v = a
    left, top, right, bottom = b
    return right < x or bottom < y or left > u or top > v


def _decorations(page: Any, boxes: list[_Box], text: str, area: float) -> bool:
    label = "".join(text.split())
    if not label or not boxes:
        return False
    shapes = [(u - x, v - y) for x, y, u, v in boxes]
    if sum(w * h for w, h in shapes) >= area / 2 or any(
        not _separate(a, b) for a, b in combinations(boxes, 2)
    ):
        return False
    small = _small_mark(shapes, label, area)
    if small is not None:
        return small
    return _stamp_layout(page, boxes, area) and _red_impressions(page)


def _small_mark(shapes: list[tuple[float, float]], label: str, area: float) -> bool | None:
    letters = sum(c.isalpha() for c in label)
    if all(max(w, h) <= 6 * _POINTS_PER_MM for w, h in shapes):
        return len(shapes) == 1 and bool(_PAGE.fullmatch(label) or letters)
    if len(shapes) == 1 and max(shapes[0]) <= 22 * _POINTS_PER_MM and letters:
        w, h = shapes[0]
        return abs(w - h) <= max(w, h) * 0.05 and w * h < area * 0.03
    if letters < 4 and not re.search(r"[12]\d{3}[./年-]\d{1,2}[./月-]\d{1,2}", label):
        return False
    return None


def _stamp_layout(page: Any, boxes: list[_Box], area: float) -> bool:
    # A padded, non-square impression needs native text at its placement.
    # A single aligned square can also be an adjacent co-signature.
    words = page.get_text("words")
    for box in boxes:
        x, y, u, v = box
        w, h = u - x, v - y
        if max(w, h) > ceil(50 * _POINTS_PER_MM) or min(w, h) < 0.9 * max(w, h):
            return False
        if w * h < area * 0.03 and abs(w - h) <= max(w, h) * 0.05:
            continue
        if abs(w - h) > _POINTS_PER_MM and all(_separate(box, word[:4]) for word in words):
            return False
    return True


def _red_impressions(page: Any) -> bool:
    # Do not decode a full scan to classify a small placement. Unknown or
    # excessive dimensions, masks and unsupported encodings require OCR.
    if sum(i["width"] * i["height"] for i in page.get_image_info()) > 2_000_000:
        return False
    resources = page.get_images()
    if not resources or sum(i[2] * i[3] for i in resources) > 2_000_000:
        return False
    if any(i[1] or i[4] != 8 for i in resources):
        return False
    try:
        images = page.get_image_info(xrefs=True)
        refs = {i["xref"] for i in images}
        return (
            bool(refs)
            and refs <= {i[0] for i in resources}
            and all(_red_ink(page.parent, ref) for ref in refs)
        )
    except (RuntimeError, ValueError, KeyError):
        return False


def _red_ink(document: Any, ref: int) -> bool:
    import numpy as np

    pix = import_module("pymupdf").Pixmap(document, ref)
    if pix.n != 3 or pix.alpha:
        return False
    colors = np.frombuffer(pix.samples_mv, dtype=np.uint8).reshape(-1, 3)
    ink = colors[colors.min(axis=1) < 210]
    if not len(ink):
        return False
    red = ink[:, 0].astype(np.int16)
    if not np.all(red - ink[:, 1:].max(axis=1) >= 40):
        return False
    # A monochrome grid is still a table. Check uninterrupted internal rules.
    mask = colors.min(axis=1).reshape(pix.height, pix.width) < 210
    return bool(mask.all() or not (mask.all(axis=0).any() or mask.all(axis=1).any()))


def _needs_page_ocr(page: Any, text: str) -> bool:
    images = page.get_image_info()
    if not images:
        return False
    if len(images) > 256 or not text:
        return True
    bounds = page.rect * page.derotation_matrix
    area = float(bounds.width * bounds.height)
    if not isfinite(area) or area <= 0:
        return True
    boxes: list[_Box] = []
    for item in images:
        box = item.get("bbox")
        if not box or len(box) != 4 or not all(map(isfinite, box)):
            return True
        x, y, u, v = box
        if x >= u or y >= v:
            return True
        left, top = max(x, bounds.x0), max(y, bounds.y0)
        right, bottom = min(u, bounds.x1), min(v, bounds.y1)
        if left < right and top < bottom:
            boxes.append((left, top, right, bottom))
    return not _decorations(page, list(dict.fromkeys(boxes)), text, area)
