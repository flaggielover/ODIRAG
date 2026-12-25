"""Which policy a document is about."""

from __future__ import annotations

import re

from app.policy_intelligence.fact_extraction.patterns import (
    _ALIAS,
    _INTRODUCER,
    _SUBJECT_NOTICE,
    _TITLE,
)
from app.policy_intelligence.fact_extraction.values import normalize_title

# "关于废止《A》的决定" is about ending A: the act is not A
_ACT_OF_REPEAL = re.compile(r"(?:废止|废除|停止执行|宣布失效)\s*$")
_OLD_NAME = re.compile(r"以下(?:简称|统称)[\s《“\"]*(?:原|旧)")
_PREDECESSOR = re.compile(r"(?:原(?:来的)?|旧|废止|废除)\s*$")


def resolve_subject(text: str, title: str) -> tuple[str, set[str]]:
    """Pick the subject policy and its short names.

    Order: the 《title》 in the page title; the 《title》 that an issuing verb
    introduces with "以下简称"; the 《title》 of "关于印发《T》的通知" or
    "制定了《T》 ... 现印发"; the first "以下简称" title; the page title.
    A predecessor named with "以下简称" (e.g. 《暂行办法》) is not the subject, nor is
    the 《title》 that the page title says is repealed.
    """

    in_title = _TITLE.search(title or "")
    if in_title is not None and _ACT_OF_REPEAL.search(title[: in_title.start()]):
        return title.strip(), set()
    aliases, introduced = _short_names(text)
    candidates: list[str] = []
    if in_title is not None:
        candidates.append(in_title.group("t"))
    candidates.extend(introduced)
    if notice := _SUBJECT_NOTICE.search(text):
        candidates.append(notice.group("t") or notice.group("t2"))
    candidates.extend(
        match.group("t") for match in _ALIAS.finditer(text) if not _names_predecessor(text, match)
    )
    if candidates:
        subject = candidates[0]
        return subject, aliases.get(normalize_title(subject), set())
    cleaned = re.sub(r"^(?:文字解读|视频解读|解读)\s*[|｜]\s*", "", title or "").strip()
    return cleaned or text[:30], set()


def _names_predecessor(text: str, match: re.Match[str]) -> bool:
    """Whether the title is given as "原《T》", or shortened to "原办法"."""

    before = text[max(0, match.start() - 4) : match.start()]
    return bool(_PREDECESSOR.search(before) or _OLD_NAME.search(match.group("paren")))


def _short_names(text: str) -> tuple[dict[str, set[str]], list[str]]:
    """The "以下简称" names of each 《title》, and the titles an issuing verb introduces."""

    aliases: dict[str, set[str]] = {}
    introduced: list[str] = []
    for match in _ALIAS.finditer(text):
        name = normalize_title(match.group("t"))
        short = re.search(
            r"以下(?:简称|统称)\s*(?:《(?P<a>[^》]+)》|(?P<b>[^，,、）)]{2,12}))",
            match.group("paren"),
        )
        if short:
            aliases.setdefault(name, set()).add(
                normalize_title(short.group("a") or short.group("b"))
            )
        if _INTRODUCER.search(text[: match.start()]) and not _names_predecessor(text, match):
            introduced.append(match.group("t"))
    return aliases, introduced
