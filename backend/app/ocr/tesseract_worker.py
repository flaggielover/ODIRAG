"""Private pipe protocol. Only recognized, above-threshold pages leave the worker."""

from __future__ import annotations

import json
import math
import subprocess
import sys
from importlib import import_module
from typing import Any

MAX_PIXELS = 16_000_000


def parse_tsv(raw: bytes) -> tuple[str, float]:
    lines: dict[tuple[str, ...], list[str]] = {}
    score = 0.0
    chars = 0
    for row in raw.decode("utf-8").splitlines()[1:]:
        cols = row.split("\t", 11)
        if len(cols) != 12 or cols[0] != "5" or not cols[11].strip():
            continue
        confidence = float(cols[10])
        if not 0 <= confidence <= 100:
            raise ValueError("invalid confidence")
        word = cols[11].strip()
        chars += len(word)
        if chars > 100_000:
            raise ValueError("page text limit")
        score += len(word) * confidence
        lines.setdefault(tuple(cols[1:5]), []).append(word)
    return "\n".join(" ".join(words) for words in lines.values()), score / (100 * max(1, chars))


def render(page: Any, pdf: bool) -> bytes:
    scale = 200 / 72 if pdf else 1
    w, h = math.ceil(page.rect.width * scale), math.ceil(page.rect.height * scale)
    if min(w, h) < 1 or w * h > MAX_PIXELS:
        raise ValueError("page too large")
    pixmap = page.get_pixmap(dpi=200 if pdf else 96, alpha=False)
    if pixmap.width * pixmap.height > MAX_PIXELS:
        raise ValueError("page too large")
    return bytes(pixmap.tobytes("png"))


def read_document(
    executable: str, kind: str, settings: dict[str, Any], content: bytes
) -> dict[str, Any]:
    fitz = import_module("pymupdf")
    pages = []
    scores = []
    with fitz.open(stream=content, filetype=kind) as document:
        if document.needs_pass or not document.page_count:
            return {"error": "OCR_INVALID_DOCUMENT"}
        if document.page_count > settings["max_pages"]:
            return {"error": "OCR_PAGE_LIMIT"}
        for page in document:
            image = render(page, kind == "pdf")
            output = subprocess.run(
                [
                    executable,
                    "stdin",
                    "stdout",
                    "--tessdata-dir",
                    settings["tessdata"],
                    "-l",
                    settings["languages"],
                    "-c",
                    "tessedit_create_tsv=1",
                ],
                check=True,
                input=image,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
            text, confidence = parse_tsv(output.stdout)
            pages.append(text if confidence >= settings["min_confidence"] else "")
            scores.append(confidence)
    return {"pages": pages, "confidence": scores}


def main() -> None:
    import resource

    cap = 1024 * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    exe, kind, options = sys.argv[1:]
    try:
        result = read_document(
            exe, kind, json.loads(options), sys.stdin.buffer.read(50 * 1024 * 1024)
        )
    except (ValueError, RuntimeError):
        result = {"error": "OCR_INVALID_DOCUMENT"}
    print(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main()
