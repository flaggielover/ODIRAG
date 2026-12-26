"""Issuing bodies: splitting lists of names, their level and region. No document state."""

from __future__ import annotations

import re

from app.policy_intelligence.fact_extraction.patterns import (
    _JOINER,
    _MUNICIPAL,
    _NATIONAL,
    _NUMBER_PREFIX,
    _ORG_SUFFIX,
    _PROVINCES,
    _PROVINCIAL,
)
from app.policy_intelligence.identity import document_number_key

# 根据县政府2023年12月5日的批复: a body that the sentence refers to, not the one that signs
_GOVERNED = re.compile(r"(?:根据|依据|依照|按照?|遵照|参照|由|据|经(?!济|贸|信|开|发|营))")


def jurisdiction(issuers: list[str], number: str | None) -> str | None:
    """Region named by the issuing bodies or the 文号 prefix; national bodies give 全国."""

    for name in issuers:
        for prefix, region in _PROVINCES.items():
            if name.startswith(prefix):
                return region
    key = document_number_key(number)
    if key:
        for prefix, region in sorted(_NUMBER_PREFIX.items(), key=lambda kv: -len(kv[0])):
            if key.startswith(prefix):
                return region
    if issuers and _NATIONAL.search(issuers[0]):
        return "全国"
    return None


def split_issuers(raw: str) -> list[str]:
    """Split an issuer list; "财 政 部" style spaced signatures are re-joined."""

    found: list[str] = []
    pending = ""
    for token in re.split(r"[\s、与及]+", raw.strip()):
        if not token:
            continue
        if len(token) == 1:
            pending += token
            if re.search(rf"{_ORG_SUFFIX}$", pending):
                found.append(pending)
                pending = ""
            continue
        pending = ""
        # "和" joins two bodies only right after a complete body name
        # "和/会同/联合" join two bodies only right after a complete body name
        found.extend(part for part in re.split(_JOINER, token) if part)
    names = [re.sub(r"[（(][^）)]*$|等[^、]*$", "", name) for name in found]
    return [
        name
        for name in names
        if len(name) >= 2 and re.search(rf"{_ORG_SUFFIX}$", re.sub(r"[（(][^）)]*[）)]$", "", name))
    ]


def issuer_prefix(text: str, end: int) -> tuple[int, list[str]] | None:
    """Issuing bodies written right before ``end`` (a 关于印发 header or a signature date).

    Takes the longest run of whitespace- or 、-separated tokens before ``end``
    that parses completely as body names; returns its start offset and names.
    """

    window_start = max(0, end - 240)
    segment = re.split(r"[。：:；;！？，,》）)\]】\n]", text[window_start:end])[-1]
    offset = end - len(segment)
    boundaries = [0] + [m.end() for m in re.finditer(r"[\s、]+", segment)]
    for boundary in boundaries:
        tail = segment[boundary:].strip()
        if not tail:
            return None
        names = split_issuers(tail)
        compact = _JOINER.sub("", re.sub(r"[\s、]", "", tail))
        if names and "".join(names) == compact:
            return None if _GOVERNED.match(names[0]) else (offset + boundary, names)
    return None


def _level(issuer: str) -> str | None:
    if _PROVINCIAL.search(issuer):
        return "provincial"
    if _MUNICIPAL.search(issuer):
        return "municipal"
    if _NATIONAL.search(issuer):
        return "national"
    return None


def admin_level(issuers: list[str]) -> str | None:
    """Administrative level of the lead (first-named) issuer."""

    return _level(issuers[0]) if issuers else None
