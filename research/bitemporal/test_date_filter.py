from dataclasses import replace
from datetime import timedelta
from itertools import product

import pytest
from date_filter import date_filter
from model import Log
from reference import batch
from replay import DATES, pilot, question
from test_reference import DAY, Q, event


def test_empty_and_outside_knowledge():
    with date_filter(Log()) as select:
        assert select(Q, 0) == ()
        for bad in (-1, 1, True, 0.0):
            with pytest.raises(ValueError):
                select(Q, bad)


def test_late_correction_and_partial_withdrawal_do_not_erase_earlier_views():
    first = event()
    late = replace(event(tick=5, effect="oppose"), start=DAY)
    stop = replace(
        event(tick=2**70, effect="withdraw"), start=DAY, end=DAY + timedelta(days=1)
    )
    other = replace(event("alt"), requires=("missing",))
    log = Log((stop, late, first, other))
    with date_filter(log) as select:
        assert select(Q, 4) == (other, first)
        assert select(Q, 5) == (other, late)
        assert select(Q, log.head) == (other, stop)
        assert select(replace(Q, valid=stop.end), log.head) == (other, late)
        assert select(replace(Q, valid=DAY - timedelta(days=1)), log.head) == (
            other,
            first,
        )
        assert select(replace(Q, region="other"), log.head) == ()
        assert select(replace(Q, claim="other"), log.head) == ()


def test_official_snapshots():
    log = pilot()
    with date_filter(log) as select:
        for day, k in product(DATES, (1, 2)):
            q = question(day)
            assert select(q, k) == tuple(s.rule for s in batch(log, q, k).steps)
        # A valid-time-only lookup at the latest knowledge state leaks the later text.
        assert select(question(DATES[1]), 1) == ()
        assert select(question(DATES[1]), 2) == (log.events[1],)


def test_bounded_history_selection():
    effects = ("support", "oppose", "withdraw")
    checked = leaked = 0
    for a, b, edit, owner, width in product(
        effects, effects, effects, ("a", "b"), (1, 2)
    ):
        changes = replace(
            event(owner, 2, edit), start=DAY, end=DAY + timedelta(days=width)
        )
        log = Log((event("b", 1, b), changes, event("a", 1, a)))
        with date_filter(log) as select:
            for offset, k in product((-1, 0, 1, 2), (1, 2)):
                q = replace(Q, valid=DAY + timedelta(days=offset))
                expected = tuple(step.rule for step in batch(log, q, k).steps)
                assert select(q, k) == expected
                leaked += select(q, log.head) != expected
                checked += 1
    assert (checked, leaked) == (864, 162)
