"""Repeal statements read as events: who is repealed, by which words, when (WP-POL).

A sentence is read around its predicate ("废止", "不再执行", ...). The arguments may stand
before it, after it, in a coordination, in a list below it, or be named again by "该办法"
and "上述文件". Three outcomes are kept apart for every title of the sentence:

* a repeal, when the words between the title and the predicate are all understood;
* no repeal, when they are understood to say something else: a negation, a legal basis,
  a thing the document grants, the document applied instead;
* ``UNCLEAR``, when the sentence speaks of an ending and the title may be meant, but the
  words are not understood. It never decides a status, and it is never dropped (E8).
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace

from app.policy_intelligence.fact_extraction import repeal_lines as lines
from app.policy_intelligence.fact_extraction import repeal_nouns as nouns
from app.policy_intelligence.fact_extraction import repeal_scopes as scopes
from app.policy_intelligence.fact_extraction import repeal_words as words
from app.policy_intelligence.fact_extraction.context import ExtractionContext
from app.policy_intelligence.fact_extraction.repeal_layout import Layout, layout
from app.policy_intelligence.fact_extraction.repeal_phrases import reduce
from app.policy_intelligence.fact_extraction.values import normalize_title
from app.policy_intelligence.models import EffectModality

# "《A》" and "一并废止" on the next line are one sentence; "废止《B》" there is another one.
# Blank lines are read once (possessive): they are common, and trying every way to divide
# them takes time that grows with a power of their number.
_SENTENCE = re.compile(
    rf"(?:(?<=[，,、])\s*\n|[^。；;！!？?\n]|\n(?=(?:{words.LINE_BARE})[，,]?{words.LINE_WORDS}"
    rf"(?:{words.PREDICATE.pattern})(?![^。；，,\n]{{0,40}}《)))+"
)
_ENDS_WITH_TITLE = re.compile(r"》[^，,。；：:]{0,4}\s*+$")
_UNFINISHED = tuple("，,、和及与暨")
_CLAUSE_EDGE = re.compile(r"[，,：:]")
_ISSUING_NOTICE = re.compile(
    r"^关于(?:联合)?(?:印发|发布|公布|颁布|下发|出台|转发)\s*+[〈<《](?P<t>[^〈〉<>《》]{2,80})[〉>》]"
)
_REPEALING_TITLE = re.compile(
    r"(?:废止|废除|停止执行)\s*+[〈<《](?P<t>[^〈〉<>《》]{2,80})[〉>》](?P<rest>[^，。]{0,12})"
)
_PART_OF = re.compile(r"部分|有关|个别|第.{1,6}条")
_ACT_OF_REPEAL = re.compile(
    r"《(?P<lead>[^《》〈〉<>\n]{0,40}?)(?:废止|废除|停止执行|宣布失效)\s*+[〈<《]"
    r"(?P<t>[^〈〉<>《》\n]{2,80})[〉>》](?P<rest>[^《》\n]{0,40})》"
)
_NOT_AN_ACT = re.compile(r"建议|请示|提案|草案|征求|意见|说明|解读")
_OMITTED = re.compile(r"\s*+(?:第?[一二三四五六七八九十\d]+[、.．]\s*+)?(?:现|决定|自|从|予以|即)")
_TERM_OVER = {"届满", "期满", "到期"}
# a longer quotation would repeat a whole list for each of its documents
_SENTENCE_START = re.compile(r"[^。；;！!？?\n]*$")
_SENTENCE_REST = re.compile(r"[^。；;！!？?\n]{0,200}")
_LONGEST_QUOTE = 1000
# what is asked of the words next to a title or a predicate is asked of this many characters:
# reading a whole clause again for each of its titles takes time that grows with the square
_NEAR = 400
_TO_MARK = re.compile(r"[^，,。；]*")


@dataclass(frozen=True, slots=True)
class Target:
    """A 《title》 with the brackets after it; ``title`` is as written."""

    title: str
    start: int
    end: int
    former: bool = False
    note: str = ""
    parts: str | None = None
    doubtful: bool = False  # whether all of it ends is not certain
    reach: int = 0  # the end of the words that limit the scope


@dataclass(frozen=True, slots=True)
class RepealStatement:
    target: Target
    start: int  # of the quotation
    end: int
    layout: Layout
    anchor: int  # what the sentence says before this position gives the moment
    finish: int  # the exceptions follow this position
    wording: EffectModality | None = None  # decided by the words; None: by the moment
    dated: re.Match[str] | None = None
    event: str | None = None
    carved: tuple[int, int] | None = None
    heading: tuple[int, int] | None = None  # quoted as well when it is far from the target
    opens: int = 0  # where the sentence of the anchor begins
    near: int = 0  # how far back in it the moment and the exceptions are looked for


@dataclass(frozen=True, slots=True)
class _Predicate:
    start: int
    end: int
    clause: int  # where its clause begins


@dataclass(frozen=True, slots=True)
class _Reading:
    """What the words around a predicate say about the way it is meant."""

    wording: EffectModality | None = None
    dated: re.Match[str] | None = None
    event: str | None = None
    carved: tuple[int, int] | None = None
    parts: str | None = None


_Result = tuple[list[RepealStatement], set[int]]  # the repeals, and the titles understood
_UNCLEAR = _Reading(EffectModality.UNCLEAR)


def repeal_statements(ctx: ExtractionContext) -> list[RepealStatement]:
    """Every repeal statement in text order; an unclear one only where no clear one names
    the same document."""

    reader = _Reader(ctx)
    read = (item for sentence in reader.sentences() for item in reader.read(*sentence))
    found = [reader.placed(item) for item in read]
    found.extend(reader.titled())
    clear = {
        normalize_title(item.target.title)
        for item in found
        if item.wording in {None, EffectModality.REPORTED} and item.target.parts is None
    }
    kept = [
        item
        for item in found
        if item.wording is not EffectModality.UNCLEAR
        or normalize_title(item.target.title) not in clear
    ]
    return sorted(kept, key=lambda item: (item.target.start, item.start))


class _Reader:
    def __init__(self, ctx: ExtractionContext) -> None:
        self._ctx = ctx
        text = layout(words.mask(ctx.text))
        self._phrases = reduce(text)
        text.written = "".join(ctx.text[index] for index in text.origin[:-1])
        self._layout = text
        self._joined_marks = sorted(text.joined)
        self._masked = text.masked  # all positions are in this text, until ``placed``
        self._breaks = lines.breaks(self._masked)
        edges = {edge.end() for edge in _CLAUSE_EDGE.finditer(self._masked)}
        self._edges = sorted(edges | {position + 1 for position in self._breaks})
        self._names = _short_names(ctx.text)
        self._targets = [self._target(match) for match in words.TITLE.finditer(self._masked)]
        self._starts = [item.start for item in self._targets]
        self._by_mark = {self._masked.index("《", item.start): item for item in self._targets}
        self._commas = [edge.start() for edge in _CLAUSE_EDGE.finditer(self._masked)]
        self._cues: dict[tuple[re.Pattern[str], int], tuple[int, list[re.Match[str]]]] = {}
        self._lists = nouns.ListsAfter(self._masked)
        self._until = 0  # the end of the sentence being read
        self._listed = 0  # the text up to here was read as the items of a list
        self._recent: list[Target] = []  # the documents the latest sentences named
        self._earlier: list[Target] = []  # those of the sentence before them
        self._open: list[Target] = []  # the titles just above, with nothing said of them
        self._latest: tuple[list[Target], int] = ([], 0)  # those of the last sentence, its end
        self._listing = False  # the latest sentence was an item of a list
        self._joined_to: dict[int, set[int]] = {}  # by the first title of a list
        self._partly: set[int] = set()  # listed with words that name less than all of it
        self._strayed: set[int] = set()  # listed below a line that is not understood
        self._doubtful: set[int] = set()  # the titles above a predicate that may share it

    def sentences(self) -> Iterator[tuple[int, int]]:
        spans = (match.span() for match in _SENTENCE.finditer(self._masked))
        for start, end in lines.merged(spans, self._breaks):
            if words.ENDING.search(self._masked, start, end) or "《" in self._masked[start:end]:
                yield start, end

    def read(self, start: int, end: int) -> list[RepealStatement]:
        first, last = (bisect_left(self._starts, position) for position in (start, end))
        inside = self._targets[first:last]
        self._doubtful, self._until, self._weighed = set(), end, 0
        self._cues.clear()
        found: list[RepealStatement] = []
        if words.ENDING.search(self._masked, start, end) and end > self._listed:
            found = self._stated(inside, start, end)
        found.extend(self._noted(inside, _starts(item.target for item in found), start, end))
        self._remember(inside, start, end)
        return [item for item in found if item.target.title]

    def _noted(
        self, inside: list[Target], said: set[int], start: int, end: int
    ) -> Iterator[RepealStatement]:
        for item in inside:
            if item.start not in said and _noted_as_ended(item):
                yield self._unclear(item, start, end)

    def _stated(self, inside: list[Target], start: int, end: int) -> list[RepealStatement]:
        """What the predicates say, and the titles that may be meant without being read."""

        found: list[RepealStatement] = []
        explained: set[int] = set()  # the titles whose role was understood
        for predicate in self._predicates(start, end):
            items, understood = self._around(predicate, inside, start, end)
            found.extend(items)
            explained |= understood
            if not items and not understood:
                self._doubt_subjects(predicate, inside)
                self._doubt_objects(predicate, inside)
                found.extend([] if inside else self._carried(predicate, start))
        found = found or self._unread_list(start, end)
        explained -= self._doubtful - _starts(item.target for item in found)
        found.extend(self._unexplained(inside, explained, start, end))
        return found

    def _unexplained(
        self, inside: list[Target], explained: set[int], start: int, end: int
    ) -> Iterator[RepealStatement]:
        """The titles that may be meant; "废止、修改《A》、《B》" says of B what it says of A."""

        latest: Target | None = None
        for item in inside:
            if item.start in explained:
                continue
            between = self._masked[latest.end : item.start] if latest else "\n"
            shares = "\n" not in between and words.JOINER.fullmatch(between) is not None
            if part := self._part_revoked(item, start, end):
                latest = item
                yield part
            elif shares or item.start in self._doubtful or self._may_end(item, start, end):
                latest = item
                yield self._unclear(item, start, end)

    def _remember(self, inside: list[Target], start: int, end: int) -> None:
        """What "上述文件" may point back to: "1.《A》" and "2.《B》" are one list."""

        named = [item for item in inside if not self._is_subject(item)]
        whole = bool(inside) and named == inside
        bare = whole and _ENDS_WITH_TITLE.search(self._masked, max(start, end - 80), end)
        if bare:
            self._open.extend(named)  # in place: a copy for each line is quadratic
        else:
            self._open = []
        self._latest = (named, end)
        if not named:
            return
        listing = lines.only_items(self._masked[start:end])
        if listing and self._listing:
            self._recent.extend(named)
        else:
            self._earlier, self._recent = self._recent, named
        self._listing = listing

    def placed(self, found: RepealStatement) -> RepealStatement:
        """The statement with the positions of the document."""

        origin, (begin, end) = self._layout.origin, self._layout.place(
            found.target.start, found.target.end
        )
        anchor = self._phrases.begins.get(origin[found.anchor], origin[found.anchor])
        opens = self._ctx.sentence_start(anchor)
        while (last := self._joined_before(opens)) is not None:
            opens = self._ctx.sentence_start(last)
        start, stop = self._layout.place(*self._to_quote(found))
        return replace(
            found,
            target=replace(found.target, start=begin, end=end),
            start=start,
            end=stop,
            anchor=anchor,
            finish=origin[found.finish - 1] + 1,
            carved=found.carved and self._layout.place(*found.carved),
            heading=found.heading and self._layout.place(*found.heading),
            opens=opens,
            near=origin[max(0, found.anchor - _NEAR)],
        )

    def _to_quote(self, found: RepealStatement) -> tuple[int, int]:
        """Words that decide nothing are quoted with their sentence, which shows why:
        "《A》被废止的日期另行确定"."""

        if found.wording not in {EffectModality.UNCLEAR, EffectModality.REPORTED}:
            return found.start, found.end
        before = _SENTENCE_START.search(self._masked, max(0, found.start - _NEAR), found.start)
        after = _SENTENCE_REST.match(self._masked, found.end)
        return before.start() if before else found.start, after.end() if after else found.end

    def _joined_before(self, opens: int) -> int | None:
        """The line break that made ``opens`` the start of a line, if it ends nothing."""

        index = bisect_left(self._joined_marks, opens)
        if index == 0:
            return None
        mark = self._joined_marks[index - 1]
        kept = bisect_left(self._layout.origin, opens)
        return None if kept and self._layout.origin[kept - 1] > mark else mark

    def _raw(self, start: int, end: int) -> str:
        """The words of the document between two positions of the text that is read."""

        return self._ctx.text[slice(*self._layout.place(start, end))] if start < end else ""

    # --- the predicate and its arguments ------------------------------------------------ #
    def _predicates(self, start: int, end: int) -> Iterator[_Predicate]:
        for match in words.PREDICATE.finditer(self._masked, start, end):
            clause = self._clause_start(match.start(), start)
            yield _Predicate(match.start(), match.end(), clause)

    def _around(self, predicate: _Predicate, inside: list[Target], start: int, end: int) -> _Result:
        """The repeals one predicate states, and the titles it was understood to speak of."""

        near = max(predicate.clause, predicate.start - _NEAR)
        if words.NEGATED.search(self._masked[near : predicate.start]):
            return [], self._negated(predicate, inside)
        line = self._own_line(predicate, start)
        alone = replace(predicate, clause=max(predicate.clause, line))
        if (listed := self._list(alone, line)) is not None:
            # it has objects of its own: what a line above it names is not one of them
            apart = _starts(item for item in inside if item.end <= line)
            return listed, apart | {item.target.start for item in listed}
        for read in (self._relative, self._after):
            if (result := read(predicate, inside, start, end)) is not None:
                return result
        return self._before(predicate, inside, start)

    def _own_line(self, predicate: _Predicate, start: int) -> int:
        """Where the line of a predicate begins, when the one above it is complete."""

        above = self._masked.rfind("\n", start, predicate.start)
        if above < 0 or self._masked[start:above].rstrip().endswith(_UNFINISHED):
            return start
        return above + 1

    def _negated(self, predicate: _Predicate, inside: list[Target]) -> set[int]:
        chain = self._chain_before(predicate.start, inside)
        return _starts(chain) | self._doubtful

    # --- predicates without a subject or an object that is read (E8) ---------------------- #
    def _doubt_subjects(self, predicate: _Predicate, inside: list[Target]) -> None:
        """ "《A》试行多年, 由省交通厅予以废止": the clause names nothing that ends, so it may
        be what an earlier clause names. Silence would leave 《A》 in force."""

        if not self._lacks_subject(predicate):
            return
        # what a title is doing there does not depend on the predicate: each is weighed once
        for item in inside[self._weighed :]:
            if item.end > predicate.clause:
                break
            self._weighed += 1
            if self._left_unsaid(item, predicate.clause):
                self._doubtful.add(item.start)

    def _lacks_subject(self, predicate: _Predicate) -> bool:
        clause = self._masked[predicate.clause : predicate.start]
        bare = words.BARE.fullmatch(clause) or words.NO_SUBJECT.fullmatch(clause)
        after = self._masked[predicate.end : predicate.end + _NEAR]
        if bare is None and not (
            nouns.without_subject(clause) or nouns.another_field(clause, after)
        ):
            return False
        negated = words.NEGATED.search(clause[-_NEAR:])
        return negated is None and not self._has_object(predicate)

    def _left_unsaid(self, item: Target, limit: int) -> bool:
        """Whether nothing next to a title gives it a role, or says that it stays."""

        if self._is_subject(item) or self._has_role(item):
            return False
        index = bisect_left(self._commas, item.end)
        stop = self._commas[index] if index < len(self._commas) else limit
        after = self._masked[item.end : min(stop, limit)].rstrip()
        other = after.endswith("的") or words.MODIFIER.match(after)
        return not other and words.IN_FORCE.search(after) is None

    def _carried(self, predicate: _Predicate, start: int) -> list[RepealStatement]:
        """ "《A》已不适应实际。现予废止。": the subject is left out, and the sentence just
        before it names a document."""

        above, end = self._latest
        between = self._masked[end:start].strip("。；;！!？? \u3000\n")
        opening = self._masked[start : predicate.clause]
        if not above or between or not self._lacks_subject(predicate):
            return []
        if not nouns.only_circumstances(opening):
            return []
        if lines.opening(self._masked, above[0].start) is lines.Opening.OTHER:
            return []
        left = [item for item in above if self._left_unsaid(item, end)]
        return [
            self._quoted(item, predicate, _UNCLEAR)
            for item in left
            if words.ABOUT.match(self._masked[item.end : end]) is None  # "《A》规定, 许可证..."
        ]

    def _doubt_objects(self, predicate: _Predicate, inside: list[Target]) -> None:
        opening = words.UNREAD_OBJECT.match(self._masked, predicate.end)
        near = max(predicate.clause, predicate.start - _NEAR)
        if opening is None or words.NEGATED.search(self._masked[near : predicate.start]):
            return
        index = bisect_left(inside, opening.end(), key=lambda item: item.start)
        if index < len(inside):
            chain = self._following(inside[index], inside[index:])
            if words.MODIFIER.match(self._masked, chain[-1].end) is None:
                self._doubtful |= _starts(chain)

    def _unread_list(self, start: int, end: int) -> list[RepealStatement]:
        """The bare titles below a line that speaks of an ending in words that are not read:
        "现清理废止以下材料:" and "1.《A》"."""

        heading = self._masked[start:end].rstrip()
        pointer = heading.endswith(("：", ":")) or words.POINTING.search(heading)
        if not pointer or not self._masked.startswith("\n", end):
            return []
        if not self._speaks_of_ending(start, end):
            return []
        last = _CLAUSE_EDGE.split(heading.rstrip("：:"))[-1]
        lead = re.split(words.POINTER, last)[0]
        said = words.PREDICATE.search(last) is not None
        ends = any(cue.end() == len(lead) for cue in words.PREDICATE.finditer(lead))
        given = words.ROLE.search(lead) or words.USED.search(lead) or words.SEEN.search(lead)
        role = given and not ends  # "停止执行" ends with a word of use
        other = role or (words.KEPT.search(last) and not said)
        items = [] if other else self._items(end)
        items = lines.bare_items(self._masked, end, items)
        if not items:
            return []
        self._listed = max(self._listed, items[-1].end)
        return [
            self._statement(item, (start, item.end), start, end, _UNCLEAR, (start, end))
            for item in items
        ]

    def _speaks_of_ending(self, start: int, end: int) -> bool:
        return any(
            words.NEGATED.search(self._masked[max(start, cue.start() - _NEAR) : cue.start()])
            is None
            for cue in words.ENDING.finditer(self._masked, start, end)
        )

    # --- 废止《A》 ---------------------------------------------------------------------- #
    def _after(
        self, predicate: _Predicate, inside: list[Target], start: int, end: int
    ) -> _Result | None:
        later = [item for item in inside if item.start >= predicate.end]
        match = words.OBJECT.match(self._masked, predicate.end)
        if match is None or not later or match.end() < later[0].start:
            return None
        first = later[0]
        chain, tail = self._tail(predicate, self._objects(first, inside), end)
        chain = self._limited(chain, chain[-1].end)
        clause = (item for item in inside if predicate.clause <= item.start < predicate.start)
        understood = _starts(clause) | _starts(chain)
        if tail is None:  # "废止《A》核发的许可证": the title only qualifies the object
            return [], understood
        reading = self._lead(predicate, start)
        if match.group("done") and reading.wording is None:
            reading = replace(reading, wording=EffectModality.REPORTED)
        if noun := nouns.DATED.match(self._masked, chain[-1].end):
            reading, tail = replace(reading, dated=noun), EffectModality.DEFINITE
        reading = _with_tail(reading, tail)
        anchor, finish = self._words_start(predicate), chain[-1].end
        items = [
            self._statement(item, (anchor, item.end), anchor, finish, read)
            for item, read in self._below(chain, reading, predicate.end)
        ]
        return items, understood

    def _below(
        self, chain: list[Target], reading: _Reading, heading: int
    ) -> Iterator[tuple[Target, _Reading]]:
        """The objects after "废止"; what stands below a possible heading may not be one."""

        some = words.SOME_OF_THEM.search(self._masked, heading, chain[0].start)
        for item in chain:
            if self._layout.origin[item.start] in self._layout.headed:
                reading = _UNCLEAR
            partly = item.start in self._partly or (some and item.parts is None)
            partly = partly or item.start in self._strayed
            yield item, _UNCLEAR if partly else reading

    def _lead(self, predicate: _Predicate, start: int) -> _Reading:
        """How the words before "废止《A》" say it is meant."""

        lead = self._masked[predicate.clause : predicate.start]
        if self._first(words.FRAME, start, self._until, predicate.start):
            return _Reading(EffectModality.REPORTED)
        match = words.LEAD.fullmatch(words.MOMENT_LEAD.sub("", lead))
        if words.INTENDED.search(lead):
            return _Reading(EffectModality.PROPOSED)
        return _worded(_said(lead), understood=match is not None)

    def _act_named(self, predicate: _Predicate, position: int, end: int) -> EffectModality:
        """ "作出废止《A》的决定" is the act itself, "废止《A》的决定已经印发" speaks of one."""

        near = max(predicate.clause, predicate.start - _NEAR)
        made = words.ACT_VERB.search(self._masked[near : predicate.start])
        noun = words.ACT_DONE.match(self._masked, position, end)
        if made and noun and not self._masked[noun.end() : end].strip():
            return EffectModality.DEFINITE
        return EffectModality.REPORTED

    def _tail(
        self, predicate: _Predicate, chain: list[Target], end: int
    ) -> tuple[list[Target], EffectModality | None]:
        """What follows the last object: nothing more, a part of it, or a noun it qualifies."""

        last = chain[-1]
        position = last.end
        if part := re.compile(words.PARTS).match(self._masked, position, end):
            position = part.end()
            chain = [*chain[:-1], replace(last, parts=self._raw(part.start(), position).strip())]
        elif words.PARTIAL_START.match(self._masked, position, end):
            stop = _TO_MARK.match(self._masked, position, end)
            assert stop is not None
            parts = nouns.part_after(self._raw(position, stop.end())).strip()
            if words.LISTED_THERE.fullmatch(parts):
                return chain, None
            return [*chain[:-1], replace(last, parts=parts)], EffectModality.DEFINITE
        elif group := re.compile(rf"\s*+{words.GROUP}").match(self._masked, position, end):
            position = group.end()
        if words.STOP.match(self._masked[position:end]):
            return chain, EffectModality.DEFINITE
        if words.ACT_NOUN.match(self._masked, position, end):
            return chain, self._act_named(predicate, position, end)
        if words.PLAN_NOUN.match(self._masked, position, end):
            return chain, EffectModality.PROPOSED
        if words.ACT_ASPECT.match(self._masked, position, end):
            return chain, EffectModality.UNCLEAR
        if words.MODIFIER.match(self._masked, position, end):
            act = nouns.act_on(self._masked[position : min(end, position + _NEAR)])
            return chain, EffectModality.UNCLEAR if act else None
        return chain, EffectModality.UNCLEAR

    # --- 已被废止的《A》 ----------------------------------------------------------------- #
    def _relative(
        self, predicate: _Predicate, inside: list[Target], start: int, end: int
    ) -> _Result | None:
        match = words.RELATIVE.match(self._masked, predicate.end)
        if match is None:
            return None
        item = next((item for item in inside if item.end > match.end()), None)
        if item is None or self._chain_before(
            predicate.start, inside, same_clause=predicate.clause
        ):
            return None
        reading = _Reading(EffectModality.REPORTED)
        begin = self._words_start(predicate)
        return [self._statement(item, (begin, item.end), begin, item.end, reading)], {item.start}

    # --- 下列文件予以废止 followed by a list ----------------------------------------------- #
    def _list(self, predicate: _Predicate, start: int) -> list[RepealStatement] | None:
        opening = words.LISTED.match(self._masked, predicate.end)
        if opening is None:
            return None
        items = self._items(opening.end())
        if not items:
            return None
        head = self._masked[predicate.clause : predicate.start]
        group = words.COLLECTIVE.search(head)
        anchor = self._words_start(predicate)
        if group is not None:
            anchor = predicate.clause + group.start()
            reading = self._gap(predicate.clause + group.end(), predicate.start) or _UNCLEAR
        else:
            reading = self._lead(predicate, start)
        self._listed = max(self._listed, items[-1].end)
        return [
            self._statement(
                item, (anchor, item.end), anchor, predicate.end, read, (anchor, predicate.end)
            )
            for item, read in self._below(items, reading, predicate.clause)
        ]

    def _items(self, position: int) -> list[Target]:
        """The titles that follow one another as the items of a list."""

        items: list[Target] = []
        while match := self._next_item(items, position):
            item = self._by_mark.get(match.end())
            if item is None or words.IN_FORCE.search(match.group("by") or ""):
                break
            if match.group("described") and not self._describes(match, bool(items), item):
                break
            position = item.end
            if (part := nouns.end_of_part(self._masked, position)) > position:
                item = replace(item, parts=self._raw(position, part).strip())
                position = part
            rest = re.compile(r"[^\n，,；;。、《]*").match(self._masked, position)
            assert rest is not None
            said = "" if item.reach else rest.group(0)  # "《A》, 仅废止第三条" is read already
            if words.IN_FORCE.search(said) or words.PREDICATE.search(said):
                break
            if self._not_surely_whole(item, rest.group(0)):
                self._partly.add(item.start)
            position = max(rest.end(), item.reach)
            items.append(item)
        return self._limited(items, items[-1].end) if items else items

    def _not_surely_whole(self, item: Target, rest: str) -> bool:
        if words.COMMENCES.match(self._masked, item.end):
            return True  # "《B》自某日起施行" may be the new document and no item
        return item.parts is None and nouns.unread_part(rest)

    def _next_item(self, items: list[Target], position: int) -> re.Match[str] | None:
        """The next item. A line that is not one does not end the list before "3.《C》", but
        unless it is a number of a document it may be the heading of something else."""

        match = words.ITEM.match(self._masked, position)
        if not items:
            return match
        unsure = items[-1].start in self._strayed
        if match is None and (stray := words.STRAY.match(self._masked, position)):
            line = stray.group("unread") or ""
            if words.HEADING.search(line):
                return None
            if scopes.limits(line):
                self._partly.add(items[-1].start)
            unsure = unsure or bool(line.strip())
            match = words.ITEM.match(self._masked, stray.end())
        if match and unsure and (item := self._by_mark.get(match.end())):
            if words.STOP.match(self._masked, nouns.end_of_part(self._masked, item.end)) is None:
                return None  # "2.《B》规定的补贴照发" is a sentence
            self._strayed.add(item.start)
        return match

    def _describes(self, match: re.Match[str], follows: bool, item: Target) -> bool:
        """Whether an item without a number is "省交通厅印发的《A》" and not a new sentence."""

        said = match.group("described")
        if words.APPLIED.search(said) or words.ENDING.search(said) or words.IN_FORCE.search(said):
            return False
        before = self._masked[match.start() : match.start("described")]
        return (
            not (follows and "。" in before)
            and words.STOP.match(self._masked, nouns.end_of_part(self._masked, item.end))
            is not None
        )

    # --- 《A》、《B》同时废止 -------------------------------------------------------------- #
    def _before(self, predicate: _Predicate, inside: list[Target], start: int) -> _Result:
        earlier = [item for item in inside if item.end <= predicate.start]
        # the last title may only name the moment: "《A》自《B》施行之日起废止"
        for item in reversed(earlier[-2:]):
            if (reading := self._gap(item.end, predicate.start)) is not None:
                chain = self._chain_before(item.end, inside)
                return self._subjects(predicate, inside, reading, start, topic=chain)
        for read in (self._anaphor, self._by_topic, self._as_field, self._as_noun):
            if (result := read(predicate, earlier, start)) is not None:
                return result
        return self._unread(predicate, earlier)

    def _by_topic(self, predicate: _Predicate, earlier: list[Target], start: int) -> _Result | None:
        """A clause without a subject of its own: "现予废止"."""

        bare = words.BARE.fullmatch(self._masked[predicate.clause : predicate.start])
        if bare is None:
            return None
        if topic := self._topic(earlier, start, predicate):
            reading = self._reading(bare, predicate.clause)
            between = self._masked[topic[-1].end : predicate.clause]
            if words.MOMENT.fullmatch(between) and self._has_object(predicate):
                return [], _starts(topic)  # "《A》施行前, 废止旧规定"
            if words.GRANTED.fullmatch(between):
                return [], _starts(topic)  # "《A》核发的许可证, 现予废止"
            if words.MODIFIER.match(between):
                # "《A》规定的补贴已经发放完毕, 现予废止": A, or what A grants
                return [self._quoted(item, predicate, _UNCLEAR) for item in topic], set()
            return self._subjects(predicate, topic, reading, start, topic=topic)
        if earlier:
            return None
        if named := self._own_title(predicate, bare):
            return named, set()
        above = [] if self._has_object(predicate) else self._left_open(start)
        return (
            ([self._quoted(item, predicate, _UNCLEAR) for item in above], set()) if above else None
        )

    def _as_field(self, predicate: _Predicate, earlier: list[Target], start: int) -> _Result | None:
        """ "《A》已印发, 修改日期及废止时间待定": the clause names no other owner."""

        clause = self._masked[predicate.clause : predicate.start]
        after = self._masked[predicate.end : predicate.end + _NEAR]
        if not nouns.another_field(clause, after):
            return None
        topic = self._topic(earlier, start, predicate)
        said = self._masked[topic[-1].end : predicate.clause] if topic else ""
        if nouns.grants(said):
            return None  # "《A》核发的许可证已到期, 修改日期及废止时间待定"
        stated = [self._quoted(item, predicate, _UNCLEAR) for item in topic]
        return (stated, set()) if stated else None

    def _left_open(self, start: int) -> list[Target]:
        """The titles that the part of a sentence before a semicolon ends with, when nothing
        is said of them there: "《A》", a semicolon and "自2022年1月1日起废止"."""

        above = self._open
        if not above or self._masked[above[-1].end : start].strip() not in {";", "；"}:
            return []
        role = lines.opening(self._masked, above[0].start)
        return [] if role is lines.Opening.OTHER else above

    def _has_object(self, predicate: _Predicate) -> bool:
        after = self._masked[predicate.end : predicate.end + 400]
        if nouns.ASPECT.match(after):
            return False  # "废止时间待定"
        named = words.ANAPHOR.match(after.lstrip("了 "))
        return words.STOP.match(after) is None and (named is None or named.group("old") is not None)

    def _as_noun(self, predicate: _Predicate, earlier: list[Target], start: int) -> _Result | None:
        """ "《A》的废止时间待定": it ends, and only a date given for it says when."""

        local = [item for item in earlier if item.start >= predicate.clause]
        chain = self._chain_before(predicate.start, earlier) if local else []
        if not chain:
            return None
        between = self._masked[chain[-1].end : predicate.start]
        after = self._masked[predicate.end : predicate.end + _NEAR]
        if not nouns.own_ending(between, after):
            return None
        if nouns.DATED.match(after) and nouns.dated_ending(between):
            return self._subjects(predicate, earlier, _Reading(), start, topic=chain)
        return [self._quoted(item, predicate, _UNCLEAR) for item in chain], _starts(local)

    def _unread(self, predicate: _Predicate, earlier: list[Target]) -> _Result:
        """The words between the title and the predicate are not all understood."""

        local = [item for item in earlier if item.start >= predicate.clause]
        if not local:
            return [], set()
        chain = self._chain_before(predicate.start, earlier)
        between = self._masked[chain[-1].end : predicate.start] if chain else ""
        qualifies = words.MODIFIER.match(between + self._masked[predicate.start])
        starts = (words.PARTIAL_START, words.ABOUT, words.LISTED_THERE)
        about = any(start.match(between) for start in starts)
        if words.ALL_OF_IT.match(between) and not words.PARTIAL_START.match(between):
            about = False
        if not chain or qualifies or about:
            items, understood = self._partial(predicate, local[-1], between)
            return items, understood | (_starts(chain[:-1]) if not items else set())
        items = [self._quoted(item, predicate, _UNCLEAR) for item in chain]
        return items, _starts(local)

    def _partial(self, predicate: _Predicate, item: Target, between: str) -> _Result:
        """ "《A》中关于补贴的规定停止执行"; any other noun is not a part of the document."""

        if not words.PARTIAL_START.match(between) or words.LISTED_THERE.match(between):
            return [], {item.start}
        parts = self._raw(item.end, predicate.start).strip()
        reading = _worded(_said(between), understood=True)
        return [self._quoted(replace(item, parts=parts), predicate, reading)], {item.start}

    def _subjects(
        self,
        predicate: _Predicate,
        inside: list[Target],
        reading: _Reading,
        start: int,
        *,
        topic: list[Target] | None = None,
    ) -> _Result:
        chain = topic or self._chain_before(predicate.start, inside)
        if not chain:
            return [], set()
        understood = _starts(item for item in inside if item.end <= predicate.start)
        chain = [*chain[:-1], replace(chain[-1], parts=reading.parts or chain[-1].parts)]
        chain = self._limited(chain, predicate.end)
        reading = self._followed(predicate, reading)
        if reading.parts is not None and chain[-1].parts is None:
            chain = [replace(item, parts=reading.parts) for item in chain]
        introduced = self._introduced(chain[0], reading, start)
        if introduced is None:
            return [], understood
        reading = introduced
        anchor = chain[0].start
        items = [
            self._statement(
                item,
                (item.start, predicate.end),
                anchor,
                predicate.end,
                reading,
                (predicate.clause, predicate.end),
            )
            for item in chain
        ]
        return items, understood

    def _introduced(self, first: Target, reading: _Reading, start: int) -> _Reading | None:
        """The reading with the words before the first title; None when they negate it."""

        clause = self._clause_start(first.start, start)
        lead = self._masked[clause : first.start]
        if self._first(words.FRAME, start, self._until, first.start) or words.CAUSE.search(lead):
            return replace(reading, wording=EffectModality.REPORTED)
        if words.QUESTION.search(lead) or words.WITH.search(lead):
            return _UNCLEAR
        if words.MOMENT_CLAUSE_END.search(self._masked[start:clause]):
            lead = lead.replace("届时", "")  # the clause before it names the moment
        said = _said(_without_case(lead))
        if reading.wording in {None, EffectModality.UNCLEAR} and words.NEGATED.search(said):
            return None  # "不得将《A》擅自废止"
        if reading.wording is not None:
            return reading
        return replace(reading, wording=_worded(said, understood=True).wording)

    def _followed(self, predicate: _Predicate, reading: _Reading) -> _Reading:
        """What stands after the predicate: "不再适用于外商投资企业", "废止后", "停止执行三个月"."""

        done = re.compile(r"\s*+了").match(self._masked, predicate.end)
        position = done.end() if done else self._act_end(predicate)
        if done and reading.wording is None:
            reading = replace(reading, wording=EffectModality.REPORTED)
        if nouns.OTHER_VERB.match(self._masked, position):
            return _UNCLEAR
        if words.STOP.match(self._masked[position : position + 8] or "") or words.LISTED.match(
            self._masked, position
        ):
            return reading
        if noun := nouns.DATED.match(self._masked, position):
            return replace(reading, dated=noun) if reading.wording is None else reading
        if limited := words.RESTRICTED.match(self._masked, position):
            text = self._raw(predicate.start, limited.end())
            return replace(reading, parts=reading.parts or text)
        return _UNCLEAR

    def _act_end(self, predicate: _Predicate) -> int:
        """The end of "作废止决定", or of the predicate alone."""

        if handled := words.ACT_HANDLED.match(self._masked, predicate.start):
            return handled.end()
        noun = words.ACT_DONE.match(self._masked, predicate.end)
        near = max(predicate.clause, predicate.start - _NEAR)
        if noun is None or not words.ACT_VERB.search(self._masked[near : predicate.start]):
            return predicate.end
        return noun.end()

    def _anaphor(self, predicate: _Predicate, earlier: list[Target], start: int) -> _Result | None:
        """ "该办法同时废止", "上述文件停止执行": the documents named just before."""

        match = self._first(words.ANAPHOR, predicate.clause, self._until, predicate.start)
        if match is None or "《" in self._masked[match.end() : predicate.start]:
            return None
        named = [item for item in earlier if not self._is_subject(item)] or self._recent
        if match.group("old") and named and self._commences(named[-1]):
            return [], _starts(named)  # "原办法" is what came before the title, not the title
        lead = words.BARE.fullmatch(_without_case(self._masked[predicate.clause : match.start()]))
        several = match.group("one") and len(named) > 1
        reading = self._gap(match.end(), predicate.start)
        if reading is None or lead is None or match.group("old") or several:
            reading = _UNCLEAR
        reading = self._followed(predicate, reading)
        begin = match.start()
        items = [
            self._statement(item, (begin, predicate.end), begin, predicate.end, reading)
            for item in named
        ]
        items.extend(self._pointed_past(match, named, begin, predicate.end))
        return items, _starts(named)

    def _pointed_past(
        self, anaphor: re.Match[str], named: list[Target], begin: int, end: int
    ) -> Iterator[RepealStatement]:
        """What a plural that one title does not explain may mean besides it."""

        if anaphor.group("all") is None or named is not self._recent or len(named) > 1:
            return
        for item in self._earlier:
            if not self._has_role(item):
                yield self._statement(item, (begin, end), begin, end, _UNCLEAR)

    def _commences(self, item: Target) -> bool:
        return words.COMMENCES.match(self._masked, item.end) is not None

    def _topic(self, earlier: list[Target], start: int, predicate: _Predicate) -> list[Target]:
        """The subject of the sentence, when it opens it: "《A》已不适应实际" ... "现予废止"."""

        first = next((item for item in earlier if not self._is_subject(item)), None)
        if first is None:
            return []
        lead = _without_case(self._masked[start : first.start])
        chain = self._following(first, earlier)
        rest = [item for item in earlier if item.start > chain[-1].start]
        role = words.ROLE.search(self._masked[start : first.start])
        between = self._masked[chain[-1].end : predicate.clause]
        if rest or role or not _opens(lead) or words.IN_FORCE.search(between):
            return []
        return chain

    def _own_title(self, predicate: _Predicate, bare: re.Match[str]) -> list[RepealStatement]:
        """ "现予废止。" in a document whose own title says what it repeals."""

        found = _REPEALING_TITLE.search(self._ctx.subject) or _REPEALING_TITLE.search(
            self._ctx.title
        )
        clause = self._masked[predicate.clause : predicate.start]
        if found is None or not _OMITTED.match(clause):
            return []
        partial = _PART_OF.search(found.group("rest"))
        target = Target(
            found.group("t"), predicate.clause, predicate.end, parts=partial and partial.group(0)
        )
        reading = self._followed(predicate, self._reading(bare, predicate.clause))
        begin = predicate.clause
        return [self._statement(target, (begin, predicate.end), begin, predicate.end, reading)]

    def titled(self) -> Iterator[RepealStatement]:
        """ "《关于废止〈A〉的决定》": the title of an act says so, its text may not."""

        for match in _ACT_OF_REPEAL.finditer(self._ctx.text):
            if words.NEGATED.search(match.group("lead")) or _NOT_AN_ACT.search(match.group("rest")):
                continue
            partial = _PART_OF.search(match.group("rest"))
            target = Target(
                match.group("t"), *match.span(), parts=partial.group(0) if partial else None
            )
            span = match.span()
            opens = self._ctx.sentence_start(span[0])
            unclear = EffectModality.UNCLEAR
            yield RepealStatement(
                target, *span, self._layout, *span, unclear, opens=opens, near=opens
            )

    def _part_revoked(self, item: Target, start: int, end: int) -> RepealStatement | None:
        """ "撤销《A》的第三条", "《A》的附表予以取消": the scope is stated, and 《A》 stays."""

        clause = self._clause_start(item.start, start)
        lead = self._before_list(item, clause)[-_NEAR:]
        whole = self._clause_after(item, end)
        after = self._lists.without(item.end, item.end + len(whole))
        if words.ROLE.search(lead):
            return None
        if act := words.REVOKED.search(after.split("《", 1)[0]):
            said = after[: act.start()]
            text, finish = nouns.before_the_act(said), len(whole) - len(after) + act.end()
            known = words.NEGATED.search(said) is None
        else:
            text = nouns.part_after(after)
            finish = len(text)
            known = _ended_by(lead)
            said = words.ENDING.split(lead, maxsplit=1)[0]
        noted = item.parts is not None and not text.strip()
        if not known or not (noted or nouns.names_part(text)):
            return None
        said_of = self._raw(item.end, item.end + len(text)).strip()
        part = item if noted else replace(item, parts=said_of)
        span = (clause, item.end + finish)
        return self._statement(part, span, *span, _worded(_said(said), understood=True))

    def _before_list(self, item: Target, clause: int) -> str:
        """ "撤销《B》的第五条和《A》": the words before the list that 《A》 belongs to."""

        first = self._masked.find("《", clause, item.start)
        if first >= 0:
            if first not in self._joined_to:
                self._joined_to[first] = nouns.listed_after(self._masked, first)
            if item.start in self._joined_to[first]:
                return self._masked[clause:first].rstrip()
        return self._masked[clause : item.start].rstrip()

    def _clause_after(self, item: Target, end: int) -> str:
        index = bisect_left(self._commas, item.end)
        stop = min(end, self._commas[index]) if index < len(self._commas) else end
        return self._masked[item.end : stop].rstrip("。；;！!？? \u3000\n")

    # --- E8 ---------------------------------------------------------------------------- #
    def _may_end(self, item: Target, start: int, end: int) -> bool:
        """Whether the sentence speaks of an ending that may be this document's."""

        lead = self._masked[self._clause_start(item.start, start) : item.start].rstrip()
        index = bisect_left(self._commas, item.end)
        stop = min(end, self._commas[index]) if index < len(self._commas) else end
        after = self._masked[item.end : stop]
        if self._first(words.IN_FORCE, item.end, stop):
            return False
        if words.ROLE.search(lead[-_NEAR:]) is None:
            cue = self._first(words.ENDING, item.end, stop)
            if words.ABOUT.match(after):  # "《A》规定的终止时间待定"
                return cue is not None and _ends_in_time(after[: cue.start() - item.end], cue)
            if cue:
                return _ends(after[: cue.start() - item.end], cue)
            if self._goes_on(after, stop, end):
                return True
        itself = words.MODIFIER.match(after) is None or nouns.act_on(after)
        shared = self._before_list(item, self._clause_start(item.start, start))
        return itself and _ended_by(shared[-_NEAR:])

    def _goes_on(self, after: str, stop: int, end: int) -> bool:
        """Whether a later clause ends the title: "《A》运行多年" ... "不再沿用"."""

        index = bisect_left(self._starts, stop)
        limit = self._masked.index("《", stop) + 1 if index < len(self._starts) else end
        if words.MODIFIER.match(_beyond_aspect(after) + "止"):
            return nouns.tells_a_time(after) and self._timed_later(stop, min(limit, end))
        limit = min(limit, end)
        if self._timed_later(stop, limit):
            return True
        later = self._first(words.GOES_ON, stop, limit)
        if later is None or "《" in later.group(0):
            return False
        cue = later.start("cue")
        return words.NEGATED.search(self._masked[max(stop, cue - _NEAR) : cue]) is None

    def _timed_later(self, begin: int, stop: int) -> bool:
        """ "《A》已印发, 撤销时间待定", but not "许可证撤销时间待定"."""

        while found := self._first(nouns.TIMED_LATER, begin, stop):
            clause, after = (
                found.group("clause"),
                self._masked[found.end() : min(found.end() + _NEAR, stop)],
            )
            if nouns.without_subject(clause) or nouns.another_field(clause, after):
                return True
            begin = found.end()
        return False

    def _first(
        self, pattern: re.Pattern[str], begin: int, stop: int, before: int | None = None
    ) -> re.Match[str] | None:
        """The first match from ``begin`` on. The matches up to ``stop`` are looked for once,
        for all the titles and predicates that share the stretch."""

        key = (pattern, stop)
        known, cues = self._cues.get(key, (stop, []))
        if begin < known:
            cues = list(pattern.finditer(self._masked, begin, stop))
            self._cues[key] = (begin, cues)
        index = bisect_left(cues, begin, key=lambda cue: cue.start())
        if index == len(cues) or (before is not None and cues[index].end() > before):
            return None
        return cues[index]

    def _unclear(self, item: Target, start: int, end: int) -> RepealStatement:
        return self._statement(item, (start, end), start, end, _UNCLEAR)

    # --- helpers ------------------------------------------------------------------------ #
    def _target(self, match: re.Match[str]) -> Target:
        begin, finish = match.span("t")
        title = self._raw(begin, finish)
        note = self._raw(finish + 1, match.end()).strip()
        bounds = scopes.noted(note) or scopes.following(self._layout.written, match.end())
        item = Target(
            self._names.get(normalize_title(title), title),
            match.start(),
            match.end(),
            match.group("former") is not None,
            note,
        )
        return item if bounds is None else _bounded(item, bounds)

    def _limited(self, chain: list[Target], position: int) -> list[Target]:
        """The titles with the scope that is given for them behind the last object, or behind
        the predicate at ``position``: "《A》、《B》同时废止", then "均仅限第三条"."""

        bounds = scopes.following(self._layout.written, position)
        if bounds is None:
            bounds = scopes.noted(chain[-1].note)
            if bounds is None or not bounds.every:
                return chain  # brackets after one of several titles speak of that one
            bounds = replace(bounds, end=chain[-1].end)
        if len(chain) > 1 and not bounds.every:
            bounds = replace(bounds, parts=None, doubtful=True)
        return [item if item.parts else _bounded(item, bounds) for item in chain]

    def _is_subject(self, item: Target) -> bool:
        return normalize_title(item.title) in self._ctx.mentions and not item.former

    def _has_role(self, item: Target) -> bool:
        """Whether a preposition before the title, or before its description, governs it."""

        begin = item.start
        if words.ROLE.search(self._masked[max(0, begin - 12) : begin]):
            return True
        return words.USED.search(self._masked[max(0, begin - _NEAR) : begin]) is not None

    def _clause_start(self, position: int, start: int) -> int:
        index = bisect_right(self._edges, position)
        return max(start, self._edges[index - 1]) if index else start

    def _words_start(self, predicate: _Predicate) -> int:
        """Where "现决定同时废止" begins: the words that belong to the predicate."""

        clause = self._masked[predicate.clause : predicate.start]
        return predicate.start - len(_said(clause))

    def _following(
        self, first: Target, inside: list[Target], *, exempt: bool = True
    ) -> list[Target]:
        """The coordination that begins with ``first``."""

        chain = [first]
        for item in inside:
            if item.start <= first.start:
                continue
            joined = self._joined(chain[-1], item) or self._with_annex(chain[-1], item)
            if joined is None or (exempt and words.EXEMPT.match(self._masked, item.end)):
                if words.OTHERWISE_TIED.fullmatch(self._masked, chain[-1].end, item.start):
                    self._doubtful.add(item.start)
                break
            chain[-1] = joined
            chain.append(item)
        return chain

    def _with_annex(self, item: Target, annex: Target) -> Target | None:
        """ "《A》附件《B》": the annex is named by its own title."""

        if words.ANNEX.fullmatch(self._masked, item.end, annex.start) is None:
            return None
        return replace(item, parts=self._raw(item.end, annex.start).strip())

    def _objects(self, first: Target, inside: list[Target]) -> list[Target]:
        """The coordination after "废止", without a line that has words of its own."""

        followed = self._following(first, inside, exempt=False)
        chain, doubtful = lines.objects(followed, self._masked, self._has_own_words)
        self._doubtful |= _starts(doubtful)
        if words.ALL_OF_ONE.match(self._masked, followed[-1].end):
            self._doubtful |= _starts(followed[len(chain) :])  # "废止《A》, 《B》的全部条款"
        exempt = (
            index for index, item in enumerate(chain) if words.EXEMPT.match(self._masked, item.end)
        )
        return chain[: next((index for index in exempt if index), len(chain))]

    def _doubt_before(self, following: Target, earlier: list[Target]) -> None:
        """ "《A》、《B》总则和《C》同时废止": 《A》 ends as well, and something of 《B》."""

        while earlier:
            begin = earlier[-1].end
            if words.UNREAD_JOIN.fullmatch(self._masked, begin, following.start) is None:
                return
            if words.MODIFIER.match(self._masked, begin, following.start):
                return
            chain = self._linked(earlier)
            if self._has_role(chain[0]):
                return
            self._doubtful |= _starts(chain)
            following, earlier = chain[0], earlier[: len(earlier) - len(chain)]

    def _linked(self, earlier: list[Target]) -> list[Target]:
        """The titles at the end of ``earlier`` that only conjunctions separate."""

        chain = [earlier[-1]]
        for item in reversed(earlier[:-1]):
            joined = self._joined(item, chain[0])
            if joined is None:
                break
            chain.insert(0, joined)
        return chain

    def _has_own_words(self, item: Target) -> bool:
        position = nouns.end_of_part(self._masked, item.end)
        if position == item.end:
            tail = re.compile(rf"(?:\s*+{words.GROUP})?").match(self._masked, position)
            assert tail is not None
            position = tail.end()
        return words.STOP.match(self._masked, position) is None

    def _chain_before(
        self, position: int, inside: list[Target], *, same_clause: int = 0
    ) -> list[Target]:
        """The coordination that ends before ``position``, without a legal basis before it."""

        earlier = [item for item in inside if same_clause <= item.start and item.end <= position]
        if not earlier:
            return []
        chain = self._linked(earlier)
        if above := earlier[: len(earlier) - len(chain)]:
            self._doubt_neighbour(above[-1], chain[0])
            self._doubt_before(chain[0], above)
        chain, doubtful = lines.subjects(chain, self._masked, self._is_subject)
        self._doubtful |= _starts(doubtful)
        if chain and self._has_role(chain[0]):
            return []
        return chain

    def _doubt_neighbour(self, item: Target, following: Target) -> None:
        tie = words.LEFT_ALONE.fullmatch(self._masked, item.end, following.start)
        if tie is None or self._is_subject(item):
            return
        if lines.opening(self._masked, item.start) is not lines.Opening.OTHER:
            self._doubtful.add(item.start)

    def _joined(self, item: Target, following: Target) -> Target | None:
        """``item`` with its parts, when only a conjunction separates the two titles."""

        between = self._masked[item.end : following.start]
        part = nouns.end_of_part(between, 0)
        rest = between[part:]
        joined = words.JOINER.fullmatch(rest) or lines.apart(rest)
        if not joined or (part and not rest.strip() and "\n" not in rest):
            return None
        parts = self._raw(item.end, item.end + part).strip() if part else item.parts
        return replace(item, parts=parts)

    def _gap(self, begin: int, end: int) -> _Reading | None:
        match = words.GAP.fullmatch(self._masked, begin, end)
        return None if match is None else self._reading(match, 0)

    def _reading(self, match: re.Match[str], offset: int) -> _Reading:
        said = f"{match.group('first')}|{match.group('second')}"
        timed = match.group("dated") or match.group("event")
        groups = match.groupdict()
        reading = _worded(said, understood=True, timed=timed is not None)
        event = None
        if match.group("event"):
            begin, end = match.span("event")
            event = self._layout.written[offset + begin : offset + end]
        parts = None
        if groups.get("parts"):
            begin, end = match.span("parts")
            parts = self._raw(offset + begin, offset + end).strip()
        return replace(
            reading,
            dated=match if match.group("dated") else None,
            event=event,
            carved=match.span("carved") if groups.get("carved") else None,
            parts=parts,
        )

    def _quoted(self, item: Target, predicate: _Predicate, reading: _Reading) -> RepealStatement:
        span = (item.start, predicate.end)
        return self._statement(item, span, item.start, predicate.end, reading)

    def _end_of_parts(self, item: Target) -> int:
        """The end of "《A》的第三条", when the part stands right after the title."""

        if item.parts is None:
            return item.end
        end = nouns.end_of_part(self._masked, item.end)
        if self._stands_at(item, end):
            return end
        # only now: up to a mark, which may be the end of a long list
        stretch = _TO_MARK.match(self._masked, item.end)
        end = stretch.end() if stretch else 0
        return end if self._stands_at(item, end) else item.end

    def _stands_at(self, item: Target, end: int) -> bool:
        return end > item.end and self._raw(item.end, end).strip() == item.parts

    def _statement(
        self,
        item: Target,
        span: tuple[int, int],
        anchor: int,
        finish: int,
        reading: _Reading,
        heading: tuple[int, int] | None = None,
    ) -> RepealStatement:
        notice = _ISSUING_NOTICE.match(item.title)
        wording = reading.wording
        if notice is not None:  # the notice that issued a document, not the document itself
            item = replace(item, title=notice.group("t"))
            wording = EffectModality.UNCLEAR
        begin = self._layout.origin[item.start]
        shared = begin in self._phrases.shared or begin in self._layout.parted
        uncertain = shared or (item.doubtful and item.parts is None)
        if uncertain and wording in {None, EffectModality.DEFINITE}:
            wording = EffectModality.UNCLEAR
        if item.parts and span[1] == item.end:
            span = (span[0], self._end_of_parts(item))
        if item.reach:
            span = (span[0], max(span[1], item.reach))
        if span[1] - span[0] > _LONGEST_QUOTE and heading is not None:
            span = (item.start, item.end)
        else:
            heading = None
        return RepealStatement(
            item,
            *span,
            self._layout,
            anchor,
            finish,
            wording,
            reading.dated,
            reading.event,
            reading.carved,
            heading,
        )


