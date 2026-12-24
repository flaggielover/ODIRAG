"""The text of repeal statements without its layout (WP-POL, E1, E2, G6).

Spaces between Chinese words say nothing, and a line may end anywhere in a sentence. The
reader works on a text without them, in which every pattern has one spelling to match, and
``origin`` leads from there back to the document. Titles and brackets keep their length.

A line break stays unless it certainly falls inside a word or a phrase: most of them end a
heading, an item of a list or a sentence.
"""

from __future__ import annotations

import re
from bisect import bisect_left
from collections.abc import Iterable
from dataclasses import dataclass, field

from app.policy_intelligence.fact_extraction import repeal_words as words
from app.policy_intelligence.fact_extraction.patterns import _CONNECTIVE, _MOMENT_CLAUSE

_REACH = 14  # as many characters on each side of a line break as the longest word has
_WORD = re.compile(
    rf"{words.POINTER}{words.COUNT}?{words.DOCUMENTS}"
    rf"|{words.PREDICATE.pattern}|{words.LONG_WORDS}|{words.LONG_INTENT}|\d{{4}}年\d{{1,2}}月\d{{1,2}}日(?:起(?!草))?|\d+年|\d+月|\d+日(?:起(?!草))?"
    r"|第[一二三四五六七八九十百零〇\d]+[条款项章节编]|附件|附表|所[列附载]|后附|列明|载明"
    r"|根据|依据|依照|按照|印发|发布|公布|颁布|制定|出台|批准|同意|施行|实施|执行|试行|生效|下列|以下|如下|文件|清单|目录|名单|除外|不在此限|不受此限"
    rf"|以及|及其|本(?:实施)?{words.KIND}(?:(?:正式)?(?:施行|实施|执行|生效)(?:之?日|[后前时])?)?"
)
# what no line begins with, and what no line ends with
_NOT_FIRST = tuple("，,、。；;：:）)】〕.．")
_NOT_LAST = ("和", "及", "与", "暨", "（", "(")
# "《A》中关于" / "补贴的规定", "《A》" / "及其附件": the words that belong to a title
_TAIL = re.compile(rf"》(?:{words.NOTE})*(?P<tail>[^《》。；：！？]{{1,80}})")
_BELONGS = re.compile(rf"(?:{words.PARTS}|{words.GROUP})")
# at the head of a line "第三条" and "附件" may be a heading; a conjunction or a predicate after
# them shows that they are not
_NO_HEADING = re.compile(
    rf"(?:及其|以及|[和及与等中的]|(?:{words.PARTS})(?=$|[，,、。；;和及与]|以及|{words.WORDS}(?:{words.PREDICATE.pattern})))"
)
_ANNEX_END = re.compile(
    r"附[件表]\n\d|附[件表][\d一二三四五六七八九十]{1,3}\n[\d一二三四五六七八九十]{1,3}[.．、]"
)
# "1." / "《A》", "原" / "《A》"
_BEFORE_TITLE = re.compile(
    r"(?:原|旧|(?:^|[\n：:；;])(?:[（(]?[一二三四五六七八九十\d□]+[）)、.．]|[①-⑳]))(?P<mark>\n)(?=原?《)"
)
# "自2022年1月1日起" / "废止《A》": the line only says when
_WHEN = re.compile(
    r"(?:^|[\n。；;，,：:])(?:自|从|于|待|在|俟)[^《》。；，,：\n]{2,40}(?:起|后|时)(?P<mark>\n)"
)
# "待" / "新平台建成后": no line ends with a preposition
_LED = re.compile(r"(?:^|[\n，,。；;：:》])(?:待|自|从|俟|经|如|若|由|在|于|除)(?P<mark>\n)")
# "新平台建" / "成后" and "废止《A》": the moment is complete only with the line above
_OVER_LINES = re.compile(
    r"(?P<lead>[^《》。；;，,：:！？\n]{1,60})(?P<mark>\n)(?=(?P<rest>[^《》。；;，,：:！？\n]{1,60})[，,])"
)
_IF = re.compile(rf"(?:{words.LABEL})?(?:如果|如(?![下何期实皋东])|若(?!干)|一旦|倘|假如)")
_BEGUN = re.compile(rf"(?:{words.LABEL})?(?:待|自|从|俟|经)")
_ALONE = re.compile(r"[此平当那有随准定按]时|[稍日嗣尔]后|一起|本.*")  # adverbs, and "本办法施行后"
_EXCEPT = re.compile(rf"(?:{words.LABEL})?除(?!外)")
# "第三十条 与《A》": the space ends the number of the clause
_LABELLED = re.compile(r"(?:^|\n)[^\S\n]*+第[一二三四五六七八九十百零〇\d]+[条款项章节编][^\S\n]")
# "《A》自2022年" / "1月1日起废止": nothing but the words of the predicate in between
_TO_PREDICATE = re.compile(
    rf"》(?:{words.NOTE})*(?P<gap>[^《》。；！？]{{1,120}}?)(?={words.PREDICATE.pattern})"
)

