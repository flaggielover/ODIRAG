"""RP-4. Single-writer maintenance of v0 proofs for a fixed query panel."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from itertools import groupby
from operator import attrgetter

from model import Event, Log, Proof, Query, Step

Slot = tuple[str, str, str]


@dataclass(frozen=True)
class Update:
    cutoff: int
    affected: tuple[int, ...]  # proof body changed, including evidence-only edits
    decisions: tuple[int, ...]  # a subset, ignoring changes to justification
    evaluated: int  # calls to compute a step, including withdrawals
    overwritten: int  # old slot versions superseded at these query points
    rebuilt: bool


def _evaluate(rule: Event, facts: dict[str, bool]) -> Step:
    missing, failed = [], []
    for keys, required in ((rule.requires, True), (rule.unless, False)):
        for key in keys:
            value = facts.get(key)
            if value is None:
                missing.append(key)
            elif value is not required:
                failed.append(key)
    if rule.effect == "withdraw":
        return Step(rule, "withdrawn", (), ())
    state = "blocked" if failed else "pending" if missing else "active"
    return Step(rule, state, tuple(sorted(missing)), tuple(sorted(failed)))


class _Row:
    """Current dependency edges. History stores only immutable outputs."""

    def __init__(self, query: Query):
        self.facts = dict(query.facts)
        self.slots: dict[Slot, Step] = {}
        self.conditions: dict[tuple[str, str], set[Slot]] = {}
        self.ranks: dict[tuple[str, str], dict[int, set[Slot]]] = {
            (state, sign): {}
            for state in ("active", "pending")
            for sign in ("support", "oppose")
        }

    def _link(self, step: Step, insert: bool):
        rule = step.rule
        for kind, keys in (("requires", rule.requires), ("unless", rule.unless)):
            for key in keys:
                _edge(self.conditions, (kind, key), rule.slot, insert)
        if step.state in ("pending", "active"):
            group = self.ranks[step.state, rule.effect]
            _edge(group, rule.priority, rule.slot, insert)

    def put(self, event: Event):
        if old := self.slots.get(event.slot):
            self._link(old, False)
        step = _evaluate(event, self.facts)
        self.slots[event.slot] = step
        self._link(step, True)

    def _decide(self, complete: bool) -> str:
        yes = self.ranks["active", "support"]
        no = self.ranks["active", "oppose"]
        if not complete or not (yes or no):
            return "unknown"
        level = max(max(yes, default=-1), max(no, default=-1))
        if level in yes and level in no:
            return "conflict"
        winner, loser = ("support", "oppose") if level in yes else ("oppose", "support")
        if any(p >= level for p in self.ranks["pending", loser]):
            return "unknown"
        return winner

    def freeze(self, q: Query, cutoff: int) -> Proof:
        steps = tuple(self.slots[key] for key in sorted(self.slots))
        return Proof(q, cutoff, self._decide(q.complete), steps)


def _edge(index, key, slot, insert):
    if insert:
        index.setdefault(key, set()).add(slot)
    else:
        index[key].remove(slot)
        if not index[key]:
            del index[key]


class Indexed:
    """Append one whole batch at a time. Query positions, not values, identify rows."""

    _row_type = _Row

    def __init__(self, queries: tuple[Query, ...], *, fanout_limit: int = 4096):
        if type(fanout_limit) is not int or fanout_limit < 0:
            raise ValueError("invalid pair budget")
        self._limit = fanout_limit
        self._queries = tuple(queries)
        self._rows = [self._row_type(q) for q in self._queries]
        self._history = [[Proof(q, 0, "unknown", ())] for q in self._queries]
        self._log = Log()
        self._head = 0
        # Include even empty proofs, failed conditions and unknown queries.
        self._points = defaultdict(list)
        for i, q in enumerate(self._queries):
            self._points[q.region, q.claim].append((q.valid, i))
        for points in self._points.values():
            points.sort()

    @property
    def log(self) -> Log:
        return self._log

    @classmethod
    def replay(cls, queries: tuple[Query, ...], log: Log, **options):
        panel = cls(queries, **options)
        tick = attrgetter("recorded")
        for _, batch in groupby(sorted(log.events, key=tick), key=tick):
            panel.update(*batch)
        return panel

    def proof(self, i: int, cutoff: int | None = None) -> Proof:
        if type(i) is not int or not 0 <= i < len(self._queries):
            raise IndexError("unknown query")
        k = self._head if cutoff is None else cutoff
        if type(k) is not int or not 0 <= k <= self._head:
            raise ValueError("unpublished knowledge snapshot")
        history = self._history[i]
        pos = bisect_right(history, k, key=attrgetter("cutoff"))
        prior = history[pos - 1]
        # Reuse the immutable body, never an earlier certificate's cutoff.
        return (
            prior
            if k == prior.cutoff
            else Proof(prior.query, k, prior.status, prior.steps)
        )

    @property
    def proofs(self) -> tuple[Proof, ...]:
        return tuple(self.proof(i) for i in range(len(self._queries)))

    def dependents(
        self, i: int, fact: str, *, exception: bool = False
    ) -> frozenset[Slot]:
        """Current rules reading a condition, including pending and blocked ones."""
        self.proof(i)
        kind = "unless" if exception else "requires"
        return frozenset(self._rows[i].conditions.get((kind, fact), ()))

    def _route(self, changes):
        routes, pairs = [], 0
        for event in changes:
            points = self._points.get((event.region, event.claim), ())
            start = bisect_left(points, (event.start,))
            stop = bisect_left(points, (event.end,))
            pairs += stop - start
            if pairs > self._limit:
                return None
            routes.append((event, points, start, stop))
        pending = defaultdict(list)
        for event, points, start, stop in routes:
            for p in range(start, stop):
                pending[points[p][1]].append(event)
        return pending

    def _rebuild(self, log: Log):
        # Ignore all old edges and date indexes. Log was built by strict append.
        for i, q in enumerate(self._queries):
            row = self._row_type(q)
            for e in reversed(log.events):
                if (
                    e.slot not in row.slots
                    and e.claim == q.claim
                    and e.region == q.region
                    and e.start <= q.valid < e.end
                ):
                    row.put(e)
            yield i, row

    def update(self, *changes: Event, rebuild: bool = False) -> Update:
        # Validate identity, immutable source and atomic batch before touching state.
        log = self._log.append(*changes)
        k = changes[0].recorded
        pending = None if rebuild else self._route(changes)
        affected, decisions = [], []
        evaluated = overwritten = 0
        if pending is None:
            rows = self._rebuild(log)
        else:
            rows = ((i, self._rows[i]) for i in sorted(pending))
        for i, row in rows:
            previous = self._history[i][-1]
            if pending is None:
                evaluated += len(row.slots)
                self._rows[i] = row
                writes = sum(s.rule.recorded == k for s in row.slots.values())
                if not writes:
                    continue
            else:
                writes = len(pending[i])
                for event in pending[i]:
                    row.put(event)
                evaluated += writes
            # Withdrawals remain visible. The only size increase is a first write.
            overwritten += writes - (len(row.slots) - len(previous.steps))
            proof = row.freeze(self._queries[i], k)
            affected.append(i)
            if previous.status != proof.status:
                decisions.append(i)
            self._history[i].append(proof)
        self._log, self._head = log, k
        return Update(
            k,
            tuple(affected),
            tuple(decisions),
            evaluated,
            overwritten,
            pending is None,
        )
