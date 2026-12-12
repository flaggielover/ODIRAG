"""Conflict detection between documents that speak about the same policy.

A conflict is two different values for the same field of the same policy,
each with its own evidence. "The same policy" is an identity (``identity``):
same title *and* no disagreeing 文号 or jurisdiction - a 四川 and a 重庆 measure
with one name are two policies, not a conflict. Records that fit several
identities are reported by ``identity_groups`` and left out of comparisons.

The detector reports a conflict and does not pick a winner. Issuer rank,
publication date or "newer version" are deliberately not used. An explicit
precedence statement ("与…不一致的 ... 以X为准") governs conflicting *provisions*
in its own field; it says nothing about which document's metadata (dates,
文号, 有效期) is right, so for the compared metadata fields it is recorded as
considered and not applied, never as a resolution.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.policy_intelligence.extraction import normalize_title
from app.policy_intelligence.identity import cluster, normalize_document_number
from app.policy_intelligence.models import Evidence, FactStatus, PolicyFact, PolicyRecord

# document metadata; none of it is a provision a precedence clause could govern
COMPARED_FIELDS = (
    "document_number",
    "signed_on",
    "issued_on",
    "released_on",
    "promulgated_on",
    "effective_on",
    "validity_period",
    "expires_on",
    "interpreter",
)
PRECEDENCE_NOT_APPLICABLE = (
    "该优先适用条款针对与上位规定不一致的具体规定，不决定文件元数据（日期、文号、有效期）孰是"
)


@dataclass(frozen=True, slots=True)
class FactConflict:
    subject: str
    field: str
    facts: tuple[PolicyFact, ...]
    kind: str  # "stated_vs_stated" | "stated_vs_derived"
    resolution: str | None
    resolution_evidence: tuple[Evidence, ...] = ()
    identity: str | None = None  # region / 文号 of the policy when the title is shared
    precedence_considered: tuple[Mapping[str, Any], ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "subject": self.subject,
            "identity": self.identity,
            "field": self.field,
            "kind": self.kind,
            "facts": [fact.as_dict() for fact in self.facts],
            "resolution": self.resolution,
            "resolution_evidence": [item.as_dict() for item in self.resolution_evidence],
            "precedence_considered": [
                {**item, "evidence": [ev.as_dict() for ev in item["evidence"]]}
                for item in self.precedence_considered
            ],
        }


def _number_comparable(value: Any) -> Any:
    """文号 are one value when they normalise alike (round 6)."""

    return normalize_document_number(value) if isinstance(value, str) else _comparable(value)


def _comparable(value: Any) -> Any:
    if isinstance(value, str):
        return normalize_title(value)
    if isinstance(value, Mapping):
        return tuple(sorted((key, _comparable(item)) for key, item in value.items()))
    if isinstance(value, list):
        return tuple(_comparable(item) for item in value)
    return value


def _by_title(records: list[PolicyRecord]) -> dict[str, list[PolicyRecord]]:
    by_title: dict[str, list[PolicyRecord]] = {}
    for record in records:
        by_title.setdefault(normalize_title(record.subject), []).append(record)
    return by_title


def identity_groups(records: list[PolicyRecord]) -> list[dict[str, Any]]:
    """Titles shared by several policies, and the records that could not be placed."""

    report: list[dict[str, Any]] = []
    for group in _by_title(records).values():
        identities, ambiguous = cluster(group)
        if len(identities) > 1 or ambiguous:
            report.append(
                {
                    "subject": group[0].subject,
                    "identities": [
                        {
                            "label": identity.label(),
                            "documents": [record.document_id for record in identity.records],
                        }
                        for identity in identities
                    ],
                    "ambiguous_documents": [record.document_id for record in ambiguous],
                }
            )
    return report


def detect_conflicts(records: list[PolicyRecord]) -> list[FactConflict]:
    conflicts: list[FactConflict] = []
    for same_title in _by_title(records).values():
        identities, _ = cluster(same_title)
        shared = len(identities) > 1
        for identity in identities:
            group = identity.records
            precedence = [
                fact for record in group if (fact := record.get("precedence_rule")) is not None
            ]
            for field_name in COMPARED_FIELDS:
                facts = [fact for record in group if (fact := record.get(field_name)) is not None]
                comparable = _number_comparable if field_name == "document_number" else _comparable
                values = {comparable(fact.value) for fact in facts}
                if len(values) < 2:
                    continue
                stated = [fact for fact in facts if fact.status is FactStatus.STATED]
                kind = (
                    "stated_vs_stated"
                    if len({comparable(fact.value) for fact in stated}) > 1
                    else "stated_vs_derived"
                )
                considered = tuple(
                    {
                        "rule": dict(rule.value),
                        "applies": False,
                        "reason": PRECEDENCE_NOT_APPLICABLE,
                        "evidence": rule.evidence,
                    }
                    for rule in precedence
                )
                conflicts.append(
                    FactConflict(
                        group[0].subject,
                        field_name,
                        tuple(facts),
                        kind,
                        None,
                        (),
                        identity.label() if shared else None,
                        considered,
                    )
                )
    return conflicts
