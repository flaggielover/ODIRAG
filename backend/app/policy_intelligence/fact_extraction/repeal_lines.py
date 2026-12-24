"""Titles listed with commas or one per line that share one predicate (WP-POL, E1, E2).

"现将《A》/《B》/《C》一并废止" is one statement over three lines. A line belongs to such a
list when it ends with the title it names and the next line begins with another one. What
opens the list decides the role of its first part: "现印发《A》, 《B》同时废止" repeals B only.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator, Sequence
from enum import Enum
from itertools import pairwise
from typing import Protocol, TypeVar

from app.policy_intelligence.fact_extraction import repeal_nouns as nouns
from app.policy_intelligence.fact_extraction import repeal_words as words

_OLD = r"(?:原(?:来的)?|旧)?"
_BLANK = r"[^\S\n]*+"
_NEXT = rf"\s*+(?:{words.LABEL}\s*+)?(?:(?:以及|及其|[和及与暨])\s*+)?{_OLD}\s*+"
_AFTER = rf"(?:{words.PARTS}|{_BLANK}{words.GROUP})?"
_CLOSED = rf"(?:{words.NOTE})*{_AFTER}"
# the end of a line of the list, up to the title that opens the next one
_BREAK = re.compile(rf"》{_CLOSED}{_BLANK}(?P<mark>[；;\n]){_NEXT}(?=《)")
# "废止" at the end of a line, with the titles below it
_OPENED = re.compile(
    rf"(?:{words.PREDICATE.pattern}){_BLANK}(?P<mark>\n){_NEXT}《{words.FILL}+》{_CLOSED}{_BLANK}"
    rf"(?:(?:以及|[和及与暨、]){_OLD}《{words.FILL}+》{_CLOSED}{_BLANK}){{0,100}}+"
    r"(?:$|[；;。\n，,、])"
)
_BETWEEN = re.compile(rf"(?:{_BLANK}{words.GROUP})?{_BLANK}[；;\n]{_NEXT}")
_ITEM = re.compile(
    rf"[\s、，,和及与暨]*+(?:{words.LABEL}\s*+)?{_OLD}\s*+《{words.FILL}+》{_CLOSED}\s*+"
)
_COMMA = re.compile(r"[，,]")
_LINE = re.compile(r"[。；;！!？?\n]")
_CLAUSE = re.compile(r"[，,：:]")
_COLON = re.compile(rf"[：:]\s*+(?:{words.LABEL}\s*+)?$")
_LEAD_LABEL = re.compile(rf"^\s*+{words.LABEL}\s*+")
# "现将", "市财政局印发的", "市财政局": the title that follows is what the sentence is about
_NEUTRAL = re.compile(rf"(?:(?:将|把|对|对于)\s*+{_OLD}|的|{words.AGENT})\s*+$")
_ISSUED = re.compile(
    r"(?:印发|发布|公布|颁布|下发|转发|制定|出台|修订|修改|附件?|抄送|抄报|题目|标题)"
    r"\s*+\d*\s*+(?:了|如下)?\s*+$"
)

# "2." and "市水务局印发的" before the title of a line, and what closes the line after it
_LINE_LEAD = re.compile(
    rf"[\s、，,；;。]*+(?:{words.LABEL}\s*+)?(?:[^《》，,。；\n]{{1,40}}?的)?\s*+"
)
_LINE_REST = re.compile(rf"(?:{_AFTER}){_BLANK}(?:[；;。，,、]|\n|$|(?=(?:原|旧)?《))")


class Item(Protocol):
    @property
    def start(self) -> int: ...

    @property
    def end(self) -> int: ...


ItemT = TypeVar("ItemT", bound=Item)
Parts = tuple[list[ItemT], list[ItemT]]  # the titles that share the predicate, and may share it


class Opening(Enum):
    LIST = "list"
    OTHER = "other"
    UNKNOWN = "unknown"


def breaks(masked: str) -> set[int]:
    """The positions where a line of such a list ends."""

    found = {match.start("mark") for match in _BREAK.finditer(masked)}
    for match in _OPENED.finditer(masked):
        before = masked[max(0, match.start() - 60) : match.start()]
        lead = _LINE.split(before)[-1]
        above = before[: len(before) - len(lead)].rstrip()
        # "本办法施行后" and a comma before "废止"
        said, comma, own = lead.rpartition("，")
        if comma and "》" not in said and words.PREDICATE.search(said) is None:
            lead = own
        if words.BARE.fullmatch(lead) and not above.endswith(("》", "）", ")", "号", "文件")):
            found.add(match.start("mark"))
    return found


def merged(spans: Iterable[tuple[int, int]], marks: set[int]) -> Iterator[tuple[int, int]]:
    """The sentences, with the lines of one list read as one sentence."""

    held: tuple[int, int] | None = None
    for start, end in spans:
        if held is not None and held[1] in marks:
            held = (held[0], end)
            continue
        if held is not None:
            yield held
        held = (start, end)
    if held is not None:
        yield held


def apart(between: str) -> bool:
    """Whether two titles stand on two lines of a list."""

    return _BETWEEN.fullmatch(between) is not None


def only_items(sentence: str) -> bool:
    """Whether a sentence is nothing but titles: "1.《A》"."""

    # one title at a time: a repeated group would try every way to divide the spaces
    position = 0
    while match := _ITEM.match(sentence, position):
        position = match.end()
    return 0 < position == len(sentence)


def bare_items(masked: str, position: int, items: Iterable[ItemT]) -> list[ItemT]:
    """The first of ``items`` that stand each on a line without words of its own."""

    found: list[ItemT] = []
    for item in items:
        if _LINE_LEAD.fullmatch(masked, position, item.start) is None:
            break
        position = nouns.end_of_part(masked, item.end)
        if _LINE_REST.match(masked, position) is None:
            break
        found.append(item)
    return found


def opening(masked: str, first: int) -> Opening:
    """What the words before the first title of a list make of it."""

    # "下列文件" with a colon may stand on the line above
    before = _COLON.sub("", masked[max(0, first - 400) : first])
    lead = _CLAUSE.split(_LINE.split(before)[-1])[-1]
    group = words.COLLECTIVE.search(lead)
    if group and not lead[group.end() :].strip():
        lead = lead[: group.start()]
    lead = _LEAD_LABEL.sub("", lead).strip()
    if (
        words.ROLE.search(lead)
        or words.USED.search(lead)
        or words.GOVERNED.match(lead)
        or _ISSUED.search(lead)
    ):
        return Opening.OTHER
    if lead.endswith("的") and words.APPLIED.search(lead):
        return Opening.UNKNOWN  # "各单位应当执行省交通厅印发的《A》"
    if words.BARE.fullmatch(lead) or _NEUTRAL.search(lead):
        return Opening.LIST
    return Opening.UNKNOWN


def subjects(chain: Sequence[ItemT], masked: str, own: Callable[[ItemT], bool]) -> Parts[ItemT]:
    """The titles that the predicate after the last of them is about."""

    segments = _segments(chain, masked)
    while len(segments) > 1 and all(own(item) for item in segments[0]):
        segments.pop(0)  # the document's own heading above the list
    if len(segments) == 1:
        return segments[0], []
    first, rest = segments[0], segments[1:]
    role = opening(masked, first[0].start)
    if role is Opening.LIST:
        return _flat(segments), []
    shared = 0 if _comma_only_first(segments, masked) else len(rest) - 1
    doubtful = _flat(rest[:shared])
    if role is Opening.UNKNOWN:
        doubtful = [*first, *doubtful]
    return _flat(rest[shared:]), doubtful


def objects(
    chain: Sequence[ItemT], masked: str, own_words: Callable[[ItemT], bool]
) -> Parts[ItemT]:
    """The titles after "废止" that share it: a last part that goes on with words of its own
    opens a new statement."""

    segments = _segments(chain, masked)
    if len(segments) == 1 or not own_words(segments[-1][-1]):
        return list(chain), []
    return segments[0], _flat(segments[1:-1])


def _comma_only_first(segments: list[list[ItemT]], masked: str) -> bool:
    """ "根据《甲》, 《A》/《B》同时废止": the comma ends what the first words govern."""

    marks = [
        _COMMA.search(masked[one[-1].end : two[0].start]) is not None
        for one, two in pairwise(segments)
    ]
    return marks[0] and not any(marks[1:])


def _segments(chain: Sequence[ItemT], masked: str) -> list[list[ItemT]]:
    segments = [[chain[0]]]
    for item in chain[1:]:
        between = masked[segments[-1][-1].end : item.start]
        if apart(between) or _COMMA.search(between):
            segments.append([item])
        else:
            segments[-1].append(item)
    return segments


def _flat(segments: Iterable[list[ItemT]]) -> list[ItemT]:
    return [item for segment in segments for item in segment]
