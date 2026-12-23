"""Noun phrases that end with a title, read before the sentence is (WP-POL, E1, E2).

In "《A》附件所列的《B》", "根据《A》制定的《B》" and "市财政局印发的《B》" the words before 《B》
only say which document it is, and 《A》 is not what the sentence is about. They are blanked
out, so that every order of the sentence and every kind of list meets the bare 《B》 and
needs no rule of its own for them.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from app.policy_intelligence.fact_extraction import repeal_lines as lines
from app.policy_intelligence.fact_extraction import repeal_words as words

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
# after a comma or on a new line only the words of an issue do: "执行市财政局印发的《B》" does not
_ISSUED = re.compile(
    rf"{_CLOSED}[^\S\n]*+(?:[，,；;]\s*+|\n\s*+)(?:{words.LABEL}\s*+)?(?:(?:以及|[及和与暨])\s*+)?"
    rf"(?!{_INSIDE}{{0,30}}?(?:执行|适用|按|根据|依据|依照|参照|遵照|沿用|采用|贯彻|落实))"
    rf"(?P<words>{_NO_EVENT}{_ISSUE})"
)

_MOST_BASES = 6


@dataclass(slots=True)
class Phrases:
    masked: str
    begins: dict[int, int] = field(default_factory=dict)  # where the phrase of a title begins
    holders: set[int] = field(default_factory=set)  # titles that only qualify another one
    # "《C》和《A》附件所列的《B》" may speak of the annexes of both: 《C》 is not certain
    shared: set[int] = field(default_factory=set)


def reduced(masked: str, spans: Sequence[tuple[int, int]]) -> Phrases:
    """The text with the words blanked out that only describe a title; ``spans``: the titles."""

    found = Phrases(masked)
    pieces: list[str] = []
    done = 0
    for index in range(1, len(spans)):
        (begin, end), (start, _) = spans[index - 1], spans[index]
        if start - end > 200:
            continue
        if role := _founds(masked, spans, index):
            opens, first = role
            found.holders.update(item[0] for item in spans[first:index])
        elif match := _described(masked, end, start):
            opens = match.start("words")
        elif _HOLDS.fullmatch(masked, end, start):
            opens = found.begins.get(begin, begin)
            found.holders.add(begin)
            _share(found, spans, index - 1)
        elif match := _COORDINATE.fullmatch(masked, end, start):
            opens = match.start("words")
        else:
            continue
        found.begins[start] = opens
        pieces += [masked[done : max(done, opens)], " " * (start - max(done, opens))]
        done = start
    found.masked = "".join((*pieces, masked[done:]))
    return found


def _founds(masked: str, spans: Sequence[tuple[int, int]], index: int) -> tuple[int, int] | None:
    """Where "根据《A》和《C》制定的" begins, and which title is the first in it."""

    end, start = spans[index - 1][1], spans[index][0]
    ties = ((_FOUNDS, words.ROLE), (_COMPARED, _WITH))
    leads = [lead for tie, lead in ties if tie.fullmatch(masked, end, start)]
    if not leads:
        return None
    for first in range(index - 1, max(-1, index - 1 - _MOST_BASES), -1):
        begin = spans[first][0]
        before = masked[max(0, begin - 12) : begin]
        role = next((found for lead in leads if (found := lead.search(before))), None)
        if role is not None and _ENDS.search(before) is None:
            opens = max(0, begin - 12) + role.start()
            window = max(0, opens - 60)
            body = _BODY.search(masked[window:opens])
            return (window + body.start("by") if body else opens), first
        if first == 0 or not words.JOINER.fullmatch(masked, spans[first - 1][1], begin):
            break
    return None


def _described(masked: str, end: int, start: int) -> re.Match[str] | None:
    """ "和市财政局印发的": what describes the second of two titles, and names no place."""

    match = _COORDINATE.fullmatch(masked, end, start) or _ISSUED.fullmatch(masked, end, start)
    return match if match and _ANOTHER.match(masked, match.start("words"), start) else None


def _share(found: Phrases, spans: Sequence[tuple[int, int]], holder: int) -> None:
    for index in range(holder, 0, -1):
        previous, item = spans[index - 1], spans[index]
        between = found.masked[previous[1] : item[0]]
        if (
            previous[0] in found.shared
            or lines.apart(between)
            or not words.JOINER.fullmatch(between)
        ):
            break
        found.shared.add(previous[0])