# "建议" / "废止《A》", "不得" / "废止《A》"
_SWAYED = re.compile(rf"{words.SWAYING}(?P<mark>\n)")
# a line that begins with a predicate or has nothing but words that go with one
_ONWARD = re.compile(
    rf"\n(?=(?P<run>{words.LINE_WORDS}(?:\d{{4}}年(?:\d{{1,2}}月(?:\d{{1,2}}日)?)?起?)?{words.LINE_WORDS})(?:(?P<predicate>{words.PREDICATE.pattern})|\n))"
)

# "1.《A》" / "附件" / "2.《B》": the line in between may be a part of 《A》 or a heading
_LONE_PART = re.compile(
    rf"(?:原(?:来的)?|旧)?《{words.FILL}+》(?:{words.NOTE})*"
    r"(?P<line>\n(?=第[一二三四五六七八九十百零〇\d]+[条款项章节编]|附[件表录]|部分|个别|有关|相关)"
    rf"[^《》，,。；;：:！？\n]{{1,30}})(?=\n(?P<label>{words.LABEL})?(?P<next>(?:原(?:来的)?|旧)?《))"
)
_FIRST = re.compile(r"[（(]?(?:1|一|①)(?!\d)")
_NUMBERED = re.compile(r"[\d一二三四五六七八九十②-⑳]")


@dataclass(slots=True)
class Layout:
    masked: str
    origin: list[int]  # the position of each mark in the document, and the end of it
    joined: set[int] = field(default_factory=set)  # line breaks of the document that end nothing
    # titles by position in the document: a lone "附件" below one may limit its repeal to a
    # part, and a title below the line may stand under a heading
    parted: set[int] = field(default_factory=set)
    headed: set[int] = field(default_factory=set)
    written: str = ""  # the same marks as they are in the document, once the text is final

    def place(self, start: int, end: int) -> tuple[int, int]:
        """The positions of a part of the text in the document."""

        return self.origin[start], max(self.origin[start], self.origin[end - 1] + 1)

    def at(self, position: int) -> int:
        """Where a position of the document is in the text, or what follows it there."""

        return bisect_left(self.origin, position)

    def without(self, dropped: Iterable[tuple[int, int]]) -> None:
        """Take the spans out of the text; they are in order and do not overlap."""

        pieces: list[str] = []
        origin: list[int] = []
        done = 0
        for start, end in dropped:
            pieces.append(self.masked[done:start])
            origin += self.origin[done:start]
            self.joined |= {
                self.origin[index] for index in range(start, end) if self.masked[index] == "\n"
            }
            done = end
        self.masked = "".join((*pieces, self.masked[done:]))
        self.origin = origin + self.origin[done:]


def layout(masked: str) -> Layout:
    """``masked`` without spaces between words, empty lines and the line breaks inside a word."""

    origin: list[int] = []
    kept = {match.end() - 1 for match in _LABELLED.finditer(masked)}
    for index, mark in enumerate(masked):
        if mark == "\n" and origin and masked[origin[-1]] == "\n":
            continue
        if mark == "\n" or not mark.isspace() or index in kept:
            origin.append(index)
    found = Layout("".join(masked[index] for index in origin), [*origin, len(masked)])
    found.without((index, index + 1) for index in _inside_words(found.masked))
    _without_lone_parts(found)
    for find in (_inside_phrases, _before_predicates):
        found.without((index, index + 1) for index in find(found.masked))
    return found


