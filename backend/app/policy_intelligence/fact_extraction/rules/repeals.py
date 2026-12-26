"""When a stated repeal takes effect, on what condition, and what it leaves out.

PI-2 (S3-S5). A moment named before the repeal ("新系统上线后") or inside it
("《A》自平台建成之日起废止") is one of:

* a calendar date: the repeal is definite from that day;
* the subject's own commencement ("自本办法施行之日起"): definite, with that date;
* the subject's own 印发/发布/公布: definite when that date is stated, else conditional;
* any other event: conditional, because the corpus does not say whether it happened.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date

from app.policy_intelligence.fact_extraction import repeal_scopes as scopes
from app.policy_intelligence.fact_extraction.candidates import FactView
from app.policy_intelligence.fact_extraction.context import ExtractionContext
from app.policy_intelligence.fact_extraction.patterns import (
    _CLAUSE,
    _CLAUSE_LABEL,
    _CONDITION_CUE,
    _CONNECTIVE,
    _EVENT_FIELD,
    _EXCEPTION_AFTER,
    _EXCEPTION_BEFORE,
    _INTERPRETATION,
    _LISTED_AFTER,
    _MOMENT_CLAUSE,
    _MOMENT_DATE,
    _OTHER_DATED,
    _PROCEDURE_DONE,
    _PROPOSED_CUE,
    _REPEAL,
    _SELF_COMMENCES,
    _SELF_EVENT,
    written_day,
)
from app.policy_intelligence.fact_extraction.repeal_words import (
    DATE_AFTER,
    DATE_BEFORE,
    IF_CLAUSE,
    SAME_DAY,
    SHARED_MOMENT,
)
from app.policy_intelligence.fact_extraction.rules.repeal_statements import RepealStatement
from app.policy_intelligence.fact_extraction.values import match_date, normalize_title
from app.policy_intelligence.models import EffectModality, Evidence

_DAY = re.compile(written_day("q"))
_GOVERNING = re.compile(r"\s*(?:自|从|于)?\s*")  # what may open a clause before its date
_TITLED = re.compile(r"《(?P<t>[^《》]+)》")
_NEAR = 400  # how far back a repeal looks for the date it shares
_MAX_WRAPPED_LINES = 4


@dataclass(frozen=True, slots=True)
class RepealTiming:
    modality: EffectModality = EffectModality.DEFINITE
    condition: str | None = None
    day: date | None = None
    event: str | None = None  # the field of the subject's own event that dates the repeal
    evidence: tuple[Evidence, ...] = ()  # where ``day`` is written, outside the repeal


def repeal_timing(
    ctx: ExtractionContext, facts: FactView, statement: RepealStatement
) -> RepealTiming:
    """Reported outranks unclear and proposed, which outrank conditional (and its condition)."""

    text = statement.layout  # all is read without the layout, and quoted as it is written
    begin, anchor, finish = map(text.at, (statement.opens, statement.anchor, statement.finish))
    before = text.written[begin:anchor]
    near = max(begin, text.at(statement.near))
    dated = (
        statement.dated
        or DATE_BEFORE.search(text.written, near, anchor)
        or DATE_AFTER.match(text.written, finish)
    )
    day = None if dated is None else match_date(dated)
    if (worded := _worded(ctx, statement, before)) is not None:
        return RepealTiming(worded, day=day)
    for condition in _conditions(text.written[begin:finish], before):
        own = _named_moment(ctx, facts, condition)
        if own is None or own.modality is EffectModality.CONDITIONAL:
            return RepealTiming(EffectModality.CONDITIONAL, condition, day)
    if day is not None:
        return RepealTiming(day=day, evidence=_date_evidence(ctx, statement, dated))
    if dated is not None:  # an impossible date (2月30日) is not "no date"
        return RepealTiming(EffectModality.CONDITIONAL, dated.group(0).strip("，, \u3000"))
    if statement.event:
        event = statement.event.rstrip("，, \u3000")
        return _named_moment(ctx, facts, event) or RepealTiming()
    return _shared_moment(ctx, facts, statement) or _moment_before(ctx, facts, statement)


def _worded(
    ctx: ExtractionContext, statement: RepealStatement, before: str
) -> EffectModality | None:
    """The modality decided by the words alone; None: the moment decides."""

    if _is_report(ctx) or statement.wording is EffectModality.REPORTED:
        return EffectModality.REPORTED
    if ctx.draft:
        return EffectModality.PROPOSED
    if statement.wording is not None:
        return statement.wording
    return EffectModality.PROPOSED if _PROPOSED_CUE.search(before) else None


def _conditions(clause: str, before: str) -> Iterator[str]:
    for match in _CONDITION_CUE.finditer(clause):
        yield match.group("c")
    for match in IF_CLAUSE.finditer(before):
        yield match.group("c") or match.group("d")


def _date_evidence(
    ctx: ExtractionContext, statement: RepealStatement, dated: re.Match[str] | None
) -> tuple[Evidence, ...]:
    """Where the date is written, when the quotation of the statement does not show it."""

    if dated is None or statement.dated is not None:
        return ()
    written = dated.span("wq" if dated.re is DATE_AFTER else "wp")
    return (ctx.span(*statement.layout.place(*written)),)


def _is_report(ctx: ExtractionContext) -> bool:
    """An interpretation reports a repeal; it is not the repealing act."""

    return ctx.kind == "interpretation" or bool(
        _INTERPRETATION.search(f"{ctx.title}|{ctx.text[:60]}")
    )


def _shared_moment(
    ctx: ExtractionContext, facts: FactView, statement: RepealStatement
) -> RepealTiming | None:
    """WP-POL (E1, E6): the date of another document in the clause before this repeal.

    "《B》自2026年1月1日起废止" and then "《A》同时废止": A ends on that day, and not when the
    document that says so commences. Without "同时" the date may be meant for B alone.
    """

    text = statement.layout
    anchor = text.at(statement.anchor)
    said = text.written[anchor : text.at(statement.finish)]
    clauses = _clauses_before(ctx, statement)
    if clauses and (dated := _OTHER_DATED.fullmatch(clauses[-1][1])) is not None:
        start, clause = clauses[-1]
        if _is_subject(ctx, dated.group("title")):
            return None
        if (day := match_date(dated)) is not None and SHARED_MOMENT.search(said):
            place = text.place(start, start + len(clause))
            return RepealTiming(day=day, evidence=(ctx.span(*place),))
        if dated.group("ends"):
            return RepealTiming(EffectModality.UNCLEAR)
    if SHARED_MOMENT.search(said):
        return _other_day(ctx, facts, statement, clauses)
    return None


def _clauses_before(ctx: ExtractionContext, statement: RepealStatement) -> list[tuple[int, str]]:
    """The clauses before a repeal, of its sentence and, when it opens one, of the last."""

    text = statement.layout
    begin, anchor = text.at(statement.opens), text.at(statement.anchor)
    if _CLAUSE_LABEL.sub("", text.written[begin:anchor]).strip() == "":
        opened = len(text.written[:begin].rstrip("。；;！!？? \u3000\n"))
        begin = max(text.written.rfind(mark, 0, opened) for mark in "。；;！!？?\n") + 1
    found = []
    for match in _CLAUSE.finditer(text.written, max(begin, anchor - _NEAR), anchor):
        label = _CLAUSE_LABEL.match(match.group(0))
        start = match.start() + (label.end() if label else 0)
        words = text.written[start : match.end()].rstrip("。；;！!？? \u3000\n")
        blank = len(words) - len(words.lstrip())
        if words.strip():
            found.append((start + blank, words.strip()))
    return found


def _other_day(
    ctx: ExtractionContext,
    facts: FactView,
    statement: RepealStatement,
    clauses: list[tuple[int, str]],
) -> RepealTiming | None:
    """What "同时" means after a day other than the commencement of the document.

    That is a later day said of another document, or for "同日" any other day. It is not
    looked for behind a clause in which the subject itself commences. "自2026年1月1日起适用
    《B》" gives the day; when its role is not plain, or there are several, none is chosen.
    """

    effective = facts.get("effective_on")
    if effective is None:
        return None
    days, others = _days_before(ctx, clauses)
    commenced = effective.value
    if not (
        (_same_day(statement) and any(day != commenced for day in days))
        or (others and any(day > commenced for day in days))
    ):
        return None
    ((day, (start, clause, governs)), *more) = days.items()
    if more or not governs:
        return RepealTiming(EffectModality.UNCLEAR)
    place = statement.layout.place(start, start + len(clause))
    return RepealTiming(day=day, evidence=(ctx.span(*place),))


def _days_before(
    ctx: ExtractionContext, clauses: list[tuple[int, str]]
) -> tuple[dict[date, tuple[int, str, bool]], bool]:
    """The days in the clauses since the subject commenced, each with its clause and whether
    it opens that clause, and whether another document is named there."""

    days: dict[date, tuple[int, str, bool]] = {}
    others = False
    for start, clause in reversed(clauses):
        commences = _SELF_COMMENCES.fullmatch(clause)
        if commences is not None and _is_subject(ctx, commences.group("title")):
            break
        titles = _TITLED.finditer(clause)
        others = others or any(not _is_subject(ctx, title.group("t")) for title in titles)
        for found in _DAY.finditer(clause):
            if (day := match_date(found)) is not None:
                governs = _GOVERNING.fullmatch(clause, 0, found.start()) is not None
                days[day] = (start, clause, governs)
    return days, others


def _same_day(statement: RepealStatement) -> bool:
    text = statement.layout
    said = text.written[text.at(statement.anchor) : text.at(statement.finish)]
    return SAME_DAY.search(said) is not None


def _moment_before(
    ctx: ExtractionContext, facts: FactView, statement: RepealStatement
) -> RepealTiming:
    """The moment named by the nearest clause of the sentence that names one.

    A clause in which the subject commences ("本办法自X起施行") ends the
    search: the repeal goes with it, not with what the sentence said earlier.
    """

    text = statement.layout
    begin = text.at(_wrapped_sentence_start(ctx, statement.opens))
    window = max(begin, text.at(statement.near))
    clauses = list(_CLAUSE.finditer(text.written, window, text.at(statement.anchor)))
    if window > begin and len(clauses) > 1:
        del clauses[0]  # cut in the middle
    for index, found in enumerate(reversed(clauses)):
        label = _CLAUSE_LABEL.match(found.group(0))
        start = found.start() + (label.end() if label else 0)
        clause = text.written[start : found.end()].strip()
        commences = _SELF_COMMENCES.fullmatch(clause)
        if commences is not None and _is_subject(ctx, commences.group("title")):
            return RepealTiming()
        neighbour = _REPEAL.search(clause)
        if neighbour is not None and neighbour.group("event"):
            # "《B》自平台建成之日起废止" followed by "《A》同时废止": the same moment
            clause = neighbour.group("event").rstrip("，, \u3000")
        elif _MOMENT_CLAUSE.match(clause) is None:
            continue
        timing = _named_moment(ctx, facts, clause)
        if timing is None:
            continue
        if timing.day is None:
            return timing
        # a date further away dates what stands next to it, not the repeal
        if index > 0:
            return RepealTiming()
        return RepealTiming(day=timing.day, evidence=(ctx.span(*text.place(start, found.end())),))
    return RepealTiming()


def _wrapped_sentence_start(ctx: ExtractionContext, begin: int) -> int:
    """The start of the sentence; a line broken after a comma does not begin one."""

    for _ in range(_MAX_WRAPPED_LINES):
        last = begin - 1
        while last >= 0 and ctx.text[last].isspace():
            last -= 1
        if last < 0 or ctx.text[last] not in "，,、":
            break
        begin = ctx.sentence_start(last)
    return begin


def _is_subject(ctx: ExtractionContext, title: str | None) -> bool:
    return title is None or normalize_title(title) in ctx.mentions


def _named_moment(ctx: ExtractionContext, facts: FactView, text: str) -> RepealTiming | None:
    """What a moment says about the repeal; None when it names no moment of its own."""

    if _CONNECTIVE.fullmatch(text) or _PROCEDURE_DONE.search(text):
        return None
    if (dated := _MOMENT_DATE.fullmatch(text)) and (day := match_date(dated)) is not None:
        return RepealTiming(day=day)
    own = _SELF_EVENT.fullmatch(text)
    if own is not None and _is_subject(ctx, own.group("title")):
        name = _EVENT_FIELD.get(own.group("event"))
        if name is None:
            return RepealTiming()
        if facts.get(name) is not None:
            return RepealTiming(event=name)
        return RepealTiming(EffectModality.CONDITIONAL, text, event=name)
    return RepealTiming(EffectModality.CONDITIONAL, text)


Exempted = dict[int, tuple[int, int]]  # by where a target begins, the clause before its list


def exempted_from(statement: RepealStatement) -> int:
    """How far back a clause that leaves something out is looked for."""

    return statement.layout.at(max(statement.opens, statement.near))


def exempted_before(written: str, begin: int, until: int) -> Exempted:
    """Every position up to ``until`` that such a clause speaks of, over the titles between."""

    found: Exempted = {}
    for lead in _EXCEPTION_BEFORE.finditer(written, begin, until):
        at = lead.end()
        found.setdefault(at, lead.span("x"))
        while (listed := _LISTED_AFTER.match(written, at, until)) is not None:
            at = listed.end()
            found.setdefault(at, lead.span("x"))
    return found


def exceptions(
    ctx: ExtractionContext, statement: RepealStatement, exempted: Exempted
) -> tuple[Evidence, ...]:
    """The clauses next to the repeal that exempt something from it."""

    found: list[Evidence] = []
    text = statement.layout
    if before := exempted.get(text.at(statement.target.start)):
        found.append(ctx.span(*text.place(*before)))
    title = statement.target.start
    for note in scopes.notes(ctx.text[title : statement.target.end]):
        if scopes.exempts(note.group("n")):
            found.append(ctx.span(title + note.start("n"), title + note.end("n")))
    if statement.carved is not None:
        found.append(ctx.span(*statement.carved))
    if after := _EXCEPTION_AFTER.match(text.written, text.at(statement.finish)):
        group = next(name for name in ("same", "next", "paren") if after.group(name))
        found.append(ctx.span(*text.place(*after.span(group))))
    return tuple(dict.fromkeys(found))
