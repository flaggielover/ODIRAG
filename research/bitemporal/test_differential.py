"""All data here are synthetic developer fixtures or the two public text probes."""

import random
from dataclasses import replace
from datetime import timedelta
from itertools import product

from naive import Panel
from reference import batch
from replay import DATES, pilot, question
from test_reference import DAY, Q, event

SIGNS = ("support", "oppose", "withdraw")
QUERIES = tuple(
    replace(Q, valid=DAY + timedelta(days=offset), facts=bindings)
    for offset, bindings in product(
        (-1, 0, 1), ((), (("permit", True),), (("permit", False),))
    )
)


def advance(panel, changes):
    current, count = panel.update(*changes)
    replay, _ = panel.update(*changes, rebuild=True)
    assert current.proofs == replay.proofs
    for old, new in zip(panel.proofs, current.proofs, strict=True):
        assert new == batch(current.log, new.query, new.cutoff)
        assert old == batch(current.log, old.query, old.cutoff)
    return current, count


def test_exhaustive_two_slots_two_batches():
    # 3^3 signs x 2 changed slots x 2^3 priorities x 2 interval shapes.
    worlds = 0
    for a, b, edit, slot, rank_a, rank_b, rank_edit, shape in product(
        SIGNS, SIGNS, SIGNS, ("a", "b"), range(2), range(2), range(2), range(2)
    ):
        first = (
            replace(event("a", 1, a), priority=rank_a),
            replace(event("b", 1, b), priority=rank_b),
        )
        before, _ = advance(Panel.empty(QUERIES), first)
        patch = replace(
            event(slot, 2, edit),
            priority=rank_edit,
            start=DAY,
            end=DAY + timedelta(days=shape + 1),
            unless=() if edit == "withdraw" else ("permit",),
        )
        _, count = advance(before, (patch,))
        assert count == 6 * (shape + 1)
        worlds += 1
    assert worlds == 864


def test_seeded_history_replay():
    rng = random.Random(20261226)
    panel = Panel.empty((*QUERIES, replace(Q, complete=False)))
    history = []
    for tick in range(1, 101):
        sign = rng.choice(SIGNS)
        name = rng.choice(["a", "b", "c", "other"])
        patch = replace(
            event(name, tick, sign),
            region="remote" if name == "other" else Q.region,
            priority=rng.randrange(4),
            requires=("permit",) if sign != "withdraw" and rng.randrange(2) else (),
            start=DAY + timedelta(days=rng.randrange(-2, 2)),
            end=DAY + timedelta(days=rng.randrange(2, 5)),
        )
        panel, count = advance(panel, (patch,))
        if name == "other":
            assert count == 0
        history.extend(panel.proofs)
    assert all(p == batch(panel.log, p.query, p.cutoff) for p in history)


def test_official_text_probes():
    panel = Panel.empty(tuple(map(question, DATES)))
    for change in pilot().events:
        panel, count = advance(panel, (change,))
        assert count == 1
    assert [p.status for p in panel.proofs] == ["oppose", "support"]
