"""Noun phrases that end with a title, read before the sentence is (WP-POL, E1, E2).

In "《A》附件所列的《B》", "根据《A》制定的《B》" and "市财政局印发的《B》" the words before 《B》
only say which document it is, and 《A》 is not what the sentence is about. The same words
may describe a whole list: "市水务局印发的下列文件". They are taken out of the text, so that
every order of the sentence and every kind of list meets the bare 《B》 or "下列文件" and
needs no rule of its own for them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.policy_intelligence.fact_extraction import repeal_lines as lines
from app.policy_intelligence.fact_extraction import repeal_words as words
from app.policy_intelligence.fact_extraction.repeal_layout import Layout

_INSIDE = r"[^，,。；;：:！!？?、《》\n]"
_END = r"的\s*+"
_PLACE = (
    r"(?:附[件表录]|目录|清单|名单|正文|第\s*+[一二三四五六七八九十百\d]+\s*+[条款项章节编]|中|内)"
)
_LISTING = (
    r"(?:所[列附载含示指]|后附|列[明入出举示]|载明|收录|明确|规定|公布|涉及|包括|包含|提[及到]"
    r"|附带|汇总)"
)
_MAKING = r"(?:印发|发布|公布|颁布|下发|制定|制订|出台|编制|起草|修订|批准|通过|作出|转发)"
# "《A》后印发的《B》", "《A》废止时…": a moment or another ending, not a place in 《A》
_NO_EVENT = rf"(?!{_INSIDE}{{0,60}}?(?:后(?!附)|(?<!目)前|(?<!临)时|{words.PREDICATE.pattern}))"
_HOLDS = re.compile(
    rf"\s*+(?:的\s*+)?(?!并|而|但|且|改|另|重新|同时|由|以|和|及|与|暨){_NO_EVENT}{_INSIDE}{{0,30}}?"
    rf"(?:(?:{_LISTING}|{_PLACE}){_INSIDE}{{0,30}}?{_END}|(?:所[列附载]|后附)\s*+)"
)
_FOUNDS = re.compile(
    rf"\s*+{_NO_EVENT}{_INSIDE}{{0,30}}?{_MAKING}{_INSIDE}{{0,8}}?{_END}"
    rf"|\s*+(?!的){_NO_EVENT}{_INSIDE}{{1,30}}?{_END}"
)
# "《A》施行前印发的《B》": 《A》 only names a moment. Another verb would have 《B》 as its object
_DATES = re.compile(
    r"(?:正式)?(?:施行|实施|执行|试行|生效|印发|发布|公布|颁布|下发|出台|制定|修订|修改|通过|批准)"
    r"(?:之日|当[日天年])?(?:之?[前后时]|[以之][前后]|前后|之际|期间)"
    rf"(?!{_INSIDE}{{0,60}}?(?:{words.ENDING.pattern}|按|根据|依据|依照|参照|遵照|沿用|采用|贯彻|落实"
    rf"|(?:执行|适用|实施|使用|启用|改用)(?!的)|以(?!{_INSIDE}{{0,20}}?名义)|由(?!{_INSIDE}{{0,30}}?{_MAKING}的)))"
    rf"{_INSIDE}{{0,40}}?{_END}"
)
_AT = re.compile(r"(?<![早先晚后迟])[在于]$")
_THAN = re.compile(r"[早先晚后迟]于$")  # "早于《A》印发的《B》"
_ENDS = re.compile(rf"(?:{words.PREDICATE.pattern})\s*+$")  # "停止执行《A》…": no role
# "与《A》不一致的《B》"
_WITH = re.compile(r"(?<!》)[与同和跟]\s*+$")
_COMPARED = re.compile(
    rf"\s*+{_INSIDE}{{0,8}}?(?:不一致|抵触|不符|冲突|矛盾|重复|配套|衔接){_INSIDE}{{0,6}}?{_END}"
)
_CLOSED = rf"(?:{words.PARTS}|\s*+{words.GROUP})?"
_BY = (
    rf"(?:{words.AGENT}|\d{{4}}\s*+年(?:\s*+\d{{1,2}}\s*+月(?:\s*+\d{{1,2}}\s*+日)?)?"
    rf"|（{words.FILL}+）)"
)
_ISSUE = rf"(?:{_BY}\s*+){{1,3}}(?:联合|共同)?{_MAKING}{_END}"
# after a conjunction whatever ends in "的" describes the next title
_COORDINATE = re.compile(
    rf"{_CLOSED}\s*+(?:以及|[及和与暨、])\s*+(?P<words>{_NO_EVENT}(?:{_INSIDE}{{1,40}}?{_END}|{_ISSUE}))"
)
# "《A》附件1和附件2所列的《B》" is not such a pair
_ANOTHER = re.compile(
    rf"(?!{_INSIDE}*(?:所[列附载]|后附|列明|附[件表录]|目录|清单|名单|第[一二三四五六七八九十百\d]+[条款项]的))"
)
# "和市教育局根据《A》制定的《B》": the body belongs to the description as well
_BODY = re.compile(
    rf"》{_CLOSED}\s*+(?:以及|[及和与暨、，,；;]|(?<=\n))\s*+(?:{words.LABEL}\s*+)?(?P<by>{words.AGENT})\s*+$"
)
# "废止市教育局根据《A》制定的《B》"
_BODY_AFTER = re.compile(
    rf"(?:{words.PREDICATE.pattern})了?(?P<by>(?!的){_INSIDE}{{0,30}}?(?:政府|委员会|办公[厅室]|[局厅部委署院]))\n?$"
)
# after a comma or on a new line only the words of an issue do: "执行市财政局印发的《B》" does not
_ISSUED = re.compile(
    rf"{_CLOSED}[^\S\n]*+(?:[，,；;]\s*+|\n\s*+)(?:{words.LABEL}\s*+)?(?:(?:以及|[及和与暨])\s*+)?"
    rf"(?!{_INSIDE}{{0,30}}?(?:执行|适用|按|根据|依据|依照|参照|遵照|沿用|采用|贯彻|落实))"
    rf"(?P<words>{_NO_EVENT}{_ISSUE})"
)

# "下列文件" with a title below it stands for the titles of its list
_KINDS = words.DOCUMENTS
_TO_ITEMS = rf"(?=[^《。；！？\n]{{0,60}}[：:\n]\n?(?:{words.LABEL})?[^《。；：:\n]{{0,40}}《|《)"
_GROUP_HEAD = re.compile(
    rf"(?:{words.POINTER}{words.COUNT}?{_KINDS}|(?:规范性|政策性?|行政)*文件(?=[：:])){_TO_ITEMS}"
)
_GROUP_WORDS = re.compile(
    rf"{words.POINTER}(?!{words.COUNT}?{words.SOME_OF_THEM.pattern})(?P<words>{_NO_EVENT}{_INSIDE}{{1,40}}?的)(?={_KINDS}{_TO_ITEMS})"
)
_GROUP_MARK = re.compile(rf"[：:]\n?(?:{words.LABEL})?")
_AND = re.compile(rf"{_CLOSED}(?:以及|[及和与暨])")
# "废止市财政局" / "印发的《B》": the words that lead from the predicate to its object
_LEADS = re.compile(
    rf"(?:{words.PREDICATE.pattern})了?"
    rf"(?P<words>(?![时前的之并但且]|.*[：:。；;]){_NO_EVENT}(?:{_INSIDE}{{1,40}}?的|{_ISSUE}))$"
)
_BARE_END = re.compile(rf"(?:{words.BARE.pattern})(?:{words.PREDICATE.pattern})了?")
_ISSUE_ONLY = re.compile(_ISSUE)
_LINE_CLOSED = re.compile(rf"{_CLOSED}[；;，,、]?\n")
_GOES_ON = re.compile(rf"{_CLOSED}\n(?:以及|[和及与暨])")  # a line that begins with "和"
_LABELLED = re.compile(rf"\n(?:{words.LABEL})(?![规所中的列载])")
_CLAUSE_END = re.compile(r"[。；;！？\n，,：:]")

_MOST_BASES = 6
_LONGEST = 200


@dataclass(slots=True)
class Phrases:
    """What was found, by the position in the document of the title that ends a phrase."""

    begins: dict[int, int] = field(default_factory=dict)  # where its phrase begins
    # "《C》和《A》附件所列的《B》" may speak of the annexes of both: 《C》 is not certain
    shared: set[int] = field(default_factory=set)


@dataclass(frozen=True, slots=True)
class _Head:
    start: int
    end: int
    title: bool


def reduce(text: Layout) -> Phrases:
    """Take the words out of ``text`` that only describe a title or a list."""

    text.without([match.span("words") for match in _GROUP_WORDS.finditer(text.masked)])
    found = _Reduction(text.masked)
    dropped = found.run()
    phrases = Phrases(
        {text.origin[start]: text.origin[opens] for start, opens in found.begins.items()},
        {text.origin[start] for start in found.shared},
    )
    text.without(dropped)
    return phrases


class _Reduction:
    def __init__(self, masked: str) -> None:
        self._masked = masked
        self._heads = sorted(
            (
                _Head(match.start(), match.end(), pattern is words.TITLE)
                for pattern in (words.TITLE, _GROUP_HEAD)
                for match in pattern.finditer(masked)
            ),
            key=lambda head: head.start,
        )
        self.begins: dict[int, int] = {}
        self.shared: set[int] = set()

    def run(self) -> list[tuple[int, int]]:
        dropped: list[tuple[int, int]] = []
        for index, head in enumerate(self._heads):
            opens = self._opens(index)
            if opens is not None:
                self.begins[head.start] = opens
                while dropped and dropped[-1][0] >= opens:
                    dropped.pop()
                dropped.append((opens, head.start))
            if not head.title and (span := self._appended(index)) is not None:
                dropped.append(span)
        return dropped

    def _opens(self, index: int) -> int | None:
        """Where the words begin that describe a head."""

        start = self._heads[index].start
        if index and self._heads[index - 1].title:
            end = self._heads[index - 1].end
            if start - end <= _LONGEST and (opens := self._tied(index, end, start)) is not None:
                return opens
        return self._led(index)

    def _tied(self, index: int, end: int, start: int) -> int | None:
        gap = _Gap(self._masked, end, start)
        if (opens := self._founds(index, gap)) is not None:
            return opens
        for match in (gap.match(_COORDINATE), gap.match(_ISSUED, lined=True)):
            # "《A》附件1和附件2所列的《B》" is not a pair
            if match is not None and _ANOTHER.match(match.group("words")):
                return gap.position(match)
        if gap.labelled:
            return None
        dates = gap.match(_DATES)
        if dates or gap.match(_HOLDS):
            holder = self._heads[index - 1].start
            self._share(index - 1)
            opens = self.begins.get(holder, holder)
            return opens - 1 if dates and _AT.search(self._masked, 0, opens) else opens
        match = gap.match(_COORDINATE)
        return gap.position(match) if match else None

    def _founds(self, index: int, gap: _Gap) -> int | None:
        """Where "根据《A》和《C》制定的" begins."""

        ties = ((_FOUNDS, words.ROLE), (_FOUNDS, _THAN), (_COMPARED, _WITH))
        leads = [lead for tie, lead in ties if not gap.labelled and gap.match(tie)]
        for first in range(index - 1, max(-1, index - 1 - _MOST_BASES), -1) if leads else ():
            begin = self._heads[first].start
            before = self._masked[max(0, begin - 12) : begin]
            role = next((found for lead in leads if (found := lead.search(before))), None)
            if role is not None and _ENDS.search(before) is None:
                opens = max(0, begin - 12) + role.start()
                window = max(0, opens - 60)
                text = self._masked[window:opens]
                body = _BODY.search(text) or _BODY_AFTER.search(text)
                return window + body.start("by") if body else opens
            previous = self._heads[first - 1] if first else None
            if previous is None or not words.JOINER.fullmatch(self._masked, previous.end, begin):
                break
        return None

    def _led(self, index: int) -> int | None:
        """The words between "废止" and its object. Without a line break in them the sentence
        can be read as it is, unless they describe a list."""

        head = self._heads[index]
        gap = _Gap(self._masked, max(0, head.start - _LONGEST // 2), head.start)
        match = _LEADS.search(gap.flat)
        if match is None:
            return None
        opens = gap.position(match)
        between = self._masked[opens : head.start]
        if between[0] == "\n":
            # "《A》同时废止" may end a line, and "市财政局印发的《B》" begin the next
            lead = _CLAUSE_END.split(self._masked[max(0, opens - _LONGEST) : opens])[-1]
            if not (_ISSUE_ONLY.fullmatch(match.group("words")) and _BARE_END.fullmatch(lead)):
                return None
            return opens + 1
        return opens if "\n" in between or not head.title else None

    def _appended(self, index: int) -> tuple[int, int] | None:
        """ "《A》和下列文件", then "1.《B》": the list goes on from 《A》."""

        head = self._heads[index]
        mark = _GROUP_MARK.match(self._masked, head.end)
        if mark is None or index == 0 or not self._heads[index - 1].title:
            return None
        opens = self.begins.get(head.start, head.start)
        if _AND.fullmatch(self._masked, self._heads[index - 1].end, opens) is None:
            return None
        return head.start, mark.end()

    def _share(self, holder: int) -> None:
        for index in range(holder, 0, -1):
            previous, item = self._heads[index - 1], self._heads[index]
            between = self._masked[previous.end : self.begins.get(item.start, item.start)]
            if (
                previous.start in self.shared
                or (lines.apart(between) and not _GOES_ON.match(between))
                or not words.JOINER.fullmatch(between)
            ):
                break
            self.shared.add(previous.start)


class _Gap:
    """The text between two heads, read without its line breaks."""

    def __init__(self, masked: str, begin: int, end: int) -> None:
        text = masked[begin:end]
        self._begin = begin
        self._kept = [index for index, mark in enumerate(text) if mark != "\n"]
        self.flat = text.replace("\n", "")
        self.labelled = _LABELLED.search(text) is not None
        closed = _LINE_CLOSED.match(text)
        # the line break after a complete item is the one that separates two items
        self._break = closed.end() - 1 if closed else None

    def match(self, pattern: re.Pattern[str], *, lined: bool = False) -> re.Match[str] | None:
        if not lined or self._break is None:
            return pattern.fullmatch(self.flat)
        return pattern.fullmatch(f"{self.flat[: self._break]}\n{self.flat[self._break :]}")

    def position(self, match: re.Match[str]) -> int:
        """Where the words of a match begin, with a line break in front of them."""

        start = match.start("words")
        if len(match.string) > len(self.flat):
            assert self._break is not None
            if start > self._break:
                start -= 1
            if start == self._break:
                return self._begin + self._break + 1
        return self._begin + (self._kept[start - 1] + 1 if start else 0)
