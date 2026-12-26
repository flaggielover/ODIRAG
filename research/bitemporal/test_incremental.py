"""Full proof differentials; only this test harness sees the oracle and verifier."""

import ast
import random
from dataclasses import replace
from datetime import timedelta
from itertools import product
from pathlib import Path

import pytest
from certificate import verify
from incremental import Indexed
from model import Log
from ordered import Ordered
from reference import batch
from replay import DATES, export, pilot, question
from test_differential import QUERIES, SIGNS
from test_reference import DAY, Q, event


def check(panel, queries, cutoff):
    for i, q in enumerate(queries):
        actual = panel.proof(i, cutoff)
        expected = batch(panel.log, q, cutoff)
        assert actual == expected
        wire = export(actual)
        assert wire == export(expected)
        assert verify(wire, panel.log, q, cutoff)


def test_two_batches_exhaustive():
    # Same 864 worlds as the naive baseline, sparse knowledge and old-cut replay.
    worlds = 0
    for a, b, edit, slot, x, y, z, length in product(
        SIGNS, SIGNS, SIGNS, ("a", "b"), range(2), range(2), range(2), (1, 2)
    ):
        panel = Indexed(QUERIES)
        panel.update(
            replace(event("a", 1, a), priority=x), replace(event("b", 1, b), priority=y)
        )
        before = panel.proofs
        info = panel.update(
            replace(
                event(slot, 4, edit),
                priority=z,
                start=DAY,
                end=DAY + timedelta(days=length),
                unless=() if edit == "withdraw" else ("permit",),
            )
        )
        assert info.evaluated == info.overwritten == 3 * length
        assert info.affected == tuple(range(3, 3 + 3 * length))
        assert tuple(panel.proof(i, 1) for i in range(9)) == before
        for cutoff in (1, 4):
            check(panel, QUERIES, cutoff)
        worlds += 1
    assert worlds == 864


def test_maintain_edges_when_answer_does_not_change():
    q = replace(Q, facts=(("permit", True),))
    panel = Indexed((q,))
    panel.update(event("a", requires=("permit",)), event("b"))
    old = panel.proof(0)
    assert panel.dependents(0, "permit") == {old.steps[0].rule.slot}
    info = panel.update(event("a", 2, unless=("permit",)))
    new = panel.proof(0)
    assert info.affected == (0,) and not info.decisions
    assert old.status == new.status == "support"
    assert new.steps[1] is old.steps[1]  # surviving alternative
    assert not panel.dependents(0, "permit")
    assert panel.dependents(0, "permit", exception=True) == {old.steps[0].rule.slot}
    assert new.steps[0].failed == ("permit",)
    assert not verify(export(replace(old, cutoff=2)), panel.log, q, 2)
    panel.update(event("a", 3, "withdraw"))
    assert not panel.dependents(0, "permit", exception=True)
    assert panel.proof(0).status == "support"
    panel.update(event("b", 4, "withdraw"))
    assert panel.proof(0).status == "unknown"
    assert all(s.state == "withdrawn" for s in panel.proof(0).steps)
    assert panel.proof(0, 1) == old


def test_new_negative_unknown_exception_and_irrelevant_change():
    queries = (Q, replace(Q, facts=(("waiver", True),)), replace(Q, complete=False))
    panel = Indexed(queries)
    panel.update(event())
    info = panel.update(event("denial", 2, "oppose", unless=("waiver",)))
    assert info.decisions == (0,)
    assert [p.status for p in panel.proofs] == ["unknown", "support", "unknown"]
    panel.update(event("denial", 3, "oppose"))
    assert [p.status for p in panel.proofs] == ["conflict", "conflict", "unknown"]
    panel.update(replace(event("appeal", 4, "oppose"), priority=2))
    old = panel.proof(0)
    assert old.status == "oppose"
    info = panel.update(replace(event("foreign", 10), region="other"))
    assert not info.affected and not info.evaluated
    assert panel.proof(0).steps is old.steps
    assert not verify(export(old), panel.log, Q, 10)
    for k in range(11):
        check(panel, queries, k)


def test_retroactive_shrink_requires_explicit_withdrawal():
    queries = QUERIES[::3]  # yesterday, today, tomorrow
    panel = Indexed(queries)
    panel.update(event())
    panel.update(replace(event(tick=2, effect="oppose"), start=DAY))
    end = DAY + timedelta(days=1)
    # A later, shorter write does not implicitly delete the old tail.
    panel.update(replace(event(tick=3), start=DAY, end=end))
    assert [p.status for p in panel.proofs] == ["support", "support", "oppose"]
    panel.update(replace(event(tick=4, effect="withdraw"), start=end))
    assert [p.status for p in panel.proofs] == ["support", "support", "unknown"]
    assert panel.proof(2, 2).status == "oppose"
    for k in range(5):
        check(panel, queries, k)


