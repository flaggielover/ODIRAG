"""Recognise policy references before deciding what a particular assertion owns.

Quotation marks delimit a name. Identity and the role of that occurrence
are separate decisions: even a verified policy can be a background reference.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterator
from dataclasses import dataclass, field
from enum import Enum, auto
from functools import cache

from cilin import Cilin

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


@dataclass(frozen=True)
class _Concepts:
    designations: frozenset[str]
    activities: frozenset[str]
    publications: frozenset[str]
    divisions: frozenset[str]
    landforms: frozenset[str]
    subjects: frozenset[str]
    actions: frozenset[str]


@cache
def _concepts() -> _Concepts:
    """Offline semantic classes, used only to corroborate a competing name."""
    lexicon = Cilin(trad=False)
    classes = lexicon.category_split()
    # Require an unambiguous concrete noun, excluding generic objects and
    # terms also classified as e.g. time, scope, pronouns or attributes.
    objects = classes.pop("B") - lexicon.get_members("Ba")
    objects.difference_update(*classes.values())
    # Bound volumes, normative instruments and guidance. A product class
    # alone is never a title, it also needs its own functional qualifier.
    products = set().union(*(lexicon.get_members(k) for k in ("Bp18A", "Di24A", "Hg02D")))
    # Words that also express a decision can introduce a provision.
    products.difference_update(lexicon.get_members("Hc14C"))
    activities = classes["H"] - classes["E"] - classes["I"]
    return _Concepts(
        frozenset(objects),
        frozenset(activities),
        frozenset(products),
        frozenset(lexicon.get_members("Di02")),
        frozenset(lexicon.get_members("Be") - classes["C"]),
        frozenset(classes["D"] - classes["H"]),
        frozenset(classes["H"] | classes["I"]),
    )


def competing_designation(candidate: str, title: str) -> bool:
    """Parallel names must replace a distinctive designation, not add a modifier."""
    if not candidate or not title or candidate.startswith(title) or title.startswith(candidate):
        return False
    common = 0
    for left, right in zip(reversed(candidate), reversed(title), strict=False):
        if left != right:
            break
        common += 1
    if not common or _END.fullmatch(title[-common:]):
        return False
    concepts = _concepts()
    roots = concepts.designations
    # A geographic designation plus a jurisdiction can replace the
    # entire name of a locality. A bare administrative level cannot.
    if title[:-common] in roots and _named_division(candidate[:-common], concepts):
        return True
    return candidate[:-common] in roots and any(
        title[:i] in roots for i in range(2, len(title) - common + 1)
    )


def independent_topic(candidate: str, title: str) -> bool:
    """A separate named jurisdiction/designation, subject and action must agree.

    A prior heading can still govern an unverified reference. Only switch
    for a self-contained policy with a disjoint topic and its own predicate.
    """
    end = _END.search(candidate)
    if not end:
        return False
    stem = candidate[: end.start()]
    if any(stem[i : i + 2] in title for i in range(len(stem) - 1)):
        return False
    concepts = _concepts()
    return any(
        _distinct_frame(stem[:i], concepts) and _has_topic(stem[i:], concepts)
        for i in range(2, len(stem) - 3)
    )


def _distinct_frame(prefix: str, concepts: _Concepts) -> bool:
    return prefix in concepts.designations or _named_division(prefix, concepts)


def _named_division(prefix: str, concepts: _Concepts) -> bool:
    return (
        len(prefix) >= 3 and prefix[-1] in concepts.divisions and prefix[-2] in concepts.landforms
    )


def _has_topic(text: str, concepts: _Concepts) -> bool:
    return any(
        text[:i] in concepts.subjects
        and any(text[j : j + 2] in concepts.actions for j in range(i, len(text) - 1))
        for i in range(2, len(text) - 1)
    )


def _product(suffix: str) -> bool:
    # The original document and its implementing instrument have separate
    # predicates. A clause reference does not supply an independent purpose.
    # An explicit implementing relationship can qualify an instrument
    # independently of the activity classifier.
    if re.fullmatch(rf"配套(?:{_KIND})|(?:实施|执行)细则", suffix):
        return True
    concepts = _concepts()
    return any(
        suffix[i:] in concepts.publications
        and (
            suffix[:i] in concepts.activities
            or any(
                suffix[:j] in concepts.activities and suffix[j:i] in concepts.activities
                for j in range(2, i - 1)
            )
        )
        for i in range(2, len(suffix) - 1)
    )


def _derivative(tail: str) -> str:
    """Only a complete product immediately governing its own event qualifies."""
    run = re.match(r"\w+", tail)
    if run:
        for i in range(1, min(len(run[0]), 81)):
            if _EVENT.match(tail[i:]) and _product(tail[:i]):
                return tail[:i]
    return ""


@dataclass
class NoticeNames:
    """Names are local to one ordered document/version/attachment prefix."""

    titles: frozenset[str]
    aliases: dict[str, str] = field(default_factory=dict)
    independent: set[str] = field(default_factory=set)

    def _reference(self, before: str, name: str, tail: str) -> tuple[str, str, int]:
        source = self.aliases[name]
        lead = re.search(r"(?<!\w)\w+$", before)
        frame = _PREFIX.match(lead[0]) if lead else None
        if lead and frame and competing_designation(lead[0][frame.end() :] + name, source):
            offset = lead.start() + frame.end()
            return before[:offset], before[offset:] + name, 0
        suffix = _derivative(tail)
        if suffix:
            self.independent.add(name + suffix)
            return before, name + suffix, len(suffix)
        return before, source, 0

    def _expand(self, text: str) -> str:
        if not self.aliases:
            return text
        protected = self.titles | self.independent | self.aliases.keys()
        names = "|".join(map(re.escape, sorted(protected, key=len, reverse=True)))
        tokens = re.compile(rf"{_QUOTED_NAME}|{names}")
        result: list[str] = []
        start = 0
        for match in tokens.finditer(text):
            if match.start() < start:
                continue
            name = match[0].strip('《》“”"')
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

    def expand(self, text: str) -> str:
        """Apply definitions only to subsequent references. Never edit retrieved titles."""
        if not self.aliases and "称" not in text:
            return text
        text = re.sub(r"[ \t\r]+", "", text.translate(_NOTICE_QUOTES))
        result: list[str] = []
        start = 0
        for definition in _DEFINITION.finditer(text):
            result.append(self._expand(text[start : definition.start()]))
            raw = definition["source"]
            source = raw.strip('《》“”"')
            name = source if source in self.titles or raw != source else _PREFIX.sub("", source)
            result.append(raw)
            if not _END.fullmatch(name) and (_END.search(name) or name in self.titles):
                self.aliases[definition["alias"]] = name
                self.independent.add(name)
            start = definition.end()
        result.append(self._expand(text[start:]))
        return "".join(result)


def normalize_owner(text: str, title: str, subject: str) -> str:
    """Expand only verified aliases to the source's own self-reference."""
    for ref in mentions(text, {title}):
        if ref.identity is Identity.ENTITY and matches(ref.name, title):
            text = text.replace(f"《{ref.name}》", subject).replace(ref.name, subject)
    return text
