"""Private pipe protocol. Only recognized, above-threshold pages leave the worker."""

from __future__ import annotations

import ctypes
import json
import math
import os
import re
import signal
import subprocess
import sys
import zlib
from collections.abc import Iterator
from contextlib import redirect_stdout, suppress
from importlib import import_module
from itertools import pairwise
from typing import Any

MAX_PIXELS = 16_000_000


def _tight(left: str, right: str) -> bool:
    # Only decide the boundary between TSV tokens. Never fuse two numbers.
    punctuation = "。，、；：！？《》“”‘’【】（）〔〕〈〉…"
    if left in punctuation or right in punctuation:
        return True
    a = "㐀" <= left <= "鿿" or left in "〇○◯"
    b = "㐀" <= right <= "鿿" or right in "〇○◯"
    return (a and (b or right.isdecimal())) or (b and left.isdecimal())


def _join_line(words: list[str]) -> str:
    parts = [words[0]]
    for first, second in pairwise(words):
        if not _tight(first[-1], second[0]):
            parts.append(" ")
        parts.append(second)
    return "".join(parts)


def parse_tsv(raw: bytes) -> tuple[str, float]:
    text, mean, _ = _parse(raw)
    return text, mean


def _parse(raw: bytes) -> tuple[str, float, float | None]:
    minimum = 100.0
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
        minimum = min(minimum, confidence)
        word = cols[11].strip()
        chars += len(word)
        if chars > 100_000:
            raise ValueError("page text limit")
        score += len(word) * confidence
        lines.setdefault(tuple(cols[1:5]), []).append(word)
    if not chars:
        return "", 0.0, None
    return "\n".join(map(_join_line, lines.values())), score / (100 * chars), minimum / 100


def render(page: Any, pdf: bool) -> bytes:
    # Page rectangles use points (72 per inch), including standalone images.
    dpi = 200 if pdf else 96
    scale = dpi / 72
    w, h = math.ceil(page.rect.width * scale), math.ceil(page.rect.height * scale)
    if min(w, h) < 1 or w * h > MAX_PIXELS:
        raise ValueError("page too large")
    pixmap = page.get_pixmap(dpi=dpi, alpha=False)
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


def _jpeg_marker(data: bytes, pos: int, scanning: bool) -> tuple[int, int]:
    # Only inside entropy-coded data may we skip non-marker bytes. FF00
    # encodes a literal FF and restart markers do not end the scan.
    while pos < len(data):
        if scanning:
            pos = data.find(b"\xff", pos)
        if pos < 0 or data[pos] != 0xFF:
            break
        while pos < len(data) and data[pos] == 0xFF:
            pos += 1
        if pos == len(data):
            break
        code = data[pos]
        pos += 1
        if scanning and (code == 0 or 0xD0 <= code <= 0xD7):
            continue
        return code, pos
    raise ValueError("missing JPEG marker")


def _check_jpeg(data: bytes) -> None:
    # Skip complete length-delimited segments, including EXIF thumbnails.
    # A progressive JPEG may have several scans before the main EOI.
    if not data.startswith(b"\xff\xd8"):
        raise ValueError("missing JPEG start marker")
    pos = 2
    scanning = seen_scan = False
    while pos < len(data):
        code, pos = _jpeg_marker(data, pos, scanning)
        if code == 0xD9 and seen_scan:
            return
        if code < 0xC0 or 0xD0 <= code <= 0xD9 or pos + 2 > len(data):
            raise ValueError("invalid JPEG marker")
        length = int.from_bytes(data[pos : pos + 2], "big")
        if length < 2 or pos + length > len(data):
            raise ValueError("invalid JPEG segment")
        pos += length
        scanning = code == 0xDA
        seen_scan |= scanning
    raise ValueError("missing JPEG end marker")


