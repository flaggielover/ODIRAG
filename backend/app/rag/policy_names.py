"""Recognise policy references before deciding what a particular assertion owns.

Quotation marks delimit a name. Identity and the role of that occurrence
are separate decisions: even a verified policy can be a background reference.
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
    r"^(?:(?:根据|依据|按照|依照|关于|涉及|现对|现将|现就|针对|对于|经研究|请问|参照|就|按|对|而|另|将|一是))+"
)
_REFERENCE = re.compile(rf"(?:本|该|前述|上述|此)(?:实施)?(?:{_KIND})$")
# Evidence on both sides of the object, independent of its document type.
_BASIS = re.compile(r"(?:根据|依据|按照|依照|参照|按)$")
# A heading can consist of a title alone. Separate its framing words
# from the policy name and from a provision or directive about that name.
_LEAD = r"(?:经研究|决定|现|另|再|同时|一是)*"
_OBJECT = r"(?:对于|针对|关于|涉及|将|对|就)"
_SECTION = re.compile(rf"(?:^|[。；;，,：:、]){_LEAD}{_OBJECT}?$")
_REVISION = re.compile(r"调整|变更|修改|修订|更正|说明|事项|通知如下")
_CAUSE = re.compile(r"(?:鉴于|由于|因|考虑到)$")
_ANCHOR = re.compile(r"(?:待|自|从|在|于|至|与)$")
# A coordinated list shares the revision frame around the whole list.
_LIST_BEFORE = re.compile(r"(?:《[^《》]+》[和与及、]?)+$")
_LIST_AFTER = re.compile(r"^(?:[和与及、]?《[^《》]+》)+")
_ACTION = re.compile(r"(?:废止|撤销|修订|修改|调整|暂停执行|停止执行|暂缓施行)$")
_ANNOTATION = re.compile(r"^(?:（[^（）]*号）|\([^()]*号\))")
_DIRECTIVE = re.compile(r"^请|(?:应当|应|须|可|要)\w{2,}")
_EVENT = re.compile(
    r"^(?:的|将|已|正式|原定|同时|拟|不|暂不|尚未|经批准后)*(?:自|从|于|施行|实施|执行|生效|实行|"
    r"暂停|暂缓|延期|推迟|延后|顺延|停止|中止|撤销|失效|废止|不再|有效期)"
)
_PREDICATE = re.compile(r"^的?(?:适用|申报|申请|最高|补贴|支持对象|何时|什么时候|哪天)")


class Role(Enum):
    MENTION = auto()
    BASIS = auto()
    SUBJECT = auto()
    HEADING = auto()
    REVISION_TARGET = auto()


class Identity(Enum):
    NAME = auto()
    ENTITY = auto()
    GENERIC = auto()
    UNCERTAIN = auto()


@dataclass(frozen=True)
class Mention:
    name: str
    identity: Identity
    role: Role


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


def possible_alias(name: str, title: str) -> bool:
    """An internal omission can veto an old date, never establish a generated fact.

    Require both a distinctive prefix and a retained qualifier before the kind.
    """
    end = _END.search(name)
    if not end or len(title) <= len(name):
        return False
    return any(
        title.startswith(name[:cut]) and title.endswith(name[cut:])
        for cut in range(2, end.start() - 1)
    )


def _role(before: str, after: str, revision: bool) -> Role:
    if _BASIS.search(before):
        return Role.BASIS
    if _SECTION.search(before):
        if not after or after == "的":
            return Role.HEADING
        # A dated disposition is local. A revision of the commencement
        # arrangements can itself introduce the section that follows.
        if revision and not re.search(r"(?:调整|变更|更正|修改)(?:为|至|到)", after):
            return Role.REVISION_TARGET
    # 鉴于《A》施行日期延期 asserts A's change. 于《A》施行之日起
    # supplies a time anchor for another policy's event.
    elif _ANCHOR.search(before) and not _CAUSE.search(before) and _EVENT.match(after):
        return Role.BASIS
    if revision or _ACTION.search(before) or _EVENT.match(after):
        return Role.SUBJECT
    return Role.MENTION


def _revision(after: str) -> bool:
    # Modifiers between a title and the revision verb are open-ended.
    tail = re.split(r"[《》。；;，,：:]", after, maxsplit=1)[0]
    return bool(_REVISION.search(tail) and not _DIRECTIVE.match(tail))


def _identity(
    name: str, after: str, titles: Collection[str], quoted: bool, revision: bool
) -> Identity:
    if _END.fullmatch(name):
        return Identity.NAME if quoted else Identity.GENERIC
    if not quoted and _REFERENCE.fullmatch(name):
        return Identity.GENERIC
    if any(matches(name, title) for title in titles):
        return Identity.ENTITY
    if quoted:
        return Identity.ENTITY if _END.search(name) else Identity.NAME
    # A later revision word cannot turn an embedded generic noun into a title.
    if _prose(name, after):
        return Identity.GENERIC
    return Identity.ENTITY if revision and _END.search(name) else Identity.UNCERTAIN


def _prose(name: str, after: str) -> bool:
    """Objects in directives and embedded common nouns are not claim subjects."""
    if _EVENT.match(after) or _PREDICATE.match(after) or after.startswith(("：", ":")):
        return False
    return bool(
        _DIRECTIVE.search(name)
        or (
            name.endswith(("措施", "规范", "制度", "政策", "文件", "意见", "决定", "通知"))
            and after
            and after[0] not in "，,：:；;。"
            and not re.match(r"^(?:作|做|进行|予以)", after)
            and not _REVISION.match(after)
        )
    )


def mentions(text: str, titles: Collection[str] = ()) -> Iterator[Mention]:
    """Resolve against the caller's evidence scope, never the retrieval ranking."""
    for match in _MENTION.finditer(re.sub(r"\s+", "", text)):
        quoted = bool(match["quoted"])
        raw = match["quoted"] or match["plain"]
        prefix = None if quoted or raw in titles else _PREFIX.match(raw)
        offset = prefix.end() if prefix else 0
        name = raw[offset:]
        before = match.string[: match.start() + offset]
        after = _ANNOTATION.sub("", match.string[match.end() :])
        if quoted:
            before = _LIST_BEFORE.sub("", before)
            after = _LIST_AFTER.sub("", after)
        revision = _revision(after)
        identity = _identity(name, after, titles, quoted, revision)
        yield Mention(
            name, identity, _role(before, after, revision and identity is not Identity.GENERIC)
        )


