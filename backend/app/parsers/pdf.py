from __future__ import annotations

import re
from collections import Counter
from importlib import import_module
from itertools import combinations
from math import isfinite
from typing import Any

from app.parsers.base import ParsedArtifact


class PdfParser:
    version = "4"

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
            # Inspect displayed images on sparse pages, without extracting pixels.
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


_DATE = re.compile(
    r"(?:[12]\d{3}[年./-]\d{1,2}[月./-]\d{1,2}日?|[〇零一二三四五六七八九]{4}年[一二三四五六七八九十]{1,3}月[一二三四五六七八九十]{1,3}日)$"
)
_PAGE = re.compile(r"[-—]?\d{1,4}[-—]?")
_POINTS_PER_MM = 72 / 25.4


def _separate(a: _Box, b: _Box) -> bool:
    # Touching tiles can be a single scanned page. Duplicate placements
    # of the exact same box are collapsed before this test.
    x, y, u, v = a
    left, top, right, bottom = b
    return right < x or bottom < y or left > u or top > v


def _decorations(boxes: list[_Box], text: str, area: float) -> bool:
    label = "".join(text.split())
    if not label or not boxes:
        return False
    shapes = [(u - x, v - y) for x, y, u, v in boxes]
    if sum(w * h for w, h in shapes) >= area / 2 or any(
        not _separate(a, b) for a, b in combinations(boxes, 2)
    ):
        return False
    return _marked_images(shapes, label, area)


def _marked_images(shapes: list[tuple[float, float]], label: str, area: float) -> bool:
    letters = any(c.isalpha() for c in label)
    if all(max(w, h) <= 6 * _POINTS_PER_MM for w, h in shapes):
        return len(shapes) == 1 and bool(_PAGE.fullmatch(label) or letters)
    if any(abs(w - h) > max(w, h) * 0.05 for w, h in shapes):
        return False
    if len(shapes) == 1 and max(shapes[0]) <= 22 * _POINTS_PER_MM and letters:
        return shapes[0][0] * shapes[0][1] < area * 0.03
    return _signature(shapes, label, area)


def _signature(shapes: list[tuple[float, float]], label: str, area: float) -> bool:
    if not (
        _DATE.search(label)
        or label.endswith(("政府", "委员会", "办公室", "局", "厅", "部", "署", "院"))
    ):
        return False
    # An ordinary small stamp tolerates modest distortion. A larger stamp
    # needs both a signature context and a square outline within one mm.
    return all(
        max(w, h) <= 60 * _POINTS_PER_MM and (w * h < area * 0.03 or abs(w - h) <= _POINTS_PER_MM)
        for w, h in shapes
    )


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
    return not _decorations(list(dict.fromkeys(boxes)), text, area)
