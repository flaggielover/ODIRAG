"""What the subject says about other policies: repeals, bases, revisions, legal basis."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import replace

from app.policy_intelligence.fact_extraction.candidates import Candidate, FactView
from app.policy_intelligence.fact_extraction.context import ExtractionContext
from app.policy_intelligence.fact_extraction.patterns import (
    _BASED_ON,
    _BASIS,
    _CONDITION_CUE,
    _INTERPRETATION,
    _NUMBER,
    _PROPOSED_CUE,
    _REPEAL,
    _REPEAL_DATE_BEFORE,
    _REPORT_CUE,
    _REVISES,
    _TRANSITION,
    _VERSION,
)
from app.policy_intelligence.fact_extraction.values import match_date, normalize_title
from app.policy_intelligence.identity import document_number_key
from app.policy_intelligence.models import (
    EffectModality,
    PolicyRelation,
    RelationKind,
    RepealScope,
    TargetIdentity,
)

_PATTERNS = (
    (RelationKind.REPEALS, _REPEAL),
    (RelationKind.BASED_ON, _BASED_ON),
    (RelationKind.REVISES, _REVISES),
    (RelationKind.LEGAL_BASIS, _BASIS),
)


def relation_key(relation: PolicyRelation) -> tuple[object, ...]:
    """What makes two statements in one document the same relation (round 6).

    Kind, normalised target title, normalised target 文号, target identity, the
    repealed parts, modality, scope, effective date, condition and version. Two
    statements differing in any of these are two relations (another version,
    another article, another condition); statements equal in all are one relation
    with several pieces of evidence.
    """

    parts = re.sub(r"\s+", "", relation.parts) if relation.parts else None
    return (
        relation.kind,
        normalize_title(relation.target_title),
        document_number_key(relation.target_number),
        relation.target_identity,
        parts,
        relation.modality,
        relation.scope,
        relation.effective_from,
        relation.condition,
        relation.target_version,
    )


def revised_version(ctx: ExtractionContext, facts: FactView) -> list[Candidate]:
    """ "修订后的《subject》": the text calls the subject itself a revised version."""

    own = _own_number(facts)
    for match in _REVISES.finditer(ctx.text):
        if _target_identity(ctx, RelationKind.REVISES, match, own) is None:
            return [
                Candidate(
                    "revised_version",
                    True,
                    (ctx.evidence(match),),
                    "revision_statement",
                    "the text calls the subject a revised version; the earlier"
                    " version is repealed only where a repeal is stated",
                )
            ]
    return []


def relations(ctx: ExtractionContext, facts: FactView) -> list[PolicyRelation]:
    """Every relation once, in text order within its kind.

    Round 6: the identity of a target is decided first; only a relation that is
    actually kept enters the de-duplication index, keyed on everything that
    makes it a different statement. A dropped self-reference therefore cannot
    hide a later repeal of another version, and two versions of one title stay
    two relations. A repeated statement adds its evidence to the kept relation.
    """

    issuers = facts.get("issuers")
    names = () if issuers is None else tuple(issuers.value)
    kept: dict[tuple[object, ...], PolicyRelation] = {}
    for relation in _statements(ctx, _own_number(facts)):
        key = relation_key(relation)
        kept[key] = _merge(kept[key], relation) if key in kept else relation
    return [replace(relation, issuers=names) for relation in kept.values()]


def _own_number(facts: FactView) -> str | None:
    number = facts.get("document_number")
    return None if number is None else document_number_key(number.value)


def _statements(ctx: ExtractionContext, own_number: str | None) -> Iterator[PolicyRelation]:
    for kind, pattern in _PATTERNS:
        for match in pattern.finditer(ctx.text):
            identity = _target_identity(ctx, kind, match, own_number)
            if identity is None:
                continue  # a policy does not repeal or rest on itself
            if kind is RelationKind.REPEALS:
                yield _repeal(ctx, match, identity)
            else:
                yield PolicyRelation(
                    kind,
                    ctx.subject,
                    match.group("t"),
                    _target_number(match),
                    ctx.evidence(match),
                    target_identity=identity,
                )


def _merge(first: PolicyRelation, repeated: PolicyRelation) -> PolicyRelation:
    corroborating = first.corroborating
    if repeated.evidence not in {first.evidence, *corroborating}:
        corroborating = (*corroborating, repeated.evidence)
    # the repeated statement's transition clauses are kept as well
    transition = first.transition + tuple(
        clause for clause in repeated.transition if clause not in first.transition
    )
    return replace(first, corroborating=corroborating, transition=transition)


def _target_number(match: re.Match[str]) -> str | None:
    found = _NUMBER.search(match.groupdict().get("paren") or "")
    return found.group(0) if found else None


def _target_identity(
    ctx: ExtractionContext, kind: RelationKind, match: re.Match[str], own_number: str | None
) -> TargetIdentity | None:
    """How the target relates to the subject; None when it *is* the subject.

    P9-02/03-R: compare 文号 (normalised) before calling a same-titled target the
    subject itself. Different numbers: an earlier (or other) version. A number on
    one side only: cannot be told apart; a repeal is kept as unresolved, never
    applied to either by guess.
    """

    if normalize_title(match.group("t")) not in ctx.mentions:
        return TargetIdentity.NAMED
    target_key = document_number_key(_target_number(match))
    if own_number is not None and target_key is not None:
        return TargetIdentity.DISTINCT_VERSION if target_key != own_number else None
    # "原《T》" names a former version explicitly, but not which one
    if kind is RelationKind.REPEALS and (
        own_number or target_key or match.group(0).startswith("原")
    ):
        return TargetIdentity.UNRESOLVED
    return None


def _repeal(
    ctx: ExtractionContext, match: re.Match[str], identity: TargetIdentity
) -> PolicyRelation:
    begin, finish = ctx.sentence_start(match.start()), ctx.sentence_end(match.end())
    before = ctx.text[begin : match.start()]
    modality, condition = _repeal_modality(ctx, before, ctx.text[begin : match.end()])
    when = match_date(match)
    if when is None and (prior := _REPEAL_DATE_BEFORE.search(before)):
        when = match_date(prior)
    # transition clauses: the repeal sentence and the one after it
    transition = tuple(
        ctx.evidence(found)
        for found in _TRANSITION.finditer(ctx.text, begin, ctx.sentence_end(finish))
    )
    parts = match.group("parts")
    version = _VERSION.search(match.group("t"))
    return PolicyRelation(
        RelationKind.REPEALS,
        ctx.subject,
        match.group("t"),
        _target_number(match),
        ctx.evidence(match),
        modality=modality,
        scope=RepealScope.PARTIAL if parts else RepealScope.WHOLE,
        parts=parts.strip() if parts else None,
        effective_from=when,
        condition=condition,
        transition=transition,
        target_version=(version.group("v") or version.group("w")) if version else None,
        target_identity=identity,
    )


def _repeal_modality(
    ctx: ExtractionContext, before: str, clause: str
) -> tuple[EffectModality, str | None]:
    """Reported outranks proposed, which outranks conditional (and its condition)."""

    if _is_report(ctx) or _REPORT_CUE.search(clause):
        return EffectModality.REPORTED, None
    if ctx.draft or _PROPOSED_CUE.search(before):
        return EffectModality.PROPOSED, None
    if condition := _CONDITION_CUE.search(clause):
        return EffectModality.CONDITIONAL, condition.group("c")
    return EffectModality.DEFINITE, None


def _is_report(ctx: ExtractionContext) -> bool:
    """An interpretation reports a repeal; it is not the repealing act."""

    return ctx.kind == "interpretation" or bool(
        _INTERPRETATION.search(f"{ctx.title}|{ctx.text[:60]}")
    )
