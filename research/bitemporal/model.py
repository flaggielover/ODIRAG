"""Immutable research inputs. No persistence or runtime configuration."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from hashlib import sha256

from app.policy_intelligence.models import Evidence


def names(values: tuple[str, ...]) -> None:
    if type(values) is not tuple or any(
        type(x) is not str or not x.strip() or x != x.strip() for x in values
    ):
        raise ValueError("expected immutable nonblank identifiers")


@dataclass(frozen=True)
class Event:
    slot: tuple[str, str, str]
    region: str
    claim: str
    recorded: int
    start: date
    end: date
    effect: str
    priority: int
    version: str
    text: str
    evidence: Evidence
    requires: tuple[str, ...] = ()
    unless: tuple[str, ...] = ()

    def __post_init__(self):
        for seq in (self.slot, self.requires, self.unless):
            names(seq)
        names((self.region, self.claim, self.version, self.evidence.document_id))
        if len(self.slot) != 3 or self.effect not in ("support", "oppose", "withdraw"):
            raise ValueError("invalid slot or sign")
        if type(self.recorded) is not int or self.recorded < 1:
            raise ValueError("invalid batch")
        if type(self.priority) is not int or self.priority < 0:
            raise ValueError("invalid precedence")
        if (
            type(self.start) is not date
            or type(self.end) is not date
            or self.start >= self.end
        ):
            raise ValueError("invalid interval")
        conditions = self.requires + self.unless
        if len(set(conditions)) != len(conditions) or (
            self.effect == "withdraw" and conditions
        ):
            raise ValueError("ambiguous condition")
        e = self.evidence
        if (
            type(e) is not Evidence
            or type(self.text) is not str
            or type(e.start) is not int
            or type(e.end) is not int
            or not 0 <= e.start < e.end <= len(self.text)
            or self.text[e.start : e.end] != e.quote
            or not e.quote.strip()
        ):
            raise ValueError("source span mismatch")

    @property
    def digest(self):
        return sha256(self.text.encode()).hexdigest()


@dataclass(frozen=True)
class Query:
    region: str
    claim: str
    valid: date
    facts: tuple[tuple[str, bool], ...]
    scope: str
    complete: bool

    def __post_init__(self):
        names((self.region, self.claim, self.scope))
        if type(self.valid) is not date or type(self.complete) is not bool:
            raise ValueError("invalid query")
        if type(self.facts) is not tuple or any(
            type(pair) is not tuple for pair in self.facts
        ):
            raise ValueError("immutable facts required")
        names(tuple(key for key, _ in self.facts))
        if len(dict(self.facts)) != len(self.facts) or any(
            type(v) is not bool for _, v in self.facts
        ):
            raise ValueError("invalid or conflicting fact")


@dataclass(frozen=True)
class Step:
    rule: Event
    state: str
    missing: tuple[str, ...]
    failed: tuple[str, ...]


@dataclass(frozen=True)
class Proof:
    query: Query
    cutoff: int
    status: str
    steps: tuple[Step, ...]


@dataclass(frozen=True)
class Log:
    events: tuple[Event, ...] = ()

    def __post_init__(self):
        if type(self.events) is not tuple:
            raise ValueError("immutable history required")
        slots, versions, seen = {}, {}, set()
        for event in self.events:
            identity = (event.slot, event.recorded)
            if identity in seen:
                raise ValueError("duplicate revision")
            seen.add(identity)
            target = (event.region, event.claim)
            if slots.setdefault(event.slot, target) != target:
                raise ValueError("unstable rule identity")
            key = (event.evidence.document_id, event.version)
            if versions.setdefault(key, event.digest) != event.digest:
                raise ValueError("source version changed")

    @property
    def head(self):
        return max((e.recorded for e in self.events), default=0)

    def append(self, *events: Event) -> Log:
        if len({e.recorded for e in events}) != 1 or events[0].recorded <= self.head:
            raise ValueError("append exactly one new batch")
        return Log(self.events + events)
