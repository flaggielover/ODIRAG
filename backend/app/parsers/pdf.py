from __future__ import annotations

from collections import Counter
from importlib import import_module
from itertools import pairwise
from math import isfinite
from typing import Any

from app.parsers.base import ParsedArtifact


class PdfParser:
    version = "3"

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


def _height(spans: list[tuple[float, float]]) -> float:
    end = float("-inf")
    length = 0.0
    for low, high in sorted(spans):
        length += max(0.0, high - max(low, end))
        end = max(end, high)
    return length


def _covered_area(boxes: list[_Box]) -> float:
    edges = sorted({edge for left, _, right, _ in boxes for edge in (left, right)})
    return sum(
        (b - a) * _height([(y, v) for x, y, u, v in boxes if x < b and u > a])
        for a, b in pairwise(edges)
    )


def _needs_page_ocr(page: Any, text: str) -> bool:
    images = page.get_image_info()
    if not images:
        return False
    if len(images) > 256 or not any(c.isalpha() for c in text):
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
    return _covered_area(boxes) >= area * 0.03