@pytest.mark.parametrize("seed", [7, 20261226, 9803])
@pytest.mark.parametrize("engine", [Indexed, Ordered])
def test_permutations_multiple_writes_rebuild_and_historical_prefixes(seed, engine):
    rng = random.Random(seed)
    queries = (*QUERIES, Q, replace(Q, complete=False), replace(Q, region="other"))
    panel = engine(queries, fanout_limit=24)
    history = []
    rebuilds = 0
    for t in range(1, 51):
        changes = []
        for name in rng.sample("abcdefg", k=rng.randint(1, 6)):
            kind = rng.choice(SIGNS)
            changes.append(
                replace(
                    event(name, 3 * t, kind),
                    priority=rng.randrange(4),
                    region="other" if name == "g" else Q.region,
                    start=DAY + timedelta(days=rng.randint(-2, 0)),
                    end=DAY + timedelta(days=rng.randint(1, 3)),
                    requires=(
                        ("permit",) if kind != "withdraw" and rng.randrange(2) else ()
                    ),
                    unless=("ban",) if kind != "withdraw" and rng.randrange(2) else (),
                )
            )
        before = panel.proofs
        info = panel.update(*changes)
        rebuilds += info.rebuilt
        pairs = [(a, b) for a, b in zip(before, panel.proofs, strict=True)]
        assert info.affected == tuple(
            i for i, (a, b) in enumerate(pairs) if a.steps != b.steps
        )
        assert info.decisions == tuple(
            i for i, (a, b) in enumerate(pairs) if a.status != b.status
        )
        for i, p in enumerate(panel.proofs):
            assert panel.dependents(i, "ban", exception=True) == {
                s.rule.slot for s in p.steps if "ban" in s.rule.unless
            }
        history.append(panel.proofs)
    assert 0 < rebuilds < len(history)
    events = list(panel.log.events)
    rng.shuffle(events)
    replayed = engine.replay(queries, Log(tuple(events)))
    for tick, frozen in enumerate(history, 1):
        assert tuple(replayed.proof(i, 3 * tick) for i in range(len(queries))) == frozen
        check(panel, queries, 3 * tick)
        check(panel, queries, 3 * tick - 1)


def test_budget_guard_and_invalid_batch_never_partially_commits():
    panel = Indexed((Q, Q), fanout_limit=2)
    assert not panel.update(event()).rebuilt
    snapshot = panel.proofs
    for changes in (
        (),
        (event(),),
        (event("a", 2), event("b", 3)),
        (event("a", 2), event("a", 2)),
        (event("new", 2), replace(event(tick=2), region="other")),
        (replace(event(tick=2), version="1"),),
    ):
        with pytest.raises(ValueError):
            panel.update(*changes)
        assert panel.proofs == snapshot and panel.log.head == 1
    assert panel.update(event("a", 2), event("b", 2)).rebuilt
    assert panel.update(event("a", 3), rebuild=True).rebuilt
    check(panel, (Q, Q), 3)
    for k in (-1, True, 4):
        with pytest.raises(ValueError):
            panel.proof(0, k)
    with pytest.raises(IndexError):
        panel.proof(-1)
    assert Indexed(()).update(event()).evaluated == 0


def test_public_text_replay():
    queries = tuple(map(question, DATES))
    panel = Indexed.replay(queries, pilot())
    for k in (0, 1, 2):
        check(panel, queries, k)


def test_core_does_not_import_other_evaluators():
    tree = ast.parse(Path(__file__).with_name("incremental.py").read_text())
    imports = {
        node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
    }
    assert imports <= {
        "model",
        "bisect",
        "collections",
        "dataclasses",
        "itertools",
        "operator",
    }
    assert not any(isinstance(node, ast.Import) for node in ast.walk(tree))


@pytest.mark.parametrize("rebuild", [False, True])
def test_order_cache_new_slots_interleaved_with_replacements(rebuild):
    queries = (Q, replace(Q, valid=DAY - timedelta(days=1)))
    panel = Ordered(queries)
    panel.update(event("z"), event("b"))
    first = panel.proofs
    panel.update(
        event("z", 2, "oppose"),
        replace(event("a", 2), start=DAY),
        event("b", 2, "withdraw"),
        event("m", 2, unless=("ban",)),
        rebuild=rebuild,
    )
    second = panel.proofs
    panel.update(event("z", 4, "withdraw"), event("b", 4))
    assert [p.status for p in second] == ["conflict", "unknown"]
    assert tuple(panel.proof(i, 1) for i in range(2)) == first
    assert tuple(panel.proof(i, 2) for i in range(2)) == second
    for k in range(5):
        check(panel, queries, k)
