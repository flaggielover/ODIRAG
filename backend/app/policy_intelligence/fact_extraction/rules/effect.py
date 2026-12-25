"""When the subject takes effect: definite, proposed, conditional, or by an event.

Every explicit statement is read (round 7): definite ones must agree, and a
proposed or conditional one never hides a later definite one.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.policy_intelligence.fact_extraction.binding import SubjectBinder
from app.policy_intelligence.fact_extraction.candidates import (
    Candidate,
    DatedStatement,
    DerivedDate,
    FactView,
)
from app.policy_intelligence.fact_extraction.context import ExtractionContext
from app.policy_intelligence.fact_extraction.patterns import (
    _EFFECTIVE,
    _EFFECTIVE_ON_ISSUE,
    _EVENT_FIELD,
)
from app.policy_intelligence.fact_extraction.repeal_words import PREDICATE
from app.policy_intelligence.fact_extraction.resolution import settle_effective_on
from app.policy_intelligence.fact_extraction.values import match_date
from app.policy_intelligence.models import EffectModality, FactStatus

_OF_A_TITLE = re.compile(r"\s*的\s*《")

_Explicit = dict[EffectModality, list[DatedStatement]]

# Without a definite date only one tentative date is kept, the first kind found here.
TENTATIVE_PRIORITY = (
    (EffectModality.PROPOSED, "proposed_effective_on"),
    (EffectModality.CONDITIONAL, "conditional_effective_on"),
)


@dataclass(slots=True)
class _EventClauses:
    """The subject's "自印发/发布/公布之日起施行" clauses, by what they establish."""

    tentative: list[Candidate] = field(default_factory=list)
    derived: list[DerivedDate] = field(default_factory=list)
    undated: re.Match[str] | None = None


def effective_dates(ctx: ExtractionContext, facts: FactView) -> list[Candidate]:
    binder = SubjectBinder.of(ctx, facts)
    explicit = _explicit_statements(ctx, binder)
    definite = explicit.get(EffectModality.DEFINITE, [])
    clauses = _event_clauses(ctx, binder, facts)
    effective = settle_effective_on(definite, clauses.derived)

    # The order of the candidates is the order of the record's facts: a stated or
    # tentative date, the rule of a tentative event clause, then what events add.
    if effective is not None and effective.status is FactStatus.STATED:
        return [effective, *clauses.tentative]
    candidates = [] if definite else _tentative_date(explicit)
    candidates.extend(clauses.tentative)
    if effective is not None:
        candidates.append(effective)
    elif clauses.undated is not None:
        candidates.append(_undated_rule(ctx, clauses.undated))
    return candidates


def _explicit_statements(ctx: ExtractionContext, binder: SubjectBinder) -> _Explicit:
    """Statements that give a calendar date, by modality."""

    explicit: _Explicit = {}
    for match in _EFFECTIVE.finditer(ctx.text):
        if _dates_repealed_document(ctx, match):
            continue
        if not binder.is_subject(match.start()) or (effective := match_date(match)) is None:
            continue
        verb = match.group("verb") or match.group("label")
        mode, condition = ctx.modality(match.end())
        attributes: dict[str, object] = {"modality": mode.value, "verb": verb}
        if condition:
            attributes["condition"] = condition
        explicit.setdefault(mode, []).append(
            DatedStatement(effective, ctx.evidence(match), f"effective_{verb}", attributes)
        )
    return explicit


def _dates_repealed_document(ctx: ExtractionContext, match: re.Match[str]) -> bool:
    """ "废止2015年1月1日起施行的《乙办法》": the date tells which document is repealed."""

    if _OF_A_TITLE.match(ctx.text, match.end()) is None:
        return False
    clause = ctx.text[ctx.sentence_start(match.start()) : match.start()]
    return PREDICATE.search(re.split(r"[，,：:]", clause)[-1]) is not None


def _tentative_date(explicit: _Explicit) -> list[Candidate]:
    for mode, name in TENTATIVE_PRIORITY:
        if statements := explicit.get(mode):
            first = statements[0]
            return [
                Candidate(
                    name, first.value, (first.evidence,), first.rule, attributes=first.attributes
                )
            ]
    return []


def _event_clauses(ctx: ExtractionContext, binder: SubjectBinder, facts: FactView) -> _EventClauses:
    """Read every clause; its subject is decided before anything is taken from it.

    A clause of another document is skipped entirely and the search goes on. Only
    the subject's own 印发/发布/公布 event (bound to it through the title) dates a
    clause; the 成文 date is a different event. A proposed or conditional clause
    never yields a definite date (round 7).
    """

    clauses = _EventClauses()
    for match in _EFFECTIVE_ON_ISSUE.finditer(ctx.text):
        if not binder.is_subject(match.start()):
            continue
        event = match.group("event")
        mode, condition = ctx.modality(match.end())
        if mode is not EffectModality.DEFINITE:
            clauses.tentative.append(_tentative_rule(ctx, match, mode, condition))
        elif (dated := facts.get(_EVENT_FIELD[event])) is not None:
            premises = (ctx.evidence(match), *dated.evidence)
            clauses.derived.append(DerivedDate(dated.value, premises, event))
        elif clauses.undated is None:
            clauses.undated = match
    return clauses


def _tentative_rule(
    ctx: ExtractionContext, match: re.Match[str], mode: EffectModality, condition: str | None
) -> Candidate:
    attributes: dict[str, object] = {"event": match.group("event"), "modality": mode.value}
    if condition:
        attributes["condition"] = condition
    return Candidate(
        "effective_rule",
        match.group(0),
        (ctx.evidence(match),),
        "effective_on_event",
        f"a {mode.value} statement; no definite effective date is derived",
        attributes,
    )


def _undated_rule(ctx: ExtractionContext, match: re.Match[str]) -> Candidate:
    event = match.group("event")
    return Candidate(
        "effective_rule",
        match.group(0),
        (ctx.evidence(match),),
        "effective_on_event",
        f"the {event} date is not stated; the 成文 date is a different event",
        {"event": event},
    )
