"""Recognise policy references before deciding what a particular assertion owns.

Quotation marks delimit a name. Identity and the role of that occurrence
are separate decisions: even a verified policy can be a background reference.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterator
from dataclasses import dataclass, field
from enum import Enum, auto

from app.policy_intelligence.extraction import _ORG
from app.rag.notice_definitions import (
    QUOTED,
    Continuation,
    Definition,
    definitions,
    normalized,
    unquote,
)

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
# For an unindexed title, require a competing designation AND a corresponding
# subject. An arbitrary modifier of a declared alias supplies neither.
_DIVISION = re.compile(r"[一-鿿]{2,12}?(?:省|市|州|县|区|镇|乡)")
_GEOGRAPHIC = re.compile(r"[一-鿿][江河湖海湾港山岭州川岛]")
_ISSUER = re.compile(_ORG)
# Match the entire relationship from the alias to the event. An open
# modifier span here could consume a conjunction and lose a joint owner.
_INSTRUMENT = re.compile(
    r"(?:配套(?:实施)?(?:方案|规定|办法|细则)|(?:配套)?(?:实施|执行|操作)细则|"
    r"(?:政策|官方|文字|图文)?解读|(?:常见问题|政策)(?:解答|问答)|"
    r"(?:配套)?(?:工作|操作|申报|资金拨付)(?:指引|规程|手册|指南|须知|流程))"
)


def _deictic(name: str) -> bool:
    return bool(re.match(r"[本该此我各全]", name))


def _designation(name: str) -> bool:
    if _deictic(name):
        return False
    return bool(_DIVISION.fullmatch(name) or _GEOGRAPHIC.fullmatch(name))


def _different_jurisdiction(prefix: str, source: str) -> bool:
    """An agency can issue the very policy under review. Require contrasting
    named jurisdictions at the same level before separating their aliases.
    """
    place = _DIVISION.match(prefix)
    original = _DIVISION.match(source)
    return bool(
        place
        and original
        and place[0][-1] == original[0][-1]
        and not place[0].endswith(original[0])
        and not original[0].endswith(place[0])
        and _designation(place[0])
        and not _deictic(original[0])
    )


def _common_tail_length(candidate: str, title: str) -> int:
    common = 0
    for left, right in zip(reversed(candidate), reversed(title), strict=False):
        if left != right:
            break
        common += 1
    return common


def competing_designation(candidate: str, title: str, *, parallel_revision: bool = False) -> bool:
    """Only a substitution that preserves a substantive topic can exclude."""
    if candidate.startswith(title) or title.startswith(candidate):
        return False
    common = _common_tail_length(candidate, title)
    if not (kind := _END.search(candidate)):
        return False
    # Require the substantive topic to survive, not just the document
    # class. A second, explicitly named revision section can establish
    # the contrast even for names with no geographic or issuer marker.
    topic_size = common - len(kind[0])
    prefix = candidate[:-common]
    if topic_size < 2 or prefix in title or _deictic(prefix):
        return False
    if _REFERENCE.fullmatch(prefix + kind[0]) or prefix.endswith("的"):
        return False
    if parallel_revision and topic_size >= 4 and len(title) - common >= 2 and len(prefix) >= 2:
        return True
    # Common text can include the administrative level and department.
    # Try each authority boundary that leaves the shared subject intact.
    return any(_designation(candidate[:i]) for i in range(len(prefix), min(33, kind.start() - 1)))


def independent_topic(candidate: str, title: str) -> bool:
    """Require a different named authority and an independent subject."""
    end = _END.search(candidate)
    if not end:
        return False
    stem = candidate[: end.start()]
    if any(stem[i : i + 2] in title for i in range(len(stem) - 1)):
        return False
    return any(_designation(stem[:i]) for i in range(2, min(33, len(stem) - 3)))


def outside_instruments(text: str) -> str:
    """A process word inside a product name is not a separate process date."""
    return _INSTRUMENT.sub("", text)


def _derivative(tail: str) -> str:
    product = _INSTRUMENT.match(tail)
    if not product or not _EVENT.match(tail[product.end() :]):
        return ""
    return product[0]


@dataclass
class NoticeNames:
    """Only explicit, one-to-one declarations can override a prior topic."""

    titles: frozenset[str]
    aliases: dict[str, str] = field(default_factory=dict)
    independent: set[str] = field(default_factory=set)
    uncertain: dict[str, set[str]] = field(default_factory=dict)
    continuation: Continuation = field(default_factory=Continuation)

    def _source(self, raw: str) -> str:
        name = unquote(raw)
        return name if name in self.titles or raw != name else _PREFIX.sub("", name)

    def _bind(self, definition: Definition, adjacent: set[str]) -> None:
        sources = tuple(self._source(s) for s in definition.sources)
        labels = definition.labels
        valid = all(s in self.titles or (_END.search(s) and not _END.fullmatch(s)) for s in sources)
        unique = len(set(sources)) == len(sources) == len(labels) == len(set(labels))
        conflict = set(labels) & (adjacent | self.titles | self.independent | set(sources))
        if not definition.ordered or not valid or not unique or conflict:
            self._retain_candidates(labels, sources)
            return
        mapping = dict(zip(labels, sources, strict=True))
        if len(mapping) > 1 and any(
            self.aliases.get(label, source) != source for label, source in mapping.items()
        ):
            self._retain_candidates(labels, sources)
            return
        self.independent.update(sources)
        self.aliases.update(mapping)

    def _retain_candidates(self, labels: tuple[str, ...], sources: tuple[str, ...]) -> None:
        """Reject the whole relation, including any previously bound colliding label."""
        candidates = set(sources)
        for label in labels:
            if old := self.aliases.pop(label, None):
                candidates.add(old)
        for label in labels:
            self.uncertain.setdefault(label, set()).update(candidates)

    def _peer(self, prefix: str, name: str, source: str) -> bool:
        if not prefix or prefix in source or _END.fullmatch(name):
            return False
        candidate = prefix + name
        if _ISSUER.fullmatch(prefix):
            if not _different_jurisdiction(prefix, source):
                return False
        elif not (_designation(prefix) or competing_designation(candidate, source)):
            return False
        # Another policy's alias may be embedded in a short form of the
        # target itself. Its shared stem is veto evidence, not an exclusion.
        possible = {t for t in self.titles if t.startswith(prefix)}
        if possible:
            self.uncertain.setdefault(candidate, set()).update(possible)
        else:
            self.independent.add(candidate)
        return True

    def _reference(self, before: str, name: str, tail: str) -> tuple[str, str, int]:
        source = self.aliases[name]
        lead = re.search(r"(?<!\w)\w+$", before)
        frame = _PREFIX.match(lead[0]) if lead else None
        if lead and frame and _EVENT.match(tail):
            offset = lead.start() + frame.end()
            prefix = before[offset:]
            if self._peer(prefix, name, source):
                return before[:offset], prefix + name, 0
        suffix = _derivative(tail)
        if suffix:
            self.independent.add(name + suffix)
            return before, name + suffix, len(suffix)
        return before, source, 0

    def _expand(self, text: str) -> str:
        if not self.aliases and not self.uncertain:
            return text
        protected = self.titles | self.independent | self.aliases.keys() | self.uncertain.keys()
        names = "|".join(map(re.escape, sorted(filter(None, protected), key=len, reverse=True)))
        tokens = re.compile(rf"{QUOTED}|{names}")
        result: list[str] = []
        start = 0
        for match in tokens.finditer(text):
            if match.start() < start:
                continue
            name = unquote(match[0])
            before = text[start : match.start()]
            if name in self.aliases:
                before, source, consumed = self._reference(before, name, text[match.end() :])
            elif name in protected:
                source, consumed = name, 0
            else:
                continue
            result.extend((before, f"《{source}》"))
            start = match.end() + consumed
        return "".join([*result, text[start:]])

    def expand(self, text: str, index: int | None = None) -> str:
        """Carry only definitions across a cut. Never replay an earlier event."""
        text, start = self.continuation.join(normalized(text), index)
        result: list[str] = []
        adjacent: set[str] = set()
        for definition in definitions(text):
            if definition.end <= start:
                if not text[definition.end : start].strip("、与和及"):
                    adjacent.update(definition.labels)
                continue
            preceding = text[start : definition.start]
            result.append(self._expand(preceding))
            if re.search(r"[。；;！？]", preceding):
                adjacent.clear()
            self._bind(definition, adjacent)
            adjacent.update(definition.labels)
            result.append(definition.titles)
            start = definition.end
        result.append(self._expand(text[start:]))
        return "".join(result)


def normalize_owner(text: str, title: str, subject: str) -> str:
    """Expand only verified aliases to the source's own self-reference."""
    for ref in mentions(text, {title}):
        if ref.identity is Identity.ENTITY and matches(ref.name, title):
            text = text.replace(f"《{ref.name}》", subject).replace(ref.name, subject)
    return text
