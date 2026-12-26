"""RP-6 counting maintenance for a fixed, finite, nonrecursive v0 projection.

Input facts are fixed. This materializes current versions and verdicts only.
No proof construction, provenance traversal, or import of the other evaluators.
"""

from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import date

from model import Event, Log, Query

# Priority, polarity, pending. Multiple distinct slots can derive the same atom.
Atom = tuple[int, str, bool]
Slot = tuple[str, str, str]


def _derive(e: Event, facts: frozenset[tuple[str, bool]]) -> Atom | None:
    if e.effect == "withdraw":
        return None
    pending = False
    for names, expected in ((e.requires, True), (e.unless, False)):
        for name in names:
            if (name, not expected) in facts:
                return None
            if (name, expected) not in facts:
                pending = True
    return e.priority, e.effect, pending


def _verdict(atoms: Counter[Atom], complete: bool) -> str:
    if not complete:
        return "unknown"
    level = max((p for p, _, pending in atoms if not pending), default=-1)
    if level == -1:
        return "unknown"
    yes = (level, "support", False) in atoms
    no = (level, "oppose", False) in atoms
    if yes and no:
        return "conflict"
    winner = "support" if yes else "oppose"
    if any(p >= level and s != winner and pending for p, s, pending in atoms):
        return "unknown"
    return winner


class Counting:
    """Forward-only, in-place maintenance. Instantiate a fresh view per trial."""

    def __init__(self, queries: tuple[Query, ...]):
        self.log = Log()
        self._queries = tuple(queries)
        self._facts = tuple(frozenset(q.facts) for q in self._queries)
        self._dates: dict[tuple[str, str], list[tuple[date, int]]] = defaultdict(list)
        for i, q in enumerate(self._queries):
            self._dates[q.region, q.claim].append((q.valid, i))
        for rows in self._dates.values():
            rows.sort()
        self._live: list[dict[Slot, tuple[Event, Atom | None]]] = [
            {} for _ in self._queries
        ]
        self._counts: list[Counter[Atom]] = [Counter() for _ in self._queries]
        self._statuses = ["unknown"] * len(self._queries)

    def update(self, *events: Event) -> int:
        """Append a validated batch. Return the number of new event/query joins."""
        history = self.log.append(*events)
        dirty = set()
        joins = 0
        for e in events:
            rows = self._dates.get((e.region, e.claim), ())
            lo = bisect_left(rows, (e.start, 0))
            hi = bisect_left(rows, (e.end, 0))
            joins += hi - lo
            for j in range(lo, hi):
                _, i = rows[j]
                live, counts = self._live[i], self._counts[i]
                old = live[e.slot][1] if e.slot in live else None
                new = _derive(e, self._facts[i])
                # Even a no-op at the atom level replaces the visible version.
                live[e.slot] = e, new
                if old == new:
                    continue
                if old is not None:
                    counts[old] -= 1
                    if counts[old] == 0:
                        del counts[old]
                        dirty.add(i)
                if new is not None:
                    counts[new] += 1
                    if counts[new] == 1:
                        dirty.add(i)
        for i in dirty:
            self._statuses[i] = _verdict(self._counts[i], self._queries[i].complete)
        self.log = history
        return joins

    def statuses(self) -> tuple[str, ...]:
        return tuple(self._statuses)

    def visible(self, query_index: int) -> tuple[Event, ...]:
        live = self._live[query_index]
        return tuple(live[key][0] for key in sorted(live))