def _check_image(data: bytes) -> None:
    # MuPDF may silently repair truncated files. Check the byte format, not the suffix.
    if data.startswith(b"\xff\xd8"):
        _check_jpeg(data)
        return
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("unknown image")
    view = memoryview(data)
    pos = 8
    while pos + 12 <= len(data):
        size = int.from_bytes(view[pos : pos + 4], "big")
        end = pos + 8 + size
        if end + 4 > len(data) or zlib.crc32(view[pos + 4 : end]) != int.from_bytes(
            view[end : end + 4], "big"
        ):
            raise ValueError("damaged PNG chunk")
        if data[pos + 4 : pos + 8] == b"IEND" and size == 0 and end + 4 == len(data):
            return
        pos = end + 4
    raise ValueError("missing PNG end marker")


def _inflate(raw: bytes, limit: int, *, keep: bool) -> bytes:
    # A scan can expand far beyond its compressed size. Verify the zlib
    # checksum and end marker without retaining a second copy of the raster.
    decoder = zlib.decompressobj()
    output = bytearray()
    try:
        while raw:
            chunk = decoder.decompress(raw, min(1 << 20, limit + 1))
            limit -= len(chunk)
            if limit < 0:
                raise ValueError("oversized PDF image")
            if keep:
                output.extend(chunk)
            raw = decoder.unconsumed_tail
            if decoder.eof:
                break
    except zlib.error as exc:
        raise ValueError("invalid PDF compression") from exc
    if not decoder.eof or decoder.unused_data.strip():
        raise ValueError("incomplete PDF stream")
    return bytes(output)


def _check_pdf_image(document: Any, image: tuple[Any, ...]) -> None:
    xref = image[0]
    kind, filters = document.xref_get_key(xref, "Filter")
    if kind == "xref":
        filters = document.xref_object(int(filters.split()[0]))
    names = "".join(filters.split())
    if not ("/DCT" in names or "/FlateDecode" in names or image[8] in ("DCT", "DCTDecode")):
        return
    raw = document.xref_stream_raw(xref)
    if not raw:
        raise ValueError("empty PDF image")
    if names in ("/FlateDecode", "[/FlateDecode]"):
        # Allow CMYK at 16 bits per channel and a predictor byte per row.
        _inflate(raw, MAX_PIXELS * 9, keep=False)
        return
    if names == "[/FlateDecode/DCTDecode]":
        raw = _inflate(raw, 50 * 1024 * 1024, keep=True)
    elif names == "[/ASCIIHexDecode/DCTDecode]":
        data = raw.rstrip()
        if not data.endswith(b">"):
            raise ValueError("incomplete ASCIIHex stream")
        raw = bytes.fromhex(data[:-1].decode("ascii"))
    elif "/DCT" not in names and image[8] not in ("DCT", "DCTDecode"):
        return
    _check_jpeg(raw)


def _check_pdf(document: Any) -> None:
    # Preflight every page before returning any pixels to the recognizer.
    if not document.is_pdf or document.is_repaired:
        raise ValueError("invalid or repaired PDF")
    checked: set[int] = set()
    for page in document:
        for image in page.get_images(full=True):
            if image[0] not in checked:
                _check_pdf_image(document, image)
                checked.add(image[0])
    if document.is_repaired:
        raise ValueError("repaired PDF object")


def _pdf_images(document: Any, tools: Any) -> Iterator[bytes]:
    _check_pdf(document)
    for page in document:
        image = render(page, True)
        # A valid zlib stream can still contain too few rows. MuPDF pads
        # damaged images, including inline images, and only emits a warning.
        if tools.mupdf_warnings() or document.is_repaired:
            raise ValueError("PDF decoder warning")
        yield image


