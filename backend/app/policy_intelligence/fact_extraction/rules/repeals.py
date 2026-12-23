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
    _MOMENT_CLAUSE,
    _MOMENT_DATE,
    _PROCEDURE_DONE,
    _PROPOSED_CUE,
    _REPEAL,
    _SELF_COMMENCES,
    _SELF_EVENT,
)
from app.policy_intelligence.fact_extraction.repeal_words import DATE_AFTER, DATE_BEFORE, IF_CLAUSE
from app.policy_intelligence.fact_extraction.rules.repeal_statements import RepealStatement
from app.policy_intelligence.fact_extraction.values import match_date, normalize_title
from app.policy_intelligence.models import EffectModality, Evidence

_NOTE = re.compile(r"[（(](?P<n>[^（）()]{1,80})[）)]")
_MAX_WRAPPED_LINES = 4
# how far before a repeal, within its sentence, its moment or exception is looked for
_LOOK_BACK = 400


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

    begin = ctx.sentence_start(statement.anchor)
    before = ctx.text[begin : statement.anchor]
    dated = _stated_date(ctx, statement, begin)
    day = None if dated is None else match_date(dated)
    if (worded := _worded(ctx, statement, before)) is not None:
        return RepealTiming(worded, day=day)
    for condition in _conditions(ctx.text[begin : statement.finish], before):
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
    return _moment_before(ctx, facts, statement.anchor)


def _stated_date(
    ctx: ExtractionContext, statement: RepealStatement, begin: int
) -> re.Match[str] | None:
    window = max(begin, statement.anchor - _LOOK_BACK)
    return (
        statement.dated
        or DATE_BEFORE.search(ctx.text, window, statement.anchor)
        or DATE_AFTER.match(ctx.text, statement.finish)
    )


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
    return (ctx.span(*dated.span("wq" if dated.re is DATE_AFTER else "wp")),)


def _is_report(ctx: ExtractionContext) -> bool:
    """An interpretation reports a repeal; it is not the repealing act."""

    return ctx.kind == "interpretation" or bool(
        _INTERPRETATION.search(f"{ctx.title}|{ctx.text[:60]}")
    )


def _moment_before(ctx: ExtractionContext, facts: FactView, position: int) -> RepealTiming:
    """The moment named by the nearest clause of the sentence that names one.

    A clause in which the subject commences ("本办法自X起施行") ends the
    search: the repeal goes with it, not with what the sentence said earlier.
    """

    begin = _wrapped_sentence_start(ctx, position)
    window = max(begin, position - _LOOK_BACK)
    clauses = list(_CLAUSE.finditer(ctx.text, window, position))
    if window > begin and len(clauses) > 1:
        del clauses[0]  # cut in the middle
    for index, found in enumerate(reversed(clauses)):
        label = _CLAUSE_LABEL.match(found.group(0))
        start = found.start() + (label.end() if label else 0)
        text = ctx.text[start : found.end()].strip()
        commences = _SELF_COMMENCES.fullmatch(text)
        if commences is not None and _is_subject(ctx, commences.group("title")):
            return RepealTiming()
        neighbour = _REPEAL.search(text)
        if neighbour is not None and neighbour.group("event"):
            # "《B》自平台建成之日起废止" followed by "《A》同时废止": the same moment
            text = neighbour.group("event").rstrip("，, \u3000")
        elif _MOMENT_CLAUSE.match(text) is None:
            continue
        timing = _named_moment(ctx, facts, text)
        if timing is None:
            continue
        if timing.day is None:
            return timing
        # a date further away dates what stands next to it, not the repeal
        if index > 0:
            return RepealTiming()
        return RepealTiming(day=timing.day, evidence=(ctx.span(start, found.end()),))
    return RepealTiming()


def _wrapped_sentence_start(ctx: ExtractionContext, position: int) -> int:
    """The start of the sentence; a line broken after a comma does not begin one."""

    begin = ctx.sentence_start(position)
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


def exceptions(ctx: ExtractionContext, statement: RepealStatement) -> tuple[Evidence, ...]:
    """The clauses next to the repeal that exempt something from it."""

    found: list[Evidence] = []
    begin = max(ctx.sentence_start(statement.anchor), statement.anchor - _LOOK_BACK)
    if before := _EXCEPTION_BEFORE.search(ctx.text, begin, statement.target.start):
        found.append(ctx.span(*before.span("x")))
    for note in _NOTE.finditer(ctx.text, statement.target.start, statement.target.end):
        if note.group("n").endswith(("除外", "不在此限", "不受此限")):
            found.append(ctx.span(*note.span("n")))
    if statement.carved is not None:
        found.append(ctx.span(*statement.carved))
    if after := _EXCEPTION_AFTER.match(ctx.text, statement.finish):
        group = next(name for name in ("same", "next", "paren") if after.group(name))
        found.append(ctx.span(*after.span(group)))
    return tuple(dict.fromkeys(found))
