"""What the rules propose. Nothing here decides which candidate becomes a fact."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app.policy_intelligence.models import Evidence, FactStatus, PolicyFact

FactView = Mapping[str, PolicyFact]
"""The facts written so far, as a rule sees them: read-only."""


@dataclass(frozen=True, slots=True)
class Candidate:
    """A proposed fact. ``rule`` names its source and decides its priority."""

    name: str
    value: Any
    evidence: tuple[Evidence, ...]
    rule: str
    note: str | None = None
    attributes: Mapping[str, Any] = field(default_factory=dict)
    status: FactStatus = FactStatus.STATED

    def as_fact(self) -> PolicyFact:
        return PolicyFact(
            self.name, self.value, self.status, self.evidence, self.rule, self.note, self.attributes
        )


@dataclass(frozen=True, slots=True)
class DatedStatement:
    """One clause of the document that gives a date; several may speak of one field."""

    value: date
    evidence: Evidence
    rule: str
    attributes: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class DerivedDate:
    """A date taken from an event of the subject (自印发之日起施行), with its premises."""

    value: date
    evidence: tuple[Evidence, ...]
    event: str