def _bounded(item: Target, bounds: scopes.Bounds) -> Target:
    return replace(item, parts=bounds.parts, doubtful=bounds.doubtful, reach=bounds.end)


def _noted_as_ended(item: Target) -> bool:
    """ "《A》(已废止)": nobody but the bracket says so, and not who ended it or how."""

    cue = words.PREDICATE.search(item.note)
    if cue is None or words.IN_FORCE.search(item.note):
        return False
    return words.NEGATED.search(item.note[: cue.start()]) is None


def _starts(items: Iterable[Target]) -> set[int]:
    return {item.start for item in items}


def _with_tail(reading: _Reading, tail: EffectModality) -> _Reading:
    """The reading with what follows the objects; a plan stays one whatever precedes it."""

    decided = tail is EffectModality.DEFINITE or reading.wording is not None
    if decided and tail is not EffectModality.PROPOSED:
        return reading
    return replace(reading, wording=tail)


def _said(text: str) -> str:
    """The words of timing, mood and negation that ``text`` ends with."""

    said = words.TAIL_WORDS.search(text[-_NEAR:])
    return said.group(0) if said else ""


def _worded(said: str, *, understood: bool, timed: bool = False) -> _Reading:
    """The modality the words around the predicate give, None for a plain statement."""

    if words.REPORTED.search(said):
        return _Reading(EffectModality.REPORTED)
    if words.INTENDED.search(said):
        return _Reading(EffectModality.PROPOSED)
    if not understood or words.OPEN.search(words.FUTURE.sub("", said) if timed else said):
        return _UNCLEAR
    return _Reading()


