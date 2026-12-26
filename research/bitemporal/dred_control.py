"""Optional external DRedMTL projection. See EXTERNAL.md for pinned source setup."""

import copy
import json
from contextlib import redirect_stdout
from datetime import date, timedelta
from io import StringIO
from random import Random

from app.policy_intelligence.models import Evidence
from certificate import verify
from incremental import Indexed
from model import Event, Query
from reference import batch
from replay import export

DAY = date(2026, 1, 1)
# Fixed polarity per slot, one binding, one precedence, no conditions.
SIGNS = {"Base": "support", "Other": "support", "Denial": "oppose"}
RULES = [
    "Positive(X):-Base(X)",
    "Positive(X):-Other(X)",
    "Negative(X):-Denial(X)",
    "Following(X):-Diamondminus[1,1]Positive(X)",
]


def journal(seed):
    yield (("Base", 0, 8, True), ("Other", 3, 6, True), ("Denial", 1, 2, True))
    yield (("Base", 2, 7, False),)
    yield (("Other", 5, 8, True),)
    yield (("Other", 3, 8, False), ("Base", 4, 6, True))
    yield (("Denial", 4, 5, True),)
    yield (("Base", 1, 6, False),)
    yield (("Denial", 0, 9, False),)
    yield (("Base", 1, 6, True),)
    # Keep day zero present so the external dataset always has finite bounds.
    rng = Random(seed)
    for _ in range(24):
        left = rng.randrange(1, 8)
        yield (
            (
                rng.choice(tuple(SIGNS)),
                left,
                rng.randrange(left + 1, 9),
                bool(rng.randrange(2)),
            ),
        )


def event(tick, write):
    name, left, right, present = write
    text = f"synthetic {tick} {write}"
    return Event(
        ("p", name, "r"),
        "R",
        "claim",
        tick,
        DAY + timedelta(days=left),
        DAY + timedelta(days=right),
        SIGNS[name] if present else "withdraw",
        0,
        str(tick),
        text,
        Evidence(name, 0, len(text), text),
    )


def _contains(interval, x):
    return (
        interval.left_value < x or (interval.left_value == x and not interval.left_open)
    ) and (
        x < interval.right_value
        or (interval.right_value == x and not interval.right_open)
    )


def _truth(data, predicate, day):
    return any(
        _contains(interval, day)
        for intervals in data.get(predicate, {}).values()
        for interval in intervals
    )


def _build(api, facts):
    cr = api.CanonicalRepresentation(
        copy.deepcopy(facts), api.load_program(RULES.copy())
    )
    cr.initilization()
    _, _, vl, lp, ll, vr, rp, rl = api.find_periods(cr)
    if vl is not None or vr is not None:
        raise ValueError("unexpected periodic representation")
    return cr, (vl, lp, ll, vr, rp, rl)


def _delta(api, writes, present):
    return api.load_dataset(
        [
            f"{name}(a)@[{left},{right})"
            for name, left, right, add in writes
            if add == present
        ]
    )


def run(api, seed):
    queries = tuple(
        Query("R", "claim", DAY + timedelta(days=d), (), "synthetic", True)
        for d in range(10)
    )
    panel = Indexed(queries)
    changes = 0
    for tick, writes in enumerate(journal(seed), 1):

        # Translate interval assignments directly, without reading any proof.
        panel.update(*(event(tick, w) for w in writes))
        if tick == 1:
            facts = _delta(api, writes, True)
            cr, periods = _build(api, facts)
        else:
            facts, cr, vl, vr, lp, rp, ll, rl = api.DRED(
                facts,
                cr,
                _delta(api, writes, False),
                _delta(api, writes, True),
                *periods,
                is_acyclic=True,
            )
            if vl is not None or vr is not None:
                raise ValueError("unexpected periodic representation")
            periods = vl, lp, ll, vr, rp, rl
            changes += 1

        fresh, _ = _build(api, facts)
        last_positive = False
        for day, proof in enumerate(panel.proofs):
            if proof != batch(panel.log, queries[day], tick) or not verify(
                export(proof), panel.log, queries[day], tick
            ):
                raise AssertionError(("internal", seed, tick, day))
            active = {s.rule.slot[1] for s in proof.steps if s.state == "active"}
            plus = bool(active & {"Base", "Other"})
            minus = "Denial" in active
            expected = {name: name in active for name in SIGNS}
            expected.update(Positive=plus, Negative=minus, Following=last_positive)
            for name, value in expected.items():
                got = _truth(cr.D, name, day)
                rebuilt = _truth(fresh.D, name, day)
                if (got, rebuilt) != (value, value):
                    raise AssertionError(
                        (seed, tick, writes, day, name, value, got, rebuilt)
                    )
            state = {
                (False, False): "unknown",
                (True, False): "support",
                (False, True): "oppose",
                (True, True): "conflict",
            }[_truth(cr.D, "Positive", day), _truth(cr.D, "Negative", day)]
            if state != proof.status:
                raise AssertionError((seed, tick, day, state, proof.status))
            last_positive = plus
    return {
        "seed": seed,
        "updates": changes,
        "snapshots": changes + 1,
        "points": len(queries) * (changes + 1),
    }


if __name__ == "__main__":
    import DRED_mtl

    for seed in (7, 9803, 20261226):
        with redirect_stdout(StringIO()):
            stats = run(DRED_mtl, seed)
        print(json.dumps(stats, sort_keys=True))
