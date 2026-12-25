"""Evidence-bound policy facts.

Every fact carries its status:

* ``stated``  - the value is written in the cited text span;
* ``derived`` - computed from stated facts by a named rule (for example an
  expiry date from "自X起实施" plus "有效期N年"); the derivation is recorded;
* ``unknown`` - the corpus does not state it.

Nothing is ever upgraded from derived to stated, and legal effect, priority or
repeal are never inferred from dates, issuer rank or newer versions alone.

``attributes`` qualify a fact without changing its value: the event a date
belongs to (印发 / 发布 / 公布 / 成文), the modality of an effect statement
(definite / proposed / conditional) and its condition, the raw wording of a
period ("三年六个月"), the counting convention of a derived window.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from dataclasses import field as _field
from datetime import date
from enum import StrEnum
from typing import Any


class FactStatus(StrEnum):
    STATED = "stated"
    DERIVED = "derived"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class Evidence:
    document_id: str
    start: int
    end: int
    quote: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "document_id": self.document_id,
            "start": self.start,
            "end": self.end,
            "quote": self.quote,
        }


@dataclass(frozen=True, slots=True)
class PolicyFact:
    field: str
    value: Any
    status: FactStatus
    evidence: tuple[Evidence, ...]
    rule: str
    note: str | None = None
    attributes: Mapping[str, Any] = _field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "field": self.field,
            "value": _plain(self.value),
            "status": self.status.value,
            "rule": self.rule,
            "note": self.note,
            "attributes": {key: _plain(value) for key, value in self.attributes.items()},
            "evidence": [item.as_dict() for item in self.evidence],
        }


def _plain(value: Any) -> Any:
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


class EffectModality(StrEnum):
    """How an effect (施行) or repeal statement is worded."""

    DEFINITE = "definite"  # 自DATE起施行 / 《A》同时废止
    PROPOSED = "proposed"  # 拟自… / 征求意见稿 / 草案
    CONDITIONAL = "conditional"  # 经…批准后 / 待…后 / 如…
    REPORTED = "reported"  # an interpretation or report says it happened; not the act itself
    UNCLEAR = "unclear"  # it speaks of an ending, but not in a way that is understood (WP-POL)


class RepealScope(StrEnum):
    WHOLE = "whole"
    PARTIAL = "partial"  # 第五条 / 中与本办法不一致的规定 / 有关规定


class TargetIdentity(StrEnum):
    """How a relation's target relates to the subject when both have the same title."""

    NAMED = "named"  # a differently titled policy, or a same-titled one already told apart
    DISTINCT_VERSION = "distinct_version"  # same title, different 文号: another version
    UNRESOLVED = "unresolved"  # same title, 文号 missing on one side: may be the subject itself


class RelationKind(StrEnum):
    REPEALS = "repeals"  # 《A》同时废止 - stated repeal
    BASED_ON = "based_on"  # 在《A》基础上制定 - NOT a repeal
    REVISES = "revises"  # 修订了《A》/ 新修订的《A》 - a new version, repeal not stated
    LEGAL_BASIS = "legal_basis"  # 根据/依据《A》


@dataclass(frozen=True, slots=True)
class PolicyRelation:
    """A statement in one policy about another.

    ``target_identity`` says whether a target with the subject's own title is another
    version (different 文号) or cannot be told apart from the subject (unresolved).

    For ``REPEALS`` the statement is modelled, not just its target: who makes it
    (``issuers`` of the source), what exactly (``target_number``,
    ``target_version``, ``scope``/``parts``), from when (``effective_from`` when the
    repeal names its own date, else the source's effective date), under which
    ``condition``, with which ``transition`` clauses and ``exceptions``, and whether the text is the
    repealing act or a report of it (``modality``). Nothing is resolved here.
    """

    kind: RelationKind
    source_title: str  # the policy making the statement
    target_title: str
    target_number: str | None
    evidence: Evidence
    modality: EffectModality = EffectModality.DEFINITE
    scope: RepealScope = RepealScope.WHOLE
    parts: str | None = None
    effective_from: date | None = None
    condition: str | None = None
    transition: tuple[Evidence, ...] = ()
    issuers: tuple[str, ...] = ()
    target_version: str | None = None
    # P9-02/03-R: a same-titled target is kept as another version only when the 文号
    # tell them apart; when they cannot, the identity is unresolved, never guessed.
    target_identity: TargetIdentity = TargetIdentity.NAMED
    # Round 6: further statements of this same relation in the same document (same
    # kind, target, normalised 文号, identity, parts, modality, date and condition).
    # They are evidence for the one relation, not separate relations.
    corroborating: tuple[Evidence, ...] = ()
    # PI-2 (S5): what the repeal leaves out ("但已批准的项目除外")
    exceptions: tuple[Evidence, ...] = ()
    # PI-2 (S4): the field of the source's own event the repeal takes effect with
    # ("自本办法印发之日起废止" -> issued_on); None: the source's own commencement
    effective_event: str | None = None
    # where ``effective_from`` is written, when that is outside ``evidence``
    effective_evidence: tuple[Evidence, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        identity = (
            {}
            if self.target_identity is TargetIdentity.NAMED
            else {"target_identity": self.target_identity.value}
        )
        corroborating = (
            {"corroborating": [item.as_dict() for item in self.corroborating]}
            if self.corroborating
            else {}
        )
        added: dict[str, Any] = {
            name: [item.as_dict() for item in evidence]
            for name, evidence in (
                ("exceptions", self.exceptions),
                ("effective_evidence", self.effective_evidence),
            )
            if evidence
        }
        if self.effective_event is not None:
            added["effective_event"] = self.effective_event
        return {
            **identity,
            **corroborating,
            **added,
            "kind": self.kind.value,
            "source_title": self.source_title,
            "target_title": self.target_title,
            "target_number": self.target_number,
            "target_version": self.target_version,
            "modality": self.modality.value,
            "scope": self.scope.value,
            "parts": self.parts,
            "effective_from": (
                None if self.effective_from is None else self.effective_from.isoformat()
            ),
            "condition": self.condition,
            "transition": [item.as_dict() for item in self.transition],
            "issuers": list(self.issuers),
            "evidence": self.evidence.as_dict(),
        }


@dataclass
class PolicyRecord:
    """Facts about one policy (the *subject*), collected from one document.

    For an interpretation the subject is the interpreted policy, not the
    interpretation page; ``page_published`` is kept apart from ``issued_on``.
    """

    document_id: str
    subject: str
    facts: dict[str, PolicyFact] = field(default_factory=dict)
    relations: list[PolicyRelation] = field(default_factory=list)
    # The text the record was read from (an ``ExtractionContext``), and what it says about
    # commencements (POL-2). That is read when a knowledge base first asks for it, so a
    # caller that only extracts facts is not affected; neither is part of ``as_dict``.
    context: Any = field(default=None, repr=False, compare=False)
    commencements: Any = field(default=None, repr=False, compare=False)

    def get(self, name: str) -> PolicyFact | None:
        return self.facts.get(name)

    def value(self, name: str) -> Any:
        fact = self.facts.get(name)
        return None if fact is None else fact.value

    def as_dict(self) -> dict[str, Any]:
        return {
            "document_id": self.document_id,
            "subject": self.subject,
            "facts": {name: fact.as_dict() for name, fact in sorted(self.facts.items())},
            "relations": [relation.as_dict() for relation in self.relations],
        }
