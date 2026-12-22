"""Narrated events of the subject: "DATE X印发/发布/公布《subject》"."""

from __future__ import annotations

from app.policy_intelligence.fact_extraction.binding import SubjectBinder, SubjectBinding
from app.policy_intelligence.fact_extraction.bodies import split_issuers
from app.policy_intelligence.fact_extraction.candidates import Candidate, DatedStatement, FactView
from app.policy_intelligence.fact_extraction.context import ExtractionContext
from app.policy_intelligence.fact_extraction.patterns import (
    _ANY_TITLE,
    _EVENT_FIELD,
    _NARRATIVE_ISSUE,
    _PLANNED_EVENT,
)
from app.policy_intelligence.fact_extraction.resolution import settle
from app.policy_intelligence.fact_extraction.values import match_date
from app.policy_intelligence.models import FactStatus

_Statements = dict[str, list[DatedStatement]]


def narrated_events(ctx: ExtractionContext, facts: FactView) -> list[Candidate]:
    issuers, own, uncertain = _read(ctx, SubjectBinder.of(ctx, facts))
    candidates = [*issuers]
    for field, statements in own.items():
        unresolved = uncertain.get(field, [])
        note = "the title is shared with an unconfirmed version" if unresolved else None
        if event := settle(field, statements, note, unresolved=unresolved):
            candidates.append(event)
    candidates.extend(_unresolved(field, found) for field, found in uncertain.items())
    return candidates


def _read(
    ctx: ExtractionContext, binder: SubjectBinder
) -> tuple[list[Candidate], _Statements, _Statements]:
    """Issuers, the subject's events by field, and events of an unconfirmed version."""

    issuers: list[Candidate] = []
    own: _Statements = {}
    uncertain: _Statements = {}
    text = ctx.text
    for match in _NARRATIVE_ISSUE.finditer(text):
        named = _ANY_TITLE.search(text, match.start("t") - 1)
        if named is None:
            continue
        binding = binder.title(
            text[match.start() : named.start()], named, text[named.end() : named.end() + 90]
        )
        issued = match_date(match)
        if binding is SubjectBinding.OTHER or issued is None:
            continue
        verb = match.group("verb")
        evidence = ctx.evidence(match)
        intended = _PLANNED_EVENT.search(text, max(0, match.start() - 40), match.start())
        if not intended:  # "拟于2020年12月1日印发" does not say that it was issued
            collection = own if binding is SubjectBinding.SELF else uncertain
            collection.setdefault(_EVENT_FIELD[verb], []).append(
                DatedStatement(issued, evidence, "narrative_issue_date", {"event": verb})
            )
        if binding is SubjectBinding.SELF and match.group("issuer"):
            names = split_issuers(match.group("issuer"))
            issuers.append(Candidate("issuers", names, (evidence,), "narrative"))
    return issuers, own, uncertain


def _unresolved(field: str, statements: list[DatedStatement]) -> Candidate:
    return Candidate(
        f"{field}_subject_unresolved",
        sorted({item.value.isoformat() for item in statements}),
        tuple(item.evidence for item in statements),
        "numbered_namesake",
        "the event names a numbered version but the subject's number is unknown",
        status=FactStatus.UNKNOWN,
    )
