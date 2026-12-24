"""How much of a document a repeal takes, when brackets or a clause after the title say so.

"《A》" with "仅限第三条" in brackets ends one article, not 《A》. The number, the year and the
body that brackets give as well only say which document it is and are not read here. A
limit that is not understood leaves the repeal undecided; it is never passed over.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass

from app.policy_intelligence.fact_extraction import repeal_words as words

_LIMIT = r"(?:(?:仅仅|仅|只)(?:限于?|是)?|限于?)"
_ACT = r"(?:废止|废除|停止执行|涉及|针对|指|包括|对|就)"
_ENDED = r"(?:予以|同时|即行|自行|被)?(?:废止|废除|失效|作废|停止执行|不再执行)"
_ONLY_A_PART = re.compile(
    rf"\s*+(?:(?:其中|本次|此次|但|以上|上述)\s*+)?(?P<all>(?:均|都|皆)\s*+)?(?P<only>{_LIMIT}\s*+)?"
    rf"(?P<act>{_ACT}\s*+)?(?:其中?的?\s*+)?(?P<part>{words.PARTS})\s*+(?:的?(?:内容|部分)\s*+)?(?P<ended>{_ENDED})?\s*+"
)
_OPENS = re.compile(
    rf"\s*+(?:(?P<stop>[。；;])|[，,：:])?\s*+(?:其中|本次|此次|但|以上|上述)?\s*+(?:均|都|皆)?\s*+"
    rf"(?=(?:仅仅|仅|只)(?:限|废止|{words.PIECE})|限(?:于|{words.PIECE}))"
)
_CLAUSE = re.compile(r"[^，,。；;！!？?\n]*")
_BRACKET = re.compile(r"[（(](?P<n>(?:[^（）()]|[（(][^（）()]{0,80}[）)]){0,200}+)[）)]")
_SPACE = re.compile(r"[^\S\n]*+")
_SEGMENT = re.compile(r"[^，,；;。]+")
_PART = re.compile(words.PARTS)
# "第三条除外", "除第三条外", "保留第三条", "第三条继续有效"
_EXEMPT = re.compile(
    r"除外|不在此限|不受此限|除[^，,；;]{1,60}外|保留|不含|不包括|不废止|不予废止|继续(?:有效|执行|适用)|仍然?(?:有效|执行|适用)"
)
_STAYS = re.compile(
    r"[不未](?:予|作|再)?废止|继续(?:有效|执行|适用)|仍然?(?:有效|执行|适用)|^保留$"
)
_LESS = re.compile(r"[仅只](?![供存])|限于|部分|除|其中|个别")
# "局部废止" is not "废止": what ends is said in words that are not understood
_ENDS = re.compile(r"废止|废除|失效|作废|停止执行|不再执行")
_ALL_ENDS = re.compile(
    rf"(?:[\s\d自于从起年月日拟现将已]|全文|全部|整体|一并)*+(?:{_ENDED})(?:日期[^，,；;。]*)?\s*+"
)
_NOT_SAID = re.compile(r"范围(?:另|待|未|尚)")
# which version it is, what it is called, or that the annexes belong to it
_WHICH = re.compile(
    r"已|^\s*附件[一二三四五六七八九十\d]*+[：:]|修订|修正|修改|印发|公布|发布|颁布|简称|统称|[供见]|^\s*(?:含|包括|连同|及其?|和)附"
    r"|(?:全文|全部|整体)"
)


@dataclass(frozen=True, slots=True)
class Bounds:
    """What is said of the scope: a part, or words that make the whole uncertain."""

    parts: str | None = None
    doubtful: bool = False
    every: bool = False  # "均仅限第三条": said of every document before it
    end: int = 0  # where the words end


def notes(text: str) -> Iterator[re.Match[str]]:
    """The brackets of ``text``, each with the brackets inside it."""

    return _BRACKET.finditer(text)


def exempts(note: str) -> bool:
    """Whether a bracket keeps something of the document out of the repeal."""

    return any(
        _EXEMPT.search(one.group(0)) and _PART.search(one.group(0))
        for one in _SEGMENT.finditer(note)
    )


def noted(note: str) -> Bounds | None:
    """What the brackets after a title say of the scope."""

    for bracket in notes(note):
        if (bounds := _read(bracket.group("n"))) is not None:
            return bounds
    return None


def limits(line: str) -> bool:
    """Whether a line below a title may say that less than all of it is meant."""

    return _PART.search(line) is not None and any(
        _read(one.group(0)) is not None for one in _SEGMENT.finditer(line)
    )


def following(text: str, position: int) -> Bounds | None:
    """What stands behind an object or a predicate: "废止《A》, 仅限第三条"."""

    space = _SPACE.match(text, position)
    assert space is not None
    if found := _BRACKET.match(text, space.end()):
        bounds, end = _read(found.group("n")), found.end()
    elif (opening := _OPENS.match(text, position)) is not None:
        clause = _CLAUSE.match(text, opening.end())
        assert clause is not None
        said = text[opening.start() : clause.end()].lstrip(" \n，,：:。；;")
        bounds, end = _read(said), clause.end()
        if opening.group("stop") and bounds is not None and bounds.parts is None:
            return None  # a sentence of its own may limit something else
    else:
        return None
    return None if bounds is None else Bounds(bounds.parts, bounds.doubtful, bounds.every, end)


def _read(said: str) -> Bounds | None:
    parts: list[re.Match[str]] = []
    doubtful = False
    for one in _SEGMENT.finditer(said):
        if only := _only_a_part(said, one):
            parts.append(only)
        else:
            doubtful = doubtful or _leaves_doubt(one.group(0))
    if parts:
        every = any(only.group("all") is not None for only in parts)
        return Bounds(said[parts[0].start("part") : parts[-1].end("part")].strip(), every=every)
    return Bounds(doubtful=True) if doubtful else None


def _only_a_part(said: str, one: re.Match[str]) -> re.Match[str] | None:
    only = _ONLY_A_PART.fullmatch(said, one.start(), one.end())
    if only is None or _NOT_SAID.search(one.group(0)):
        return None
    # "《A》" with "附件1" may say where 《A》 is found
    stated = only.group("only") or only.group("act") or only.group("ended")
    return only if stated or not one.group(0).strip().startswith("附") else None


def _leaves_doubt(segment: str) -> bool:
    """Whether words that name no part may still take something out of the repeal."""

    if _NOT_SAID.search(segment):
        return True
    if _STAYS.search(segment) and not _PART.search(segment):
        return True
    if _EXEMPT.search(segment) or _WHICH.search(segment):
        return False
    if _LESS.search(segment) or _PART.search(segment):
        return True
    return _ENDS.search(segment) is not None and _ALL_ENDS.fullmatch(segment) is None
