"""Public dev checks only. Never read an evaluation holdout."""

from dataclasses import replace
from datetime import date
from itertools import permutations, product

import pytest
from app.policy_intelligence.models import Evidence
from model import Event, Log, Query
from reference import batch
from replay import DATES, export, pilot, question

DAY = date(2020, 6, 1)
Q = Query("R", "eligible", DAY, (), "synthetic-v0", True)


def event(name="base", tick=1, effect="support", **kwargs):
    text = f"fixture {name} {tick} {effect}"
    return Event(
        ("policy", "article", name),
        "R",
        "eligible",
        tick,
        date(2020, 1, 1),
        date(2021, 1, 1),
        effect,
        0,
        str(tick),
        text,
        Evidence(name, 0, len(text), text),
        **kwargs,
    )


def test_real_text_snapshot_and_late_record():
    assert [batch(pilot(), question(v), k).status for v in DATES for k in (1, 2)] == [
        "oppose",
        "oppose",
        "unknown",
        "support",
    ]
    assert batch(pilot(), question(DAY), 2).status == "unknown"
    assert export(batch(pilot(), question(DATES[0]), 1)) == export(
        batch(Log(pilot().events[:1]), question(DATES[0]), 1)
    )


def test_local_withdrawal_keeps_alternative_and_history():
    original = Log().append(event(), event("other"))
    withdrawal = replace(event("base", 2, "withdraw"), start=DAY)
    log = original.append(withdrawal)
    proof = batch(log, Q, 2)
    assert proof.status == "support"
    assert [s.state for s in proof.steps] == ["withdrawn", "active"]
    assert batch(log, Q, 1) == batch(original, Q, 1)
    assert (
        batch(log, replace(Q, valid=date(2020, 5, 31)), 2).steps
        == batch(original, Q, 1).steps
    )
    assert batch(log, replace(Q, valid=withdrawal.end), 2).status == "unknown"


def test_backdated_correction_and_unrelated_event():
    log = Log().append(event()).append(event("base", 2, "oppose"))
    assert batch(log, Q, 1).status == "support"
    assert batch(log, Q, 2).status == "oppose"
    more = log.append(replace(event("remote", 3), region="elsewhere"))
    assert batch(log, Q, 2).steps == batch(more, Q, 3).steps
    assert batch(log, replace(Q, complete=False), 2).status == "unknown"


def test_priority_exception_and_permutations():
    rules = [
        event(),
        event("alt"),
        replace(event("bar", 1, "oppose", unless=("waiver",)), priority=2),
    ]
    for facts, status in [
        ((), "unknown"),
        ((("waiver", True),), "support"),
        ((("waiver", False),), "oppose"),
    ]:
        query = replace(Q, facts=facts)
        proofs = {batch(Log(p), query, 1) for p in permutations(rules)}
        assert len(proofs) == 1
        assert proofs.pop().status == status
    assert batch(Log(tuple(rules)), Q, 1).steps[1].missing == ("waiver",)


def test_exhaustive_two_slot_active_worlds():
    # Each slot is absent, withdrawn or signed, independently at either priority.
    for (a, b), (x, y) in product(
        product([None, "support", "oppose", "withdraw"], repeat=2),
        product(range(2), repeat=2),
    ):
        choices = [(a, x), (b, y)]
        events = tuple(
            replace(event(str(i), 1, sign), priority=level)
            for i, (sign, level) in enumerate(choices)
            if sign
        )
        positives = [v for s, v in choices if s == "support"]
        negatives = [v for s, v in choices if s == "oppose"]
        pos, neg = max(positives, default=-1), max(negatives, default=-1)
        expected = (
            "unknown"
            if pos == neg == -1
            else "conflict" if pos == neg else "support" if pos > neg else "oppose"
        )
        log = Log(events)
        assert batch(log, Q, log.head).status == expected


@pytest.mark.parametrize("values", list(product([None, True, False], repeat=3)))
def test_joint_conditions(values):
    rule = event(requires=("local", "authorized"), unless=("transition",))
    facts = tuple(
        (k, v)
        for k, v in zip(("local", "authorized", "transition"), values, strict=True)
        if v is not None
    )
    proof = batch(Log((rule,)), replace(Q, facts=facts), 1)
    expected = (
        "blocked"
        if False in values[:2] or values[2] is True
        else ("pending" if None in values else "active")
    )
    assert proof.steps[0].state == expected
    assert proof.status == ("support" if expected == "active" else "unknown")


def test_reject_ambiguous_inputs():
    base = event()
    log = Log((base,))
    with pytest.raises(ValueError):
        log.append(base)
    with pytest.raises(ValueError):
        Log((base, base))
    with pytest.raises(ValueError):
        log.append(replace(event("base", 2), version="1"))
    with pytest.raises(ValueError):
        log.append(replace(event("base", 2), region="other"))
    with pytest.raises(ValueError):
        replace(base, evidence=replace(base.evidence, start=-1))
    with pytest.raises(ValueError):
        replace(base, end=base.start)
    with pytest.raises(ValueError):
        replace(Q, facts=(("p", True), ("p", False)))
    with pytest.raises(ValueError):
        batch(log, Q, 2)
