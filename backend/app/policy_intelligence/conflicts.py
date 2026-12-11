"""Conflict detection between documents that speak about the same policy.

A conflict is two different values for the same field of the same subject,
each with its own evidence. The detector reports it and does not pick a
winner: a resolution is attached only when a document carries an explicit
precedence statement ("与…不一致的 ... 以X为准"). Issuer rank, publication date
or "newer version" are deliberately not used to resolve anything.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.policy_intelligence.extraction import normalize_title
from app.policy_intelligence.models import Evidence, FactStatus, PolicyFact, PolicyRecord

COMPARED_FIELDS = (
    "document_number",
    "issued_on",
    "effective_on",
    "validity_years",
    "expires_on",
    "interpreter",
)


@dataclass(frozen=True, slots=True)
class FactConflict:
    subject: str
    field: str
    facts: tuple[PolicyFact, ...]
    kind: str  # "stated_vs_stated" | "stated_vs_derived"
    resolution: str | None
    resolution_evidence: tuple[Evidence, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "subject": self.subject,
            "field": self.field,
            "kind": self.kind,
            "facts": [fact.as_dict() for fact in self.facts],
            "resolution": self.resolution,
            "resolution_evidence": [item.as_dict() for item in self.resolution_evidence],
        }


def _comparable(value: Any) -> Any:
    return normalize_title(value) if isinstance(value, str) else value


def detect_conflicts(records: list[PolicyRecord]) -> list[FactConflict]:
    by_subject: dict[str, list[PolicyRecord]] = {}
    for record in records:
        by_subject.setdefault(normalize_title(record.subject), []).append(record)

    conflicts: list[FactConflict] = []
    for group in by_subject.values():
        precedence = [
            fact for record in group if (fact := record.get("precedence_rule")) is not None
        ]
        for field_name in COMPARED_FIELDS:
            facts = [fact for record in group if (fact := record.get(field_name)) is not None]
            values = {_comparable(fact.value) for fact in facts}
            if len(values) < 2:
                continue
            stated = [fact for fact in facts if fact.status is FactStatus.STATED]
            kind = (
                "stated_vs_stated"
                if len({_comparable(fact.value) for fact in stated}) > 1
                else "stated_vs_derived"
            )
            resolution = None
            evidence: tuple[Evidence, ...] = ()
            if precedence:
                rule = precedence[0]
                resolution = f"以{rule.value['prevails']}为准（文件明示）"
                evidence = rule.evidence
            conflicts.append(
                FactConflict(group[0].subject, field_name, tuple(facts), kind, resolution, evidence)
            )
    return conflicts