def _images(kind: str, content: bytes, limit: int) -> Iterator[bytes]:
    if kind == "webp":
        yield _static_webp(content)
        return
    fitz = import_module("pymupdf")
    if kind != "pdf":
        _check_image(content)
    errors = fitz.mupdf
    if kind == "pdf":
        # The worker handles one document in its own process.
        fitz.TOOLS.reset_mupdf_warnings()
    try:
        with fitz.open(stream=content, filetype=kind) as document:
            if document.needs_pass or not document.page_count:
                raise ValueError("unreadable document")
            if document.page_count > limit:
                raise PageLimit
            if kind == "pdf":
                yield from _pdf_images(document, fitz.TOOLS)
                return
            for page in document:
                yield render(page, False)
    except (
        errors.FzErrorFormat,
        errors.FzErrorSyntax,
        errors.FzErrorLibrary,
        errors.FzErrorUnsupported,
    ) as exc:
        raise ValueError("invalid image data") from exc


# A currency unit can itself be misread as a high-confidence digit. Reject
# ambiguous labelled values, without guessing a new digit or currency.
_AMOUNT = re.compile(r"金额[ \t]*[为:：]?[ \t]*(人民币|[￥¥])?[ \t]*\d+(?:[,，.]\d+)*")
_UNIT = re.compile(r"[ \t]*[万亿千百]?元")
_SPLIT = re.compile(r"[ \t]+\d")


def _ambiguous_amount(text: str) -> bool:
    for match in _AMOUNT.finditer(text):
        if _SPLIT.match(text, match.end()):
            return True
        if not match[1] and not _UNIT.match(text, match.end()):
            return True
    return False


# A terminal 号 can be read as another digit even above the confidence
# threshold. Quarantine a dangling or split serial. Never guess its value.
_REFERENCE = re.compile(
    r"[㐀-鿿][^\S\n]*([〔﹝\[【（(［])[^\S\n]*\d{4}[^\S\n]*([〕﹞\]】）)］])"
    r"[^\S\n]*(?:第[^\S\n]*)?\d+"
)
_SERIAL_BREAK = re.compile(r"[^\S\n]*(?:$|[\d,，。；;、：:）)》])", re.MULTILINE)


# Keep the original glyphs. Accept width variants of the same pair.
_CLOSERS = {
    "〔": "〕﹞",
    "﹝": "〕﹞",
    "[": "]］",
    "［": "]］",
    "【": "】",
    "（": "）)",
    "(": "）)",
}
_SERIAL_SUFFIX = re.compile(r"[^\S\n]*号")


def _ambiguous_reference(text: str) -> bool:
    for match in _REFERENCE.finditer(text):
        if _SERIAL_BREAK.match(text, match.end()):
            return True
        # A year followed by a number can also be a budget or statistic.
        if _SERIAL_SUFFIX.match(text, match.end()) and match[2] not in _CLOSERS[match[1]]:
            return True
    return False


def read_document(
    executable: str, kind: str, settings: dict[str, Any], content: bytes
) -> dict[str, Any]:
    pages = []
    scores = []
    empty_pages = 0
    ambiguous = False
    ambiguous_reference = False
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
        text, confidence, minimum = _parse(output.stdout)
        empty_pages += int(minimum is None)
        floor = settings["min_confidence"]
        accepted = minimum is not None and minimum >= floor and confidence >= floor
        if accepted and _ambiguous_amount(text):
            ambiguous = True
            accepted = False
        if accepted and _ambiguous_reference(text):
            ambiguous_reference = True
            accepted = False
        pages.append(text if accepted else "")
        scores.append(confidence)
    return {
        "pages": pages,
        "confidence": scores,
        "empty_pages": empty_pages,
        "ambiguous": ambiguous,
        "ambiguous_reference": ambiguous_reference,
    }


def _terminate(signum: int, frame: object) -> None:
    # The group received TERM together. The engine may already be running
    # before Popen.__enter__ installs its cleanup. This dedicated worker has
    # at most one child. The provider still bounds group cleanup at 0.5 s.
    with suppress(ChildProcessError):
        os.waitpid(-1, 0)
    raise SystemExit(128 + signum)


def main() -> None:
    import resource

    signal.signal(signal.SIGTERM, _terminate)
    cap = 1024 * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    exe, kind, options = sys.argv[1:]
    try:
        # Keep decoder diagnostics out of the single JSON response.
        with redirect_stdout(sys.stderr):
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
