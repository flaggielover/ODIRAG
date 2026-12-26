"""RP-6 baseline for a fixed panel of queries. No import of the batch oracle."""

from dataclasses import dataclass

from model import Event, Log, Proof, Query, Step


def _match(e: Event, q: Query) -> bool:
    return e.region == q.region and e.claim == q.claim and e.start <= q.valid < e.end


def _check(e: Event, q: Query) -> Step:
    known = dict(q.facts)
    gaps, rejected = [], []
    for key in (*e.requires, *e.unless):
        if key not in known:
            gaps.append(key)
        elif known[key] == (key in e.unless):
            rejected.append(key)
    state = "active"
    if gaps:
        state = "pending"
    if rejected:
        state = "blocked"
    if e.effect == "withdraw":
        state = "withdrawn"
    return Step(e, state, tuple(sorted(gaps)), tuple(sorted(rejected)))


def _resolve(q: Query, steps: tuple[Step, ...]) -> str:
    highest = {"support": -1, "oppose": -1}
    unresolved = highest.copy()
    for s in steps:
        if s.state in ("active", "pending"):
            table = highest if s.state == "active" else unresolved
            key = s.rule.effect
            table[key] = max(table[key], s.rule.priority)
    if not q.complete or max(highest.values()) < 0:
        return "unknown"
    if highest["support"] == highest["oppose"]:
        return "conflict"
    for sign, opposite in (("support", "oppose"), ("oppose", "support")):
        if highest[sign] > max(highest[opposite], unresolved[opposite]):
            return sign
    return "unknown"


@dataclass(frozen=True)
class Panel:
    log: Log
    proofs: tuple[Proof, ...]

    @classmethod
    def empty(cls, queries: tuple[Query, ...]):
        return cls(Log(), tuple(Proof(q, 0, "unknown", ()) for q in queries))

    def update(self, *changes: Event, rebuild: bool = False):
        updated = self.log.append(*changes)
        next_rows = []
        rescanned = 0
        for old in self.proofs:
            q = old.query
            if rebuild:
                # Chronological folding from scratch, including withdrawals.
                live = {}
                candidates = sorted(updated.events, key=lambda e: e.recorded)
            else:
                live = {s.rule.slot: s.rule for s in old.steps}
                candidates = changes
            dirty = False
            for e in candidates:
                if _match(e, q):
                    dirty = True
                    live[e.slot] = e
            if dirty or rebuild:
                steps = tuple(_check(live[key], q) for key in sorted(live))
                rescanned += len(live)
                status = _resolve(q, steps)
            else:
                steps, status = old.steps, old.status
            next_rows.append(Proof(q, changes[0].recorded, status, steps))
        return Panel(updated, tuple(next_rows)), rescanned
