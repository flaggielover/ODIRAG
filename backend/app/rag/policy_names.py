"""Recognise policy references before deciding what a particular assertion owns.

A suffix locates a candidate only. Titles, explicit citation marks and a named
object of a revision establish identity. Unresolved candidates may neither
displace a notice topic nor authorise a generated claim.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterator
from dataclasses import dataclass
from enum import Enum, auto

_KIND = r"办法|规定|细则|条例|方案|公告|指南|规则|措施|通知|意见|决定|规范|制度|政策|文件"
_END = re.compile(rf"({_KIND})$")
_MENTION = re.compile(
    rf"《(?P<quoted>[^《》]+)》|(?P<plain>\w{{1,80}}?(?:{_KIND}))(?!(?:实施|配套)(?:{_KIND}))"
)
_PREFIX = re.compile(
    r"^(?:(?:根据|依据|按照|依照|关于|现对|针对|对于|经研究|请问|参照|就|按|对|而|另|将|一是))+"
)
_REFERENCE = re.compile(rf"(?:本|该|前述|上述|此)(?:实施)?(?:{_KIND})$")
# Evidence on both sides of the object, independent of its document type.
_BASIS = re.compile(r"(?:根据|依据|按照|依照|参照|按)$")
_OBJECT = re.compile(r"(?:对|对于|就|关于)$")
_REVISION = re.compile(
    r"^(?:的|作|做|进行|予以|如下|有关事项)*(?:调整|变更|修改|修订|更正|通知如下)"
)
_DIRECTIVE = re.compile(r"^请|(?:应当|应|须|可|要)\w{2,}")
_PREDICATE = re.compile(
    r"^(?:的|将|已|正式|原定)*(?:自|从|于|适用|施行|实施|执行|生效|实行|申报|申请|"
    r"暂停|暂缓|延期|推迟|废止|不再|最高|补贴|支持对象|有效期|何时|什么时候|哪天)"
)


class Identity(Enum):
    ENTITY = auto()
    GENERIC = auto()
    UNCERTAIN = auto()


@dataclass(frozen=True)
class Mention:
    name: str
    identity: Identity
    # A policy cited as background need not be the topic of the next provision.
    incidental: bool = False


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


def _plain(raw: str, after: str, titles: Collection[str]) -> Mention:
    prefix = None if raw in titles else _PREFIX.match(raw)
    name = raw[prefix.end() :] if prefix else raw
    if _END.fullmatch(name) or _REFERENCE.fullmatch(name):
        return Mention(name, Identity.GENERIC)
    if any(matches(name, title) for title in titles):
        return Mention(name, Identity.ENTITY, bool(prefix and _BASIS.search(prefix[0])))
    if prefix and _OBJECT.search(prefix[0]) and _REVISION.match(after):
        return Mention(name, Identity.ENTITY)
    if _prose(name, after):
        return Mention(name, Identity.GENERIC)
    return Mention(name, Identity.UNCERTAIN)


def _prose(name: str, after: str) -> bool:
    """Objects in directives and embedded common nouns are not claim subjects."""
    if _PREDICATE.match(after) or after.startswith(("：", ":")):
        return False
    return bool(
        _DIRECTIVE.search(name)
        or (
            name.endswith(("措施", "规范", "制度", "政策", "文件", "意见", "决定", "通知"))
            and after
            and after[0] not in "，,：:；;。"
        )
    )


def mentions(text: str, titles: Collection[str] = ()) -> Iterator[Mention]:
    """Resolve against the caller's evidence scope, never the retrieval ranking."""
    for match in _MENTION.finditer(re.sub(r"\s+", "", text)):
        if name := match["quoted"]:
            before = match.string[: match.start()]
            yield Mention(name, Identity.ENTITY, bool(_BASIS.search(before)))
        else:
            yield _plain(match["plain"], match.string[match.end() :], titles)


def normalize_owner(text: str, title: str, subject: str) -> str:
    """Expand only verified aliases to the source's own self-reference."""
    for ref in mentions(text, {title}):
        if ref.identity is Identity.ENTITY and matches(ref.name, title):
            text = text.replace(f"《{ref.name}》", subject).replace(ref.name, subject)
    return text
