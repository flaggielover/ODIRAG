"""RP-6 synthetic development controls. No private input, network or services."""

from collections import Counter
from dataclasses import replace
from datetime import timedelta
from itertools import product
from random import Random

import pytest
from counting import Counting
from date_filter import date_filter
from reference import batch
from replay import DATES, pilot, question
from test_completions import FACTS, SIGNS, complete_world, rules
from test_reference import DAY, Q, event


def test_classify_all_conservative_cases():
    # Ordered worlds, not independent samples. Derive direction from all
    # completions, then inspect the actual witness deficits for each gap.
    panels = tuple(
        replace(
            Q,
            facts=tuple(
                (k, v) for k, v in zip(FACTS, values, strict=True) if v is not None
            ),
        )
        for values in product((None, False, True), repeat=2)
    )
    strata, pivots, count = Counter(), Counter(), 0
    for pair in product(rules("a"), rules("b")):
        view = Counting(panels)
        assert view.update(*pair) == 2 * len(panels)
        for q, status in zip(panels, view.statuses(), strict=True):
            p = batch(view.log, q, 1)
            count += 1
            assert status == p.status
            if status != "unknown":
                continue
            known = dict(q.facts)
            missing = tuple(k for k in FACTS if k not in known)
            extensions = (
                known | dict(zip(missing, bits, strict=True))
                for bits in product((False, True), repeat=len(missing))
            )
            possible = {
                complete_world(pair, {k for k, v in facts.items() if v})
                for facts in extensions
            }
            if len(possible) != 1 or not possible <= set(SIGNS):
                continue
            winner = possible.pop()
            assert q.complete and len(p.steps) == 2
            a, b = p.steps
            assert all(
                s.state == "pending" and s.rule.effect == winner and not s.failed
                for s in p.steps
            )
            assert len(a.missing) == 1 and a.missing == b.missing
            key = a.missing[0]
            assert (key in a.rule.requires) != (key in b.rule.requires)
            assert (key in a.rule.unless) != (key in b.rule.unless)
            strata[len(known), winner] += 1
            pivots[key] += 1
    assert count == 11664
    assert strata == {
        (0, "support"): 16,
        (0, "oppose"): 16,
        (1, "support"): 128,
        (1, "oppose"): 128,
    }
    assert pivots == {"permit": 144, "transition": 144}


def _cross_check(view, queries):
    with date_filter(view.log) as select:
        for i, q in enumerate(queries):
            expected = batch(view.log, q, view.log.head)
            assert (
                view.visible(i)
                == select(q, view.log.head)
                == tuple(s.rule for s in expected.steps)
            )
            assert view.statuses()[i] == expected.status


def test_delta_counts_keep_alternatives_and_drop_only_the_last_witness():
    queries = (Q, replace(Q, complete=False), Q)
    view = Counting(queries)
    assert view.update(event("a"), event("b")) == 6
    assert view.update(event("a", 2)) == 3
    assert view.visible(0)[0].recorded == 2
    assert view.update(event("a", 3, "withdraw")) == 3
    assert view.statuses() == ("support", "unknown", "support")
    view.update(event("c", 4, "oppose", unless=("exception",)))
    assert view.statuses() == ("unknown",) * 3
    view.update(event("c", 5, "oppose"))
    assert view.statuses() == ("conflict", "unknown", "conflict")
    view.update(event("b", 6, "withdraw"))
    assert view.statuses() == ("oppose", "unknown", "oppose")
    # All changes take effect at once, no transient replacement exposed.
    view.update(event("b", 7), event("c", 7, "withdraw"))
    assert view.statuses() == ("support", "unknown", "support")
    _cross_check(view, queries)


def test_sparse_batches_and_conditions_against_sql_and_batch():
    rng = Random(20261227)
    queries = tuple(
        replace(Q, valid=DAY + timedelta(days=d), facts=facts)
        for d, facts in product(
            (-2, -1, 0, 1, 2),
            ((), (("a", False),), (("b", True),), (("a", True), ("b", False))),
        )
    )
    view = Counting(queries)
    _cross_check(view, queries)
    for tick in range(1, 81):
        changes = []
        for name in rng.sample(
            ("r", "s", "t", "u", "foreign", "other"), rng.randint(1, 6)
        ):
            sign = rng.choice((*SIGNS, "withdraw"))
            start = DAY + timedelta(days=rng.randint(-3, 2))
            changes.append(
                replace(
                    event(name, tick * 2**70, sign),
                    region="elsewhere" if name == "foreign" else Q.region,
                    claim="another" if name == "other" else Q.claim,
                    start=start,
                    end=start + timedelta(days=rng.randint(1, 5)),
                    priority=rng.randrange(3),
                    requires=("a",) if sign != "withdraw" and rng.randrange(2) else (),
                    unless=("b",) if sign != "withdraw" and rng.randrange(2) else (),
                )
            )
        assert view.update(*changes) == sum(
            e.region == q.region and e.claim == q.claim and e.start <= q.valid < e.end
            for e in changes
            for q in queries
        )
        _cross_check(view, queries)


def test_rejected_history_does_not_corrupt_the_counts():
    view = Counting((Q,))
    view.update(event())
    before = view.log, view.statuses(), view.visible(0)
    for changes in (
        (),
        (event(tick=1),),
        (event(tick=2), event(tick=2)),
        (event("new", 2), replace(event(tick=2), region="other")),
        (event("a", 2), event("b", 3)),
    ):
        with pytest.raises(ValueError):
            view.update(*changes)
        assert (view.log, view.statuses(), view.visible(0)) == before
    view.update(event(tick=2, effect="withdraw"))
    assert view.statuses() == ("unknown",)


def test_public_fragments_with_simulated_knowledge():
    queries = tuple(map(question, DATES))
    view = Counting(queries)
    for e in pilot().events:
        assert view.update(e) == 1
        _cross_check(view, queries)
    assert view.statuses() == ("oppose", "support")


def test_priority_strata_after_retracting_conditioned_rules():
    # Known exception beats an unknown obligation. If the exception is false,
    # the same obligation remains pending, so the lower rank cannot settle it.
    queries = tuple(
        replace(Q, facts=facts)
        for facts in (
            (("exception", True),),
            (("exception", False),),
            (("exception", False), ("permit", True)),
            (("exception", False), ("permit", False)),
        )
    )
    view = Counting(queries)
    assert view.update(event()) == 4
    edit = replace(
        event("special", 2, "oppose", requires=("permit",), unless=("exception",)),
        priority=1,
    )
    view.update(edit)
    assert view.statuses() == ("support", "unknown", "oppose", "support")
    view.update(event("peer", 3, "oppose"))
    assert view.statuses() == ("conflict", "conflict", "oppose", "conflict")
    view.update(event("special", 4, "withdraw"))
    assert view.statuses() == ("conflict",) * 4
    _cross_check(view, queries)


def test_high_fanout_partial_replacement_and_unchanged_end_boundary():
    day_after = DAY + timedelta(days=1)
    queries = (Q,) * 512 + (replace(Q, valid=day_after),)
    view = Counting(queries)
    assert view.update(event()) == 513
    assert view.update(replace(event(tick=2, effect="withdraw"), end=day_after)) == 512
    assert view.statuses() == ("unknown",) * 512 + ("support",)
    assert view.update(replace(event("x", 3), region="other")) == 0
    _cross_check(view, queries)
