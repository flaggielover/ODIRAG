"""Temporal status, as-of filtering and comparison over extracted policy records.

The knowledge base never claims more than the corpus states:

* a policy is ``repealed_per_statement`` only when some document *states* the
  repeal ("《A》同时废止") and that repealing policy is in effect on the date;
* a newer version, a policy "based on" an older one, or a later date never
  implies repeal - they produce an uncertainty note instead;
* "in effect" is reported as ``effective_no_end_stated`` or
  ``within_stated_validity`` with the caveat that the corpus is not complete.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from typing import Any

from app.policy_intelligence.extraction import DOCUMENT_NUMBER, normalize_title
from app.policy_intelligence.models import (
    Evidence,
    FactStatus,
    PolicyFact,
    PolicyRecord,
    PolicyRelation,
    RelationKind,
)

CORPUS_CAVEAT = "本库未见废止或修改声明；语料并不完整，不能据此断定该文件现行有效"


class TemporalStatus(StrEnum):
    NOT_YET_EFFECTIVE = "not_yet_effective"
    WITHIN_STATED_VALIDITY = "within_stated_validity"
    EFFECTIVE_NO_END_STATED = "effective_no_end_stated"
    EXPIRED_PER_VALIDITY = "expired_per_validity"
    REPEALED_PER_STATEMENT = "repealed_per_statement"
    UNKNOWN = "unknown"


def _unique(evidence: tuple[Evidence, ...]) -> tuple[Evidence, ...]:
    return tuple(dict.fromkeys(evidence))


@dataclass(frozen=True, slots=True)
class StatusAssessment:
    subject: str
    as_of: date
    status: TemporalStatus
    basis: FactStatus  # stated / derived / unknown - the weakest premise used
    evidence: tuple[Evidence, ...]
    notes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "evidence", _unique(self.evidence))

    def as_dict(self) -> dict[str, Any]:
        return {
            "subject": self.subject,
            "as_of": self.as_of.isoformat(),
            "status": self.status.value,
            "basis": self.basis.value,
            "evidence": [item.as_dict() for item in self.evidence],
            "notes": list(self.notes),
        }


@dataclass(frozen=True, slots=True)
class ComparisonRow:
    subject: str
    field: str
    fact: PolicyFact | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "subject": self.subject,
            "field": self.field,
            "fact": None if self.fact is None else self.fact.as_dict(),
        }


@dataclass(frozen=True, slots=True)
class Comparison:
    field: str
    rows: tuple[ComparisonRow, ...]
    order: tuple[str, ...] | None  # subjects by ascending value, None if any value unknown
    notes: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "field": self.field,
            "rows": [row.as_dict() for row in self.rows],
            "order": None if self.order is None else list(self.order),
            "notes": list(self.notes),
        }


def _weakest(*statuses: FactStatus) -> FactStatus:
    if FactStatus.UNKNOWN in statuses:
        return FactStatus.UNKNOWN
    if FactStatus.DERIVED in statuses:
        return FactStatus.DERIVED
    return FactStatus.STATED


@dataclass
class PolicyKnowledgeBase:
    records: list[PolicyRecord] = field(default_factory=list)

    def add(self, record: PolicyRecord) -> None:
        self.records.append(record)

    # -------------------------------------------------------------- lookup
    def find(self, title: str) -> list[PolicyRecord]:
        """Records whose subject has this title or whose 文号 equals ``title``."""

        key = normalize_title(title)
        return [
            record
            for record in self.records
            if normalize_title(record.subject) == key or record.value("document_number") == key
        ]

    def link(self, question: str, *, top: int = 3) -> list[tuple[str, float]]:
        """Rank subjects for a free-text question.

        An exact 文号 or full 《title》 match wins; otherwise character-bigram
        overlap between the question and the subject (or its short names).
        A score is returned so callers can abstain on weak links.
        """

        def bigrams(text: str) -> set[str]:
            text = re.sub(r"[^0-9A-Za-z一-鿿]", "", text)
            return {text[i : i + 2] for i in range(len(text) - 1)}

        asked = bigrams(question)
        # subjects of the corpus and policies only mentioned in relations
        named: list[tuple[str, str | None]] = [
            (record.subject, record.value("document_number")) for record in self.records
        ]
        named.extend(
            (relation.target_title, relation.target_number)
            for record in self.records
            for relation in record.relations
        )
        scores: dict[str, float] = {}
        for subject_title, number in named:
            if (number and number in question) or f"《{subject_title}》" in question:
                score = 1.0
            else:
                subject = bigrams(subject_title)
                score = len(subject & asked) / len(subject) if subject else 0.0
            scores[subject_title] = max(score, scores.get(subject_title, 0.0))
        ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
        return ranked[:top]

    def merged(self, title: str) -> PolicyRecord | None:
        """One record per subject: the first stated value of each field wins.

        Conflicting values are not resolved here - see ``conflicts.detect_conflicts``.
        """

        found = self.find(title)
        if not found:
            return None
        merged = PolicyRecord(found[0].document_id, found[0].subject)
        for record in found:
            for name, fact in record.facts.items():
                current = merged.facts.get(name)
                if current is None or (
                    current.status is FactStatus.DERIVED and fact.status is FactStatus.STATED
                ):
                    merged.facts[name] = fact
            merged.relations.extend(record.relations)
        return merged

    def relations_to(self, record: PolicyRecord) -> list[tuple[PolicyRecord, PolicyRelation]]:
        """Relations in other records whose target is ``record``'s subject."""

        key = normalize_title(record.subject)
        number = record.value("document_number")
        found: list[tuple[PolicyRecord, PolicyRelation]] = []
        for other in self.records:
            for relation in other.relations:
                same_title = normalize_title(relation.target_title) == key
                same_number = number is not None and relation.target_number == number
                if same_title or same_number:
                    found.append((other, relation))
        return found

    # -------------------------------------------------------------- status
    def status_as_of(self, title: str, as_of: date) -> StatusAssessment:
        record = self.merged(title)
        stub = record is None
        if record is None:
            # not a document of the corpus, but another document may speak about it
            record = PolicyRecord("", title)
            if (number := DOCUMENT_NUMBER.fullmatch(title.strip())) is not None:
                record.facts["document_number"] = PolicyFact(
                    "document_number", number.group(0), FactStatus.STATED, (), "query"
                )
        notes: list[str] = []
        incoming = self.relations_to(record)
        if stub and not incoming:
            return StatusAssessment(
                title, as_of, TemporalStatus.UNKNOWN, FactStatus.UNKNOWN, (), ("语料中没有该文件",)
            )
        if stub:
            notes.append("该文件本身不在语料中，以下仅依据其他文件的表述")

        for source, relation in incoming:
            if relation.kind is not RelationKind.REPEALS:
                continue
            source_record = self.merged(source.subject) or source
            repeal_from = source_record.get("effective_on")
            if repeal_from is None:
                notes.append(
                    f"《{source.subject}》声明废止本文件，但未载明其施行日期，无法判断截至该日是否已废止"
                )
                continue
            if as_of >= repeal_from.value:
                return StatusAssessment(
                    record.subject,
                    as_of,
                    TemporalStatus.REPEALED_PER_STATEMENT,
                    _weakest(FactStatus.STATED, repeal_from.status),
                    (relation.evidence, *repeal_from.evidence),
                    (
                        f"《{source.subject}》自{repeal_from.value.isoformat()}起施行，同时声明废止本文件",
                    ),
                )
            notes.append(
                f"《{source.subject}》声明废止本文件，自{repeal_from.value.isoformat()}起生效，晚于查询日期"
            )

        for source, relation in incoming:
            if relation.kind in {RelationKind.BASED_ON, RelationKind.REVISES}:
                notes.append(
                    f"《{source.subject}》在本文件基础上制定或修订，但未见明示废止，不能推定本文件已失效"
                )

        effective = record.get("effective_on")
        expires = record.get("expires_on")
        if effective is None:
            evidence = () if expires is None else expires.evidence
            if expires is not None and as_of > expires.value:
                return StatusAssessment(
                    record.subject,
                    as_of,
                    TemporalStatus.EXPIRED_PER_VALIDITY,
                    expires.status,
                    evidence,
                    (*notes, "施行日期未载明"),
                )
            return StatusAssessment(
                record.subject,
                as_of,
                TemporalStatus.UNKNOWN,
                FactStatus.UNKNOWN,
                evidence,
                (*notes, "原文未载明施行日期"),
            )
        if as_of < effective.value:
            return StatusAssessment(
                record.subject,
                as_of,
                TemporalStatus.NOT_YET_EFFECTIVE,
                effective.status,
                effective.evidence,
                tuple(notes),
            )
        if expires is not None:
            if as_of > expires.value:
                return StatusAssessment(
                    record.subject,
                    as_of,
                    TemporalStatus.EXPIRED_PER_VALIDITY,
                    _weakest(effective.status, expires.status),
                    effective.evidence + expires.evidence,
                    tuple(notes),
                )
            return StatusAssessment(
                record.subject,
                as_of,
                TemporalStatus.WITHIN_STATED_VALIDITY,
                _weakest(effective.status, expires.status),
                effective.evidence + expires.evidence,
                (*notes, CORPUS_CAVEAT),
            )
        return StatusAssessment(
            record.subject,
            as_of,
            TemporalStatus.EFFECTIVE_NO_END_STATED,
            effective.status,
            effective.evidence,
            (*notes, "原文未载明有效期", CORPUS_CAVEAT),
        )

    def filter_as_of(self, as_of: date) -> dict[TemporalStatus, list[str]]:
        """Temporal retrieval support: partition subjects by their status on ``as_of``."""

        groups: dict[TemporalStatus, list[str]] = {status: [] for status in TemporalStatus}
        seen: set[str] = set()
        for record in self.records:
            key = normalize_title(record.subject)
            if key in seen:
                continue
            seen.add(key)
            groups[self.status_as_of(record.subject, as_of).status].append(record.subject)
        return groups

    # ---------------------------------------------------------- comparison
    def compare(self, titles: list[str], field_name: str) -> Comparison:
        rows: list[ComparisonRow] = []
        notes: list[str] = []
        for title in titles:
            record = self.merged(title)
            fact = None if record is None else record.get(field_name)
            subject = title if record is None else record.subject
            rows.append(ComparisonRow(subject, field_name, fact))
            if record is None:
                notes.append(f"语料中没有《{title}》")
            elif fact is None:
                notes.append(f"《{record.subject}》未载明 {field_name}")
            elif fact.status is FactStatus.DERIVED:
                notes.append(f"《{record.subject}》的 {field_name} 为推算值（{fact.rule}）")
        order: tuple[str, ...] | None = None
        if all(row.fact is not None for row in rows):
            try:
                ordered = sorted(rows, key=lambda row: row.fact.value)  # type: ignore[union-attr]
                order = tuple(row.subject for row in ordered)
            except TypeError:
                order = None
        return Comparison(field_name, tuple(rows), order, tuple(notes))
