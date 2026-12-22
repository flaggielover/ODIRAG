"""Recognise policy references before deciding what a particular assertion owns.

Quotation marks delimit a name. Identity and the role of that occurrence
are separate decisions: even a verified policy can be a background reference.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterator
from dataclasses import dataclass, field
from enum import Enum, auto

from app.rag.notice_definitions import (
    QUOTED,
    Continuation,
    Definition,
    definitions,
    normalized,
    unquote,
)
from app.rag.policy_terms import GENERIC_TERMS

_KIND = r"办法|规定|细则|条例|方案|公告|指南|规则|措施|通知|意见|决定|规范|制度|政策|文件"
# Topic extraction and formal title validation use the same title grammar.
TITLE_MODIFIER = r"(?:管理|支持|实施|暂行|试行)"
_PROCESS = r"(?:工作|操作|申报|资金拨付)"
# Shared with evidence extraction. Combining generic terms, qualifiers and
# document forms in any order does not provide a distinctive policy topic.
_GENERIC = "|".join(map(re.escape, sorted(GENERIC_TERMS)))
_FORM_ONLY = re.compile(rf"(?:{TITLE_MODIFIER}|{_PROCESS}|配套|{_KIND}|{_GENERIC})*")
_END = re.compile(rf"({_KIND})$")
_MENTION = re.compile(
    rf"《(?P<quoted>[^《》]+)》|(?P<plain>\w{{1,80}}?(?:{_KIND}))(?!(?:实施|配套)(?:{_KIND}))"
)
_PREFIX = re.compile(
    r"^(?:(?:根据|依据|按照|依照|关于|涉及|现对|现将|现就|针对|对于|经研究|请问|参照|就|按|对|而|另|将|一是))+"
)
_DETERMINER = r"(?:本|该|前述|上述|此)"
_REFERENCE = re.compile(rf"{_DETERMINER}(?:实施)?(?:{_KIND})$")
_QUALIFIED = re.compile(rf"^{_DETERMINER}")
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


def is_anaphor(name: str) -> bool:
    """A demonstrative followed by a document kind carries no new identity."""
    return bool(_REFERENCE.fullmatch(name))


def is_generic_kind(name: str) -> bool:
    """A class noun embedded in a different title is not an alias occurrence."""
    return bool(_END.fullmatch(name))


def distinct_titled_document(name: str, target: str) -> bool:
    """Validate a formal title supplied by the notice, never an inferred name."""
    kind = _END.search(name)
    if not kind or not kind.start() or _QUALIFIED.match(name) or _REVISION.search(name):
        return False
    # A relative modifier does not make the head noun a new identity.
    # Strip the form of the document before testing for a substantive topic.
    head = name.rpartition("的")[2]
    if _FORM_ONLY.fullmatch(head):
        return False
    # Any order-preserving abbreviation remains a possible target.
    letters = iter(target)
    if all(char in letters for char in head):
        return False
    if target in name:
        # A jurisdictional prefix or a version label cannot change identity.
        return kind.start() >= name.rindex(target) + len(target)
    return True


def is_provision(name: str) -> bool:
    """A grammatical predicate or numbered provision attached to a resolved parent."""
    return bool(
        (name.endswith("规定") and _PREDICATE.fullmatch(name.removesuffix("规定")))
        or re.fullmatch(
            r"第[一二三四五六七八九十百零〇0-9]+章第[一二三四五六七八九十百零〇0-9]+条规定", name
        )
    )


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


def omitted_title(name: str, title: str) -> bool:
    """A document stem with internal omissions can veto but never certify identity."""
    end = _END.search(name)
    if not end or end.start() < 2 or not title.endswith(end[0]) or _FORM_ONLY.fullmatch(name):
        return False
    letters = iter(title[: -len(end[0])])
    return all(c in letters for c in name[: end.start()])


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


def pronoun_object(prefix: str) -> bool:
    """Recognise the existing disposition frame around a pronominal object."""
    if not prefix.endswith("其"):
        return False
    frame = prefix[:-1]
    if _SECTION.fullmatch(frame):
        return True
    # Leading adverbials need not be enumerated. A second object cannot
    # borrow the identity of the antecedent.
    return bool(re.search(rf"{_OBJECT}$", frame) and not list(mentions(frame)))


def subject_position(before: str) -> bool:
    """A title at the head of a main or causal clause can introduce its subject."""
    return not before or bool(_CAUSE.fullmatch(before))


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
    if not quoted and is_anaphor(name):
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


# Only used to separate process dates from policy commencement dates.
# This never identifies another policy.
_INSTRUMENT = re.compile(
    r"(?:配套(?:实施)?(?:方案|规定|办法|细则)|(?:配套)?(?:实施|执行|操作)细则|"
    r"(?:政策|官方|文字|图文)?解读|(?:常见问题|政策)(?:解答|问答)|"
    rf"(?:配套)?{_PROCESS}(?:指引|规程|手册|指南|须知|流程))"
)


def outside_instruments(text: str) -> str:
    """A process word inside a product name is not a separate process date."""
    return _INSTRUMENT.sub("", text)


@dataclass
class NoticeNames:
    """Only explicit, one-to-one declarations can override a prior topic."""

    titles: frozenset[str]
    aliases: dict[str, str] = field(default_factory=dict)
    declarations: dict[str, Definition] = field(default_factory=dict)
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
        conflict = set(labels) & (
            adjacent | self.titles | self.declarations.keys() | set(sources) | self.uncertain.keys()
        )
        if not definition.ordered or not valid or not unique or conflict:
            self._retain_candidates(labels, sources)
            return
        mapping = dict(zip(labels, sources, strict=True))
        if len(mapping) > 1 and any(
            self.aliases.get(label, source) != source for label, source in mapping.items()
        ):
            self._retain_candidates(labels, sources)
            return
        self.declarations.update(dict.fromkeys(sources, definition))
        self.aliases.update(mapping)

    def _retain_candidates(self, labels: tuple[str, ...], sources: tuple[str, ...]) -> None:
        """Reject the whole relation, including any previously bound colliding label."""
        candidates = set(sources)
        for label in labels:
            if old := self.aliases.pop(label, None):
                candidates.add(old)
        for label in labels:
            self.uncertain.setdefault(label, set()).update(candidates)

    def _candidate(self, name: str, before: str) -> str:
        """Preserve a possible overlap with another title as a veto only."""
        source = self.aliases.get(name)
        lead = re.search(r"\w+$", before)
        if not source:
            return name
        if lead:
            candidate = _PREFIX.sub("", lead[0]) + name
            possible = {
                t for t in self.titles if possible_alias(candidate, t) or matches(candidate, t)
            }
            if possible and candidate != name and candidate not in self.titles:
                self.uncertain.setdefault(candidate, set()).update(possible | {source})
                return candidate
        return source

    def _quoted_components(self, text: str) -> str:
        """Resolve quotes around an alias inside a verified full name only."""
        for match in reversed(list(re.finditer(QUOTED, text))):
            alias = unquote(match[0])
            if alias not in self.aliases:
                continue
            left, right = text[: match.start()], text[match.end() :]
            for title in self.titles:
                prefix, found, suffix = title.partition(alias)
                if found and left.endswith(prefix) and right.startswith(suffix):
                    text = left + alias + right
                    break
        return text

    def _embedded_title(self, name: str, before: str) -> bool:
        # A retrieved title inside a longer object is not proof that the
        # complete object is that title. Keep the declared substring visible.
        if name not in self.titles or not any(a in name for a in self.aliases):
            return False
        lead = re.search(r"\w+$", before)
        if not lead or not (frame := _PREFIX.match(lead[0])):
            return False
        return frame.end() != len(lead[0])

    def _expand(self, text: str) -> str:
        if not self.aliases and not self.uncertain:
            return text
        protected = (
            self.titles | self.declarations.keys() | self.aliases.keys() | self.uncertain.keys()
        )
        names = "|".join(map(re.escape, sorted(filter(None, protected), key=len, reverse=True)))
        tokens = re.compile(rf"{QUOTED}|{names}")
        result: list[str] = []
        start = 0
        text = self._quoted_components(text)
        for match in tokens.finditer(text):
            name = unquote(match[0])
            before = text[start : match.start()]
            if name not in protected:
                continue
            if name == match[0] and self._embedded_title(name, before):
                # Preserve the literal compound for candidate discovery.
                continue
            source = self._candidate(name, before)
            result.extend((before, f"《{source}》"))
            start = match.end()
        return "".join([*result, text[start:]])

    def expand(self, text: str, index: int | None = None) -> str:
        return "".join(self.segments(text, index))

    def segments(self, text: str, index: int | None = None) -> Iterator[str]:
        """Resolve prior sentences before installing later declarations."""
        text, start = self.continuation.join(normalized(text), index)
        result: list[str] = []
        adjacent: set[str] = set()
        for definition in definitions(text):
            if definition.end <= start:
                if not text[definition.end : start].strip("、与和及"):
                    adjacent.update(definition.labels)
                continue
            preceding = text[start : definition.start]
            if breaks := list(re.finditer(r"[。；;！？]", preceding)):
                cut = breaks[-1].end()
                yield "".join(result) + self._expand(preceding[:cut])
                result.clear()
                preceding = preceding[cut:]
                adjacent.clear()
            result.append(self._expand(preceding))
            self._bind(definition, adjacent)
            adjacent.update(definition.labels)
            result.append(definition.titles)
            start = definition.end
        yield "".join(result) + self._expand(text[start:])


def normalize_owner(text: str, title: str, subject: str) -> str:
    """Expand only verified aliases to the source's own self-reference."""
    for ref in mentions(text, {title}):
        if ref.identity is Identity.ENTITY and matches(ref.name, title):
            text = text.replace(f"《{ref.name}》", subject).replace(ref.name, subject)
    return text