def _without_case(lead: str) -> str:
    """ "现将《A》", "对《A》": the marker of a fronted object says nothing about the mood."""

    return re.sub(r"(?:将|把|对|对于|由|原)\s*+$", "", lead)


def _opens(lead: str) -> bool:
    """Whether the words before a title leave it the subject: "现", "省交通厅印发的"."""

    if (described := words.DESCRIBED.fullmatch(lead)) is not None:
        said = described.group("words")
        if words.APPLIED.search(said) or words.ENDING.search(said) or words.USED.search(lead):
            return False
        lead = _without_case(described.group("lead"))
    return words.BARE.fullmatch(lead) is not None


def _short_names(text: str) -> dict[str, str]:
    """The names other documents are given with "以下简称《X》"."""

    found = re.finditer(
        r"《(?P<t>[^《》]{2,80})》\s*+[（(][^（）()]{0,80}?以下(?:简称|统称)\s*+[“\"]?《(?P<a>[^《》]{2,40})》",
        text,
    )
    return {normalize_title(match.group("a")): match.group("t") for match in found}


def _beyond_aspect(after: str) -> str:
    """The words after a title without "的效力", "的执行": these end with the document."""

    return words.OWN_ASPECT.sub("", after[:_NEAR], count=1)


def _ends_in_time(between: str, cue: re.Match[str]) -> bool:
    """Whether a time is named for the ending, and it may be that of the document."""

    after = cue.string[cue.end() : min(cue.end() + _NEAR, cue.endpos)]
    return nouns.own_ending(between, after)


def _ends(between: str, cue: re.Match[str]) -> bool:
    """Whether the ending named after a title is that of the document itself."""

    if cue.group(0) in _TERM_OVER and words.NOT_YET.match(cue.string, cue.end(), cue.endpos):
        return False
    rest = _beyond_aspect(between)
    if words.NEGATED.search(between[-_NEAR:] if len(between) > _NEAR else rest):
        return False
    after = cue.string[cue.end() : min(cue.end() + _NEAR, cue.endpos)]
    return words.MODIFIER.match(rest + "止") is None or nouns.own_ending(rest, after)


def _ended_by(lead: str) -> bool:
    """ "以本办法取代《A》": the words before the title end it, and give it no other role."""

    cues = list(words.ENDING.finditer(lead))
    if not cues:
        return False
    between = lead[cues[-1].end() :]
    apart = words.ROLE.search(between) or words.ROLE_INSIDE.search(between)
    return (
        len(between) <= 12
        and "《" not in between
        and apart is None
        and words.NEGATED.search(lead[: cues[-1].start()]) is None
    )
