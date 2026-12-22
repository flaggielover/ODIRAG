"""Document-local propagation of vetoes. No date or answer is produced here."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum


class EventOwner(StrEnum):
    """One-way veto only. This type never supplies a fact, date or citation."""

    TARGET = "target"
    OTHER = "other"
    UNCERTAIN = "uncertain"

    @property
    def blocks_old_date(self) -> bool:
        return self is not EventOwner.OTHER


class EventKind(StrEnum):
    CHANGE = "change"
    CONDITION = "condition"
    LINK = "link"
    EXCLUDED = "excluded"
    REAFFIRMED = "reaffirmed"
    OTHER_FIELD = "other_field"
    BASIS = "basis"
    BACK_REFERENCE = "back_reference"
    REFERENCE = "reference"
    MENTION = "mention"


@dataclass(frozen=True)
class Relation:
    """An event affecting the anchor can affect the dependent."""

    anchor: str
    dependent: str
    symmetric: bool = False


@dataclass(frozen=True)
class Event:
    chunk_id: str
    clause: str
    kind: EventKind
    owner: EventOwner | None
    subjects: tuple[str, ...]
    relations: tuple[Relation, ...] = ()
    commencement: bool = False
    implicit: bool = False


def _reachable(edges: dict[str, set[str]], seeds: set[str], target: str) -> bool:
    pending = list(seeds)
    seen = set(seeds)
    while pending:
        key = pending.pop()
        if key == target:
            return True
        for dependent in edges.get(key, ()):
            if dependent not in seen:
                pending.append(dependent)
                seen.add(dependent)
    return False


def _affected(events: Sequence[Event], unordered_target: bool) -> set[str] | None:
    """None denotes an unresolved or direct veto. No exemption cancels a seed."""
    seeds: set[str] = set()
    references: set[str] = set()
    for event in events:
        if event.kind in (EventKind.CHANGE, EventKind.CONDITION):
            if unordered_target and event.implicit:
                return None
            if event.owner is not None and event.owner.blocks_old_date:
                return None
            if event.commencement and event.owner is not None:
                seeds.update(event.subjects)
        elif event.kind is EventKind.REFERENCE or (
            event.kind is EventKind.BACK_REFERENCE and seeds
        ):
            references.update(event.subjects)
    return seeds | references if seeds else set()


def conflict(events: Sequence[Event], target: str, *, unordered_target: bool = False) -> bool:
    """Evaluate links in both textual orders. Only an explicit back-reference
    requires a prior event. Unclassified relationships default to a veto.
    """
    seeds = _affected(events, unordered_target)
    if seeds is None:
        return True
    edges: dict[str, set[str]] = {}
    for event in events:
        for edge in event.relations:
            edges.setdefault(edge.anchor, set()).add(edge.dependent)
            if edge.symmetric:
                edges.setdefault(edge.dependent, set()).add(edge.anchor)
    return _reachable(edges, seeds, target)
