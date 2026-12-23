"""Private pipe protocol. Only recognized, above-threshold pages leave the worker."""

from __future__ import annotations

import ctypes
import json
import math
import signal
import subprocess
import sys
from collections.abc import Iterator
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


def _webp_size(data: bytes) -> tuple[int, int]:
    # Public libwebp ABI. The native library is only loaded inside the limited
    # worker, and only for WebP. Do not try to decode the pixels to get size.
    info = ctypes.CDLL("libwebp.so.7").WebPGetInfo
    pointer = ctypes.POINTER(ctypes.c_int)
    info.argtypes = [ctypes.c_char_p, ctypes.c_size_t, pointer, pointer]
    info.restype = ctypes.c_int
    width, height = ctypes.c_int(), ctypes.c_int()
    if not info(data, len(data), ctypes.byref(width), ctypes.byref(height)):
        raise ValueError("invalid WebP header")
    return width.value, height.value


def _static_webp(data: bytes) -> bytes:
    if (
        len(data) < 21
        or data[:4] != b"RIFF"
        or data[8:12] != b"WEBP"
        or int.from_bytes(data[4:8], "little") + 8 != len(data)
        or data[12:16] not in (b"VP8 ", b"VP8L", b"VP8X")
        or (data[12:16] == b"VP8X" and data[20] & 2)
    ):
        raise ValueError("invalid or animated WebP")
    width, height = _webp_size(data)
    if min(width, height) < 1 or width * height > MAX_PIXELS:
        raise ValueError("invalid WebP size")
    return data


class PageLimit(ValueError):
    pass


def _images(kind: str, content: bytes, limit: int) -> Iterator[bytes]:
    if kind == "webp":
        yield _static_webp(content)
        return
    fitz = import_module("pymupdf")
    with fitz.open(stream=content, filetype=kind) as document:
        if document.needs_pass or not document.page_count:
            raise ValueError("unreadable document")
        if document.page_count > limit:
            raise PageLimit
        for page in document:
            yield render(page, kind == "pdf")


def read_document(
    executable: str, kind: str, settings: dict[str, Any], content: bytes
) -> dict[str, Any]:
    pages = []
    scores = []
    for image in _images(kind, content, settings["max_pages"]):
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


def _terminate(signum: int, frame: object) -> None:
    # Unwind subprocess.run so Popen waits for its child before we exit.
    raise SystemExit(128 + signum)


def main() -> None:
    import resource

    signal.signal(signal.SIGTERM, _terminate)
    cap = 1024 * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    exe, kind, options = sys.argv[1:]
    try:
        result = read_document(
            exe, kind, json.loads(options), sys.stdin.buffer.read(50 * 1024 * 1024)
        )
    except PageLimit:
        result = {"error": "OCR_PAGE_LIMIT"}
    except (ValueError, RuntimeError):
        result = {"error": "OCR_INVALID_DOCUMENT"}
    print(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main()
