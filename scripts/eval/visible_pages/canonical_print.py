"""An opt-in single-line trial on the synthetic corpus only."""

import re
import zlib
from math import isfinite

FACES = {"Courier": "cour", "Helvetica": "helv"}
_PAGE_KEYS = {"Type", "MediaBox", "Rotate", "Resources", "Parent", "Contents"}
_WEIGHTS = (0.2126, 0.7152, 0.0722)


def candidate(traces):
    if len(traces) != 1:
        return False
    mark = traces[0]
    return mark["font"] in FACES and (
        mark["font"] == "Courier" or mark["color"] != (0.0, 0.0, 0.0)
    )


def _linear(x):
    return x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4


def strong_contrast(mark):
    rgb = mark["color"]
    if mark["colorspace"] != 3 or mark["layer"] or len(rgb) != 3:
        return False
    if any(not isfinite(x) or not 0 <= x <= 1 for x in rgb):
        return False
    # One opaque fill over an otherwise untouched white page.
    luminance = sum(w * _linear(x) for w, x in zip(_WEIGHTS, rgb, strict=True))
    return 1.05 >= 7 * (luminance + 0.05)


def _font(page, face):
    doc = page.parent
    if set(doc.xref_get_keys(page.xref)) != _PAGE_KEYS:
        return None
    kind, pointer = doc.xref_get_key(page.xref, "Resources")
    if kind != "xref" or not re.fullmatch("[1-9][0-9]* 0 R", pointer):
        return None
    resources = int(pointer.split()[0])
    if doc.xref_is_stream(resources) or doc.xref_get_keys(resources) != ["Font"]:
        return None
    kind, value = doc.xref_get_key(resources, "Font")
    match = re.fullmatch(rf"<</{face} ([1-9][0-9]*) 0 R>>", value)
    if kind != "dict" or not match:
        return None
    ref = int(match[1])
    if doc.xref_is_stream(ref):
        return None
    return doc.xref_object(ref)


def _commands(page):
    doc = page.parent
    refs = page.get_contents()
    if len(refs) != 1 or doc.xref_get_key(page.xref, "Contents") != (
        "array",
        f"[{refs[0]} 0 R]",
    ):
        return None
    ref = refs[0]
    keys = set(doc.xref_get_keys(ref))
    kind, length = doc.xref_get_key(ref, "Length")
    if kind != "int" or not length.isdecimal() or not 1 <= int(length) <= 16384:
        return None
    raw = doc.xref_stream_raw(ref)
    if not raw or len(raw) != int(length):
        return None
    if keys == {"Length"}:
        return raw
    if keys != {"Filter", "Length"} or doc.xref_get_key(ref, "Filter") != (
        "name",
        "/FlateDecode",
    ):
        return None
    decoder = zlib.decompressobj()
    try:
        result = decoder.decompress(raw, 16385)
    except zlib.error:
        return None
    if not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
        return None
    return result if len(result) <= 16384 else None


def matches(page, out, face):
    font = _font(page, face)
    commands = _commands(page)
    return bool(
        font and commands and font == _font(out, face) and commands == _commands(out)
    )
