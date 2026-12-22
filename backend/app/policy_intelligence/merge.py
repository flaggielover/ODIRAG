"""One record from the records of one policy, whatever order they are given in.

PI-2 (S2): documents that disagree about a compared field give ``{field}_conflict``
and no value, exactly as disagreeing statements inside one document do; nothing is
picked by order, by majority or because a value is stated rather than derived. What
is derived from other facts (the nominal window, the check of the period against a
stated expiry) is never copied: it is derived again from the merged facts.

Dates the strict rules do not read (``{field}_written``) are weighed last: one that names
a day counts as that day, one that names a month or a year must contain the agreed day,
and one that cannot be read agrees with nothing. Without an agreed day they give
``{field}_imprecise``.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator, Sequence, Set
from dataclasses import dataclass
from datetime import date
from typing import Any

from app.policy_intelligence.conflicts import COMPARED_FIELDS, _comparable
from app.policy_intelligence.fact_extraction.patterns import _EVENT_FIELD
from app.policy_intelligence.fact_extraction.rules.validity import derived_validity
from app.policy_intelligence.models import Evidence, FactStatus, PolicyFact, PolicyRecord

# the identity of a group already guarantees that its 文号 agree
CONFLICT_FIELDS = tuple(name for name in COMPARED_FIELDS if name != "document_number")
_DERIVED_AGAIN = ("validity_window", "validity_inconsistent")


def canonical_order(records: Iterable[PolicyRecord]) -> list[PolicyRecord]:
    """The records in an order that does not depend on how they were supplied."""

    items = list(records)
    if len({record.document_id for record in items}) == len(items):
        return sorted(items, key=lambda record: record.document_id)
    return sorted(
        items,
        key=lambda record: (
            record.document_id,
            json.dumps(record.as_dict(), ensure_ascii=False, sort_keys=True),
        ),
    )


def merge_records(records: Sequence[PolicyRecord]) -> PolicyRecord:
    ordered = canonical_order(records)
    merged = PolicyRecord(ordered[0].document_id, ordered[0].subject)
    for name in _field_names(ordered):
        fact = _first(ordered, name)
        if name.removesuffix("_conflict") in CONFLICT_FIELDS:
            fact = _settled(ordered, name.removesuffix("_conflict"))
        if fact is not None:
            merged.facts[fact.field] = fact
    if (disputed := _disputed_commencement(ordered, merged)) is not None:
        merged.facts.pop("effective_on", None)
        merged.facts[disputed.field] = disputed
    for name in ("effective_on", "expires_on"):
        if (weighed := _weighed(ordered, merged, name)) is not None:
            merged.facts.pop(name, None)
            merged.facts[weighed.field] = weighed
    if "validity_period_conflict" in merged.facts:
        merged.facts.pop("validity_years", None)
    if "expires_on_conflict" not in merged.facts and (derived := derived_validity(merged.facts)):
        merged.facts[derived.name] = derived.as_fact()
    for record in ordered:
        merged.relations.extend(record.relations)
    return merged


def _field_names(records: Sequence[PolicyRecord]) -> list[str]:
    names = dict.fromkeys(name for record in records for name in record.facts)
    return [name for name in names if name not in _DERIVED_AGAIN and not name.endswith("_written")]


def _first(records: Sequence[PolicyRecord], name: str) -> PolicyFact | None:
    """The first stated value, else the first one."""

    facts = [fact for record in records if (fact := record.get(name)) is not None]
    return next(
        (fact for fact in facts if fact.status is FactStatus.STATED), next(iter(facts), None)
    )


def _settled(records: Sequence[PolicyRecord], name: str) -> PolicyFact | None:
    """The value every record agrees on, or the conflict between them."""

    statements = list(_statements(records, name))
    if len({_comparable(value) for value, _ in statements}) == 1:
        return _first(records, name)
    return _conflict(name, statements, "the documents of this policy disagree; none is chosen")


def _statements(
    records: Sequence[PolicyRecord], name: str
) -> Iterator[tuple[Any, tuple[Evidence, ...]]]:
    for record in records:
        if (fact := record.get(name)) is not None:
            yield _display(fact.value), fact.evidence
        if (conflict := record.get(f"{name}_conflict")) is not None:
            for value in conflict.value:
                yield value, conflict.evidence


def _disputed_commencement(
    records: Sequence[PolicyRecord], merged: PolicyRecord
) -> PolicyFact | None:
    """A date derived from an event (自印发之日起施行) whose own date is disputed."""

    statements = list(_statements(records, "effective_on"))
    disputed = False
    for record in records:
        fact = record.get("effective_on")
        event = None if fact is None else _EVENT_FIELD.get(str(fact.attributes.get("event")))
        if event is None or (conflict := merged.get(f"{event}_conflict")) is None:
            continue
        disputed = True
        statements.extend((value, conflict.evidence) for value in conflict.value)
    if not disputed:
        return None
    return _conflict(
        "effective_on",
        statements,
        "the event this policy takes effect on is dated differently; none is chosen",
    )


@dataclass(frozen=True, slots=True)
class _Written:
    """One date in another notation and the days it may mean (none: unreadable)."""

    text: str
    earliest: date | None
    latest: date | None
    evidence: Evidence

    @property
    def day(self) -> date | None:
        return self.earliest if self.earliest == self.latest else None

    @property
    def shown(self) -> str:
        return self.text if self.day is None else self.day.isoformat()

    def may_be(self, day: date) -> bool:
        return self.earliest is not None and self.earliest <= day <= (self.latest or day)


def _weighed(records: Sequence[PolicyRecord], merged: PolicyRecord, name: str) -> PolicyFact | None:
    """``name`` with the dates in other notations taken into account; None without any."""

    written = _written(records, name)
    if not written:
        return None
    agreed, conflict = merged.get(name), merged.get(f"{name}_conflict")
    days = {item.day for item in written if item.day is not None}
    if agreed is not None:
        days.add(agreed.value)
    bounds = _common_days(written)
    if conflict is not None or bounds is None or not _agree(days, written):
        statements = [*_statements([merged], name)]
        statements.extend((item.shown, (item.evidence,)) for item in written)
        return _conflict(name, statements, "the statements of this policy disagree; none is chosen")
    if agreed is not None:
        return agreed
    evidence = tuple(item.evidence for item in written)
    if days:
        return PolicyFact(name, days.pop(), FactStatus.STATED, evidence, "written_date")
    texts = sorted({item.text for item in written})
    return PolicyFact(
        f"{name}_imprecise",
        {"texts": texts, "earliest": bounds[0], "latest": bounds[1]},
        FactStatus.STATED,
        evidence,
        "written_date",
        "stated without an exact day; only days outside its range can be decided",
    )


def _written(records: Sequence[PolicyRecord], name: str) -> list[_Written]:
    facts = [fact for record in records if (fact := record.get(f"{name}_written")) is not None]
    return [
        _Written(evidence=evidence, **value)
        for fact in facts
        for value, evidence in zip(fact.value, fact.evidence, strict=True)
    ]


def _agree(days: Set[date], written: Sequence[_Written]) -> bool:
    """Every statement may mean every day that is named, so there is at most one."""

    return all(item.may_be(day) for day in days for item in written)


def _common_days(written: Sequence[_Written]) -> tuple[date | None, date | None] | None:
    """The days all the dates may mean, no days when one is unreadable, None when none fit."""

    earliest = [item.earliest for item in written if item.earliest is not None]
    latest = [item.latest for item in written if item.latest is not None]
    if earliest and max(earliest) > min(latest):
        return None
    if len(earliest) < len(written):
        return None, None
    return max(earliest), min(latest)


def _conflict(
    name: str, statements: Sequence[tuple[Any, tuple[Evidence, ...]]], note: str
) -> PolicyFact:
    values = {_comparable(value): value for value, _ in reversed(statements)}
    return PolicyFact(
        f"{name}_conflict",
        sorted(values.values(), key=_sort_key),
        FactStatus.UNKNOWN,
        tuple(dict.fromkeys(item for _, evidence in statements for item in evidence)),
        "statements_disagree",
        note,
    )


def _display(value: Any) -> Any:
    return value.isoformat() if isinstance(value, date) else value


def _sort_key(value: Any) -> Any:
    return (value["years"], value["months"]) if isinstance(value, dict) else value
