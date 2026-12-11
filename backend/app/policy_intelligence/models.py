"""Evidence-bound policy facts.

Every fact carries its status:

* ``stated``  - the value is written in the cited text span;
* ``derived`` - computed from stated facts by a named rule (for example an
  expiry date from "自X起实施" plus "有效期N年"); the derivation is recorded;
* ``unknown`` - the corpus does not state it.

Nothing is ever upgraded from derived to stated, and legal effect, priority or
repeal are never inferred from dates, issuer rank or newer versions alone.
"""

from __future__ import annotations

from dataclasses import dataclass, field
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

    def as_dict(self) -> dict[str, Any]:
        value = self.value.isoformat() if isinstance(self.value, date) else self.value
        return {
            "field": self.field,
            "value": value,
            "status": self.status.value,
            "rule": self.rule,
            "note": self.note,
            "evidence": [item.as_dict() for item in self.evidence],
        }


class RelationKind(StrEnum):
    REPEALS = "repeals"  # 《A》同时废止 - stated repeal
    BASED_ON = "based_on"  # 在《A》基础上制定 - NOT a repeal
    REVISES = "revises"  # 修订了《A》/ 新修订的《A》 - a new version, repeal not stated
    LEGAL_BASIS = "legal_basis"  # 根据/依据《A》


@dataclass(frozen=True, slots=True)
class PolicyRelation:
    kind: RelationKind
    source_title: str  # the policy making the statement
    target_title: str
    target_number: str | None
    evidence: Evidence

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind.value,
            "source_title": self.source_title,
            "target_title": self.target_title,
            "target_number": self.target_number,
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
