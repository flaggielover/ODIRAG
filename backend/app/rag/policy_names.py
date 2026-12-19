"""Resolve document names before stripping them from a factual predicate."""

from __future__ import annotations

import re
from collections.abc import Iterator

_TYPES = r"办法|规定|细则|条例|方案|公告|指南|规则"
# These nouns are also common predicates and objects in administrative prose.
_CONTEXTUAL = r"措施|通知|意见|决定|规范|制度|政策|文件"
_KIND = rf"{_TYPES}|{_CONTEXTUAL}"
_END = re.compile(rf"({_KIND})$")
_MENTION = re.compile(
    rf"《(?P<quoted>[^《》]+)》|(?P<plain>\w{{1,80}}?(?:{_TYPES}|"
    rf"(?:{_CONTEXTUAL})(?=的|自|从|于|将|已|适用|施行|实施|执行|生效|实行|"
    r"申报|申请|作|暂停|暂缓|延期|推迟|废止|不再|[，。；：]|$)))"
)
_PREFIX = re.compile(
    r"^(?:(?:根据|依据|按照|依照|关于|现对|针对|对于|经研究|就|按|对|而|另|将|一是))+"
)
_REFERENCE = re.compile(rf"(?:本|该|前述|上述|此)(?:实施)?(?:{_KIND})$")


def mentions(text: str) -> Iterator[str]:
    for match in _MENTION.finditer(re.sub(r"\s+", "", text)):
        if name := match["quoted"]:
            yield name
        else:
            name = _PREFIX.sub("", match["plain"])
            if _END.fullmatch(name) or _REFERENCE.fullmatch(name):
                continue
            if name.endswith(
                ("规范", "制度", "政策", "文件", "意见", "决定")
            ) and match.end() == len(match.string):
                continue
            if name not in {"有关规定", "相关规定"}:
                yield name


def matches(name: str, title: str) -> bool:
    """A short name must preserve the distinctive leading stem and document type."""
    title = re.sub(r"\s+", "", title)
    if name == title:
        return True
    end = _END.search(name)
    if not end or not title.endswith(end[0]):
        return False
    stem = name[: end.start()]
    return len(stem) >= 2 and title.startswith(stem)


def normalize_owner(text: str, title: str, subject: str) -> str:
    """Expand only verified aliases to the source's own self-reference."""
    for name in mentions(text):
        if matches(name, title):
            text = text.replace(f"《{name}》", subject).replace(name, subject)
    return text
