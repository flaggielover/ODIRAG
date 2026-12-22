"""Level, jurisdiction, interpreter, scope and the explicit precedence rule."""

from __future__ import annotations

from app.policy_intelligence.fact_extraction.binding import SubjectBinder
from app.policy_intelligence.fact_extraction.bodies import admin_level, jurisdiction
from app.policy_intelligence.fact_extraction.candidates import Candidate, FactView
from app.policy_intelligence.fact_extraction.context import ExtractionContext
from app.policy_intelligence.fact_extraction.patterns import (
    _INTERPRETER,
    _PRECEDENCE,
    _SCOPE,
    _SCOPE_EXCLUDED,
)
from app.policy_intelligence.models import FactStatus


def attributes(ctx: ExtractionContext, facts: FactView) -> list[Candidate]:
    return [
        *_level(facts),
        *_region(facts),
        *_interpreter(ctx),
        *_scope(ctx, facts),
        *_scope_exclusions(ctx),
        *_precedence(ctx),
    ]


def _level(facts: FactView) -> list[Candidate]:
    issuers = facts.get("issuers")
    level = None if issuers is None else admin_level(issuers.value)
    if issuers is None or level is None:
        return []
    return [
        Candidate(
            "admin_level",
            level,
            issuers.evidence,
            "issuer_names",
            "level of the issuing bodies, read from their names",
            status=FactStatus.DERIVED,
        )
    ]


def _region(facts: FactView) -> list[Candidate]:
    issuers, number = facts.get("issuers"), facts.get("document_number")
    region = jurisdiction(
        [] if issuers is None else issuers.value, None if number is None else number.value
    )
    if region is None:
        return []
    premises = tuple(
        item for fact in (issuers, number) if fact is not None for item in fact.evidence
    )
    return [
        Candidate(
            "jurisdiction",
            region,
            premises,
            "issuer_or_number_region",
            "region named by the issuing bodies or the 文号 prefix",
            status=FactStatus.DERIVED,
        )
    ]


def _interpreter(ctx: ExtractionContext) -> list[Candidate]:
    match = _INTERPRETER.search(ctx.text)
    if match is None:
        return []
    body = match.group("x") or match.group("y")
    return [Candidate("interpreter", body, (ctx.evidence(match),), "interpreter")]


def _scope(ctx: ExtractionContext, facts: FactView) -> list[Candidate]:
    binder = SubjectBinder.of(ctx, facts)
    for match in _SCOPE.finditer(ctx.text):
        if binder.is_subject(match.start()):
            scope = match.group("x").strip()
            return [Candidate("scope", scope, (ctx.evidence(match),), "applies_to")]
    return []


def _scope_exclusions(ctx: ExtractionContext) -> list[Candidate]:
    excluded = list(_SCOPE_EXCLUDED.finditer(ctx.text))
    if not excluded:
        return []
    return [
        Candidate(
            "scope_exclusions",
            [(match["x"] or match["y"] or match["z"]).strip() for match in excluded],
            tuple(ctx.evidence(match) for match in excluded),
            "scope_exclusion",
            "negated or excepted scope; never part of ``scope``",
        )
    ]


def _precedence(ctx: ExtractionContext) -> list[Candidate]:
    match = _PRECEDENCE.search(ctx.text)
    if match is None:
        return []
    return [
        Candidate(
            "precedence_rule",
            {"other": match.group("other").strip(), "prevails": match.group("winner")},
            (ctx.evidence(match),),
            "explicit_precedence",
            "governs conflicting provisions; it does not settle document metadata",
        )
    ]
