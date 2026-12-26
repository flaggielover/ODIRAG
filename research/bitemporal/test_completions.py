"""Synthetic v0 audit. Enumerate complete facts without using the proof evaluator."""

from collections import Counter
from dataclasses import replace
from itertools import product

from model import Log
from reference import batch
from test_reference import Q, event

FACTS = ("permit", "transition")
SIGNS = ("support", "oppose")


def rules(name):
    for sign, level, a, b in product(SIGNS, range(2), range(3), range(3)):
        assignments = dict(zip(FACTS, (a, b), strict=True))
        yield replace(
            event(name, effect=sign),
            priority=level,
            requires=tuple(k for k, v in assignments.items() if v == 1),
            unless=tuple(k for k, v in assignments.items() if v == 2),
        )


def complete_world(pair, true):
    # Exactly two live, in-scope rules. No time or proof selection in this control.
    scores = {"support": -1, "oppose": -1}
    for r in pair:
        if true.issuperset(r.requires) and true.isdisjoint(r.unless):
            scores[r.effect] = max(scores[r.effect], r.priority)
    if scores["support"] == scores["oppose"]:
        return "unknown" if scores["support"] < 0 else "conflict"
    return max(scores, key=scores.get)


def test_definite_conclusions_survive_all_completions():
    counts = Counter()
    for pair in product(rules("a"), rules("b")):
        log = Log(pair)
        worlds = {
            bits: complete_world(
                pair, {k for k, v in zip(FACTS, bits, strict=True) if v}
            )
            for bits in product((False, True), repeat=2)
        }
        for values in product((None, False, True), repeat=2):
            known = tuple(
                (k, v) for k, v in zip(FACTS, values, strict=True) if v is not None
            )
            possible = {
                status
                for bits, status in worlds.items()
                if all(x is None or x == y for x, y in zip(values, bits, strict=True))
            }
            actual = batch(log, replace(Q, facts=known), 1).status
            if None not in values or actual in SIGNS:
                assert possible == {actual}, (pair, known, actual, possible)
            if actual == "unknown" and len(possible) == 1 and possible <= set(SIGNS):
                counts["conservative"] += 1
            counts[actual] += 1
    assert counts == Counter(
        support=2550, oppose=2550, conflict=324, unknown=6240, conservative=288
    )
    assert sum(counts[k] for k in (*SIGNS, "unknown", "conflict")) == 36**2 * 9


def test_complementary_rules_need_a_witness_in_v0():
    yes = event("a", requires=("permit",))
    no = event("b", unless=("permit",))
    log = Log((yes, no))
    proof = batch(log, Q, 1)
    assert proof.status == "unknown"
    assert [s.state for s in proof.steps] == ["pending", "pending"]
    assert (
        complete_world(log.events, set())
        == complete_world(log.events, {"permit"})
        == "support"
    )


def test_conflict_describes_active_rules_only():
    log = Log(
        (
            event("a"),
            event("b", effect="oppose"),
            replace(event("c", requires=("permit",)), priority=1),
        )
    )
    assert batch(log, Q, 1).status == "conflict"
    assert batch(log, replace(Q, facts=(("permit", True),)), 1).status == "support"