# Definitions are local to a notice. Never add them to the aliases accepted
# by query matching or generated-answer validation.
_NOTICE_QUOTES = str.maketrans("「」『』‘’〈〉", "《》《》《》《》")
_QUOTED_NAME = r'《[^《》\n]+》|“[^“”\n]+”|"[^"\n]+"'
_DEFINITION = re.compile(
    rf"(?P<source>{_QUOTED_NAME}|\w{{2,80}})"
    r"[（(](?:以下(?:简)?称|下称|简称)(?:为|[：:])?[《“\"]?(?P<alias>[^《》“”\"（）()，。\n]+)[》”\"]?[）)]"
)


# A declared name needs no preceding delimiter or recognised verb. Only
# protect a longer nominal object when the clause itself marks its start
# (现将星河补贴办法), or when the surrounding title is already known.
_NAMED_OBJECT = re.compile(rf"(?<!\w){_LEAD}{_OBJECT}\w{{2,}}$")
# A separate document may have an arbitrary name between the alias and
# the possessive event field, e.g. 办法申报指引的施行日期. Keep the entire
# name together so 实施 in 实施细则 is not parsed as a second event.
_DERIVATIVE = re.compile(
    rf"(?:实施|配套|管理|执行)(?:{_KIND})|指南|附件|"
    r"(?![的与及和、])\w{2,24}?(?=的(?:施行|实施|生效|执行|实行)(?:日期|时间|期限))"
)


def _longer_object(before: str) -> bool:
    obj = _NAMED_OBJECT.search(before)
    return bool(obj and not _SECTION.fullmatch(obj[0]) and not _REVISION.search(obj[0]))


def _expand_references(text: str, aliases: dict[str, str], titles: set[str]) -> str:
    if not aliases:
        return text
    # Match entire titles first, so an alias like 办法 is never expanded
    # inside a different title ending in that word.
    protected = {t for t in (*titles, *aliases.values()) if t and t in text}
    names = "|".join(map(re.escape, sorted(protected | aliases.keys(), key=len, reverse=True)))
    tokens = re.compile(rf"{_QUOTED_NAME}|(?P<bare>{names})")
    result: list[str] = []
    start = 0
    for match in tokens.finditer(text):
        if match.start() < start:
            continue
        name = match[0].strip('《》“”"')
        if name not in aliases:
            continue
        before = text[start : match.start()]
        if match["bare"] and _longer_object(before):
            continue
        result.append(before)
        start = match.end()
        tail = text[start:]
        extra = _DERIVATIVE.match(tail)
        if extra and (_END.search(extra[0]) or not _EVENT.match(tail)):
            derivative = name + extra[0]
            titles.add(derivative)
            result.append(f"《{derivative}》")
            start += extra.end()
        else:
            result.append(f"《{aliases[name]}》")
    return "".join([*result, text[start:]])


def expand_notice_aliases(text: str, titles: set[str], aliases: dict[str, str]) -> str:
    """Update notice-local titles and aliases in source order, never the query scope."""
    if not aliases and "称" not in text:
        return text
    text = re.sub(r"[ \t\r]+", "", text.translate(_NOTICE_QUOTES))
    result = []
    start = 0
    for definition in _DEFINITION.finditer(text):
        result.append(_expand_references(text[start : definition.start()], aliases, titles))
        raw = definition["source"]
        source = raw.strip('《》“”"')
        name = source if source in titles or raw != source else _PREFIX.sub("", source)
        result.append(raw)
        if not _END.fullmatch(name) and (_END.search(name) or name in titles):
            aliases[definition["alias"]] = name
        start = definition.end()
    result.append(_expand_references(text[start:], aliases, titles))
    return "".join(result)


def normalize_owner(text: str, title: str, subject: str) -> str:
    """Expand only verified aliases to the source's own self-reference."""
    for ref in mentions(text, {title}):
        if ref.identity is Identity.ENTITY and matches(ref.name, title):
            text = text.replace(f"《{ref.name}》", subject).replace(ref.name, subject)
    return text
