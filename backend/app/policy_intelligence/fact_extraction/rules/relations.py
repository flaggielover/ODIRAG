"""What the subject says about other policies: repeals, bases, revisions, legal basis."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, replace

from app.policy_intelligence.fact_extraction.candidates import Candidate, FactView
from app.policy_intelligence.fact_extraction.context import ExtractionContext
from app.policy_intelligence.fact_extraction.patterns import (
    _BASED_ON,
    _BASIS,
    _NUMBER,
    _REVISES,
    _TRANSITION,
    _VERSION,
)
from app.policy_intelligence.fact_extraction.rules.repeal_statements import (
    RepealStatement,
    repeal_statements,
)
from app.policy_intelligence.fact_extraction.rules.repeals import (
    Exempted,
    RepealTiming,
    exceptions,
    exempted_before,
    exempted_from,
    repeal_timing,
)
from app.policy_intelligence.fact_extraction.values import normalize_title
from app.policy_intelligence.identity import document_number_key
from app.policy_intelligence.models import (
    Evidence,
    PolicyRelation,
    RelationKind,
    RepealScope,
    TargetIdentity,
)

_PATTERNS = (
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
        relation.effective_event,
    )


def revised_version(ctx: ExtractionContext, facts: FactView) -> list[Candidate]:
    """ "修订后的《subject》": the text calls the subject itself a revised version."""

    own = _own_number(facts)
    for match in _REVISES.finditer(ctx.text):
        if _target_identity(ctx, RelationKind.REVISES, _named(match), own) is None:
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
    same: dict[tuple[object, ...], list[PolicyRelation]] = {}
    for relation in _statements(ctx, facts):
        same.setdefault(relation_key(relation), []).append(relation)
    return [replace(_merged(statements), issuers=names) for statements in same.values()]


def _own_number(facts: FactView) -> str | None:
    number = facts.get("document_number")
    return None if number is None else document_number_key(number.value)


def _statements(ctx: ExtractionContext, facts: FactView) -> Iterator[PolicyRelation]:
    own_number = _own_number(facts)
    repeals = repeal_statements(ctx)
    shared = _Shared(ctx, facts, repeals)
    for statement in repeals:
        target = statement.target
        named = _Named(target.title, _number_in(target.note), target.former)
        identity = _target_identity(ctx, RelationKind.REPEALS, named, own_number)
        if identity is not None:  # a policy does not repeal or rest on itself
            yield _repeal(ctx, shared, statement, named, identity)
    for kind, pattern in _PATTERNS:
        for match in pattern.finditer(ctx.text):
            named = _named(match)
            identity = _target_identity(ctx, kind, named, own_number)
            if identity is not None:
                yield PolicyRelation(
                    kind,
                    ctx.subject,
                    named.title,
                    named.number,
                    ctx.evidence(match),
                    target_identity=identity,
                )


def _merged(statements: list[PolicyRelation]) -> PolicyRelation:
    """The first of the statements that say the same, with what the others add."""

    first = statements[0]
    if len(statements) == 1:
        return first
    evidence = dict.fromkeys(item.evidence for item in statements)
    # the repeated statement's transition clauses and exceptions are kept as well
    return replace(
        first,
        corroborating=tuple(item for item in evidence if item != first.evidence),
        transition=tuple(dict.fromkeys(x for item in statements for x in item.transition)),
        exceptions=tuple(dict.fromkeys(x for item in statements for x in item.exceptions)),
    )


@dataclass(frozen=True, slots=True)
class _Named:
    """A document as a statement names it."""

    title: str
    number: str | None
    former: bool = False  # "原《T》"


def _number_in(note: str) -> str | None:
    found = _NUMBER.search(note)
    return found.group(0) if found else None


def _named(match: re.Match[str]) -> _Named:
    return _Named(match.group("t"), _number_in(match.groupdict().get("paren") or ""))


def _target_identity(
    ctx: ExtractionContext, kind: RelationKind, named: _Named, own_number: str | None
) -> TargetIdentity | None:
    """How the target relates to the subject; None when it *is* the subject.

    P9-02/03-R: compare 文号 (normalised) before calling a same-titled target the
    subject itself. Different numbers: an earlier (or other) version. A number on
    one side only: cannot be told apart; a repeal is kept as unresolved, never
    applied to either by guess.
    """

    if normalize_title(named.title) not in ctx.mentions:
        return TargetIdentity.NAMED
    target_key = document_number_key(named.number)
    if own_number is not None and target_key is not None:
        return TargetIdentity.DISTINCT_VERSION if target_key != own_number else None
    # "原《T》" names a former version explicitly, but not which one
    if kind is RelationKind.REPEALS and (own_number or target_key or named.former):
        return TargetIdentity.UNRESOLVED
    return None


class _Shared:
    """What a sentence says of every document it repeals, read once and not once for each.

    The time a sentence takes would otherwise grow with the square of the number of its
    targets (G6). Nothing here depends on the target.
    """

    def __init__(
        self, ctx: ExtractionContext, facts: FactView, statements: list[RepealStatement]
    ) -> None:
        # the last target by where the search for exceptions begins; targets are in text order
        self._reach = {
            exempted_from(item): item.layout.at(item.target.start) for item in statements
        }
        self._exempted: dict[int, Exempted] = {}
        self._ctx = ctx
        self._facts = facts
        self._timings: dict[tuple[object, ...], RepealTiming] = {}
        self._transitions: dict[tuple[int, int], tuple[Evidence, ...]] = {}

    def timing(self, statement: RepealStatement) -> RepealTiming:
        key = (
            statement.opens,
            statement.near,
            statement.anchor,
            statement.finish,
            statement.wording,
            statement.event,
            statement.dated and (statement.dated.re, statement.dated.span()),
        )
        if key not in self._timings:
            self._timings[key] = repeal_timing(self._ctx, self._facts, statement)
        return self._timings[key]

    def transition(self, statement: RepealStatement) -> tuple[Evidence, ...]:
        """The transition clauses of the repeal sentence and the one after it."""

        key = (statement.anchor, statement.finish)
        if key not in self._transitions:
            begin = self._ctx.sentence_start(statement.anchor)
            finish = self._ctx.sentence_end(self._ctx.sentence_end(statement.finish))
            self._transitions[key] = tuple(
                self._ctx.evidence(found)
                for found in _TRANSITION.finditer(self._ctx.text, begin, finish)
            )
        return self._transitions[key]

    def exceptions(self, statement: RepealStatement) -> tuple[Evidence, ...]:
        begin = exempted_from(statement)
        if begin not in self._exempted:
            written = statement.layout.written
            self._exempted[begin] = exempted_before(written, begin, self._reach[begin])
        return exceptions(self._ctx, statement, self._exempted[begin])


def _repeal(
    ctx: ExtractionContext,
    shared: _Shared,
    statement: RepealStatement,
    named: _Named,
    identity: TargetIdentity,
) -> PolicyRelation:
    timing = shared.timing(statement)
    parts = statement.target.parts
    version = _VERSION.search(named.title)
    heading = () if statement.heading is None else (ctx.span(*statement.heading),)
    return PolicyRelation(
        RelationKind.REPEALS,
        ctx.subject,
        named.title,
        named.number,
        ctx.span(statement.start, statement.end),
        modality=timing.modality,
        scope=RepealScope.PARTIAL if parts else RepealScope.WHOLE,
        parts=parts,
        effective_from=timing.day,
        condition=timing.condition,
        transition=shared.transition(statement),
        target_version=(version.group("v") or version.group("w")) if version else None,
        target_identity=identity,
        exceptions=shared.exceptions(statement),
        effective_event=timing.event,
        effective_evidence=(*heading, *timing.evidence),
    )