def _without_lone_parts(text: Layout) -> None:
    """Take out the lines that may be a part of the title above them or a heading.

    Numbers that go on below the line show that the list does; "1." begins another list, so
    the line is a heading and stays.
    """

    dropped = []
    for match in _LONE_PART.finditer(text.masked):
        label = match.group("label") or ""
        if words.ENDING.search(match.group("line")) or _FIRST.match(label):
            continue
        text.parted.add(text.origin[match.start()])
        if _NUMBERED.match(label) is None:
            text.headed.add(text.origin[match.start("next")])
        dropped.append(match.span("line"))
    text.without(dropped)


def _inside_words(masked: str) -> list[int]:
    inside = []
    for match in re.finditer(r"\n", masked):
        at = match.start()
        left = masked[max(0, at - _REACH) : at].replace("\n", "")
        if left.endswith(_NOT_LAST) or masked.startswith(_NOT_FIRST, at + 1):
            inside.append(at)
            continue
        joined = left + masked[at + 1 : at + 1 + _REACH].replace("\n", "")
        if any(word.start() < len(left) < word.end() for word in _WORD.finditer(joined)):
            inside.append(at)
    return inside


def _inside_phrases(masked: str) -> list[int]:
    inside = {match.start("mark") for match in _BEFORE_TITLE.finditer(masked)}
    onward = _before_lines_of_a_predicate(masked)
    # "予以" / "废止": the whole line is a part of the predicate
    inside |= {match.end("run") for match in _ONWARD.finditer(masked)} & onward
    for ends in (_WHEN, _SWAYED):
        inside |= {match.start("mark") for match in ends.finditer(masked)} & onward
    inside |= {match.start("mark") for match in _LED.finditer(masked)}
    inside |= {match.start("mark") for match in _OVER_LINES.finditer(masked) if _goes_over(match)}
    return sorted(inside | _inside_tails(masked))


def _goes_over(match: re.Match[str]) -> bool:
    """Whether two lines are one clause that names a moment, a condition or an exception."""

    lead, rest = match.group("lead", "rest")
    if re.match(words.LABEL, rest) or _CONNECTIVE.fullmatch(rest) or _ALONE.fullmatch(rest):
        return False
    if _MOMENT_CLAUSE.match(lead + rest) and (
        _BEGUN.match(lead) or _MOMENT_CLAUSE.match(rest) is None
    ):
        return True
    return bool(_IF.match(lead) or (_EXCEPT.match(lead) and rest.endswith("外")))


def _inside_tails(masked: str) -> set[int]:
    """The line breaks in the words that belong to a title: "《A》中关于" / "补贴的规定"."""

    inside: set[int] = set()
    for match in _TAIL.finditer(masked):
        tail = match.group("tail")
        marks = [index for index, mark in enumerate(tail) if mark == "\n"]
        flat = tail.replace("\n", "")
        belongs = _BELONGS.match(flat) if marks else None
        heading = masked[match.end() : match.end() + 1] in ("：", ":")
        heading = heading or _NO_HEADING.match(flat) is None
        if belongs is None or (marks[0] == 0 and heading):
            continue
        # a mark is inside when text of the phrase follows it; "附件" / "2015年" is not one number
        begin = match.start("tail")
        inside |= {
            begin + index
            for order, index in enumerate(marks)
            if index - order < belongs.end() and not _annex_ends(masked, begin + index)
        }
    return inside


def _annex_ends(masked: str, mark: int) -> bool:
    """Whether the line break stands between "附件二" and "2.《B》"."""

    near = _ANNEX_END.search(masked, max(0, mark - 5), mark + 5)
    return near is not None and near.start() < mark < near.end()


def _before_lines_of_a_predicate(masked: str) -> set[int]:
    """The line breaks from which only words of a predicate, on any number of lines, lead to it."""

    onward: set[int] = set()  # read from the last line up, so that each is read once
    for match in reversed(list(_ONWARD.finditer(masked))):
        if match.group("predicate") or match.end("run") in onward:
            onward.add(match.start())
    return onward


def _before_predicates(masked: str) -> list[int]:
    inside = []
    for match in _TO_PREDICATE.finditer(masked):
        gap = match.group("gap")
        # a line that is complete without the one above is left to the reader of the sentence
        broken = "\n" in gap and words.BARE.fullmatch(gap.rsplit("\n", 1)[1]) is None
        if broken and words.GAP.fullmatch(gap.replace("\n", "")):
            begin = match.start("gap")
            inside += [begin + index for index, mark in enumerate(gap) if mark == "\n"]
    return inside
