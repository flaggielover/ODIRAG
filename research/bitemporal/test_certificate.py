"""Check authentic and corrupted exports against a separately supplied history."""

import json
from dataclasses import replace
from itertools import product

from certificate import verify
from model import Log
from reference import batch
from replay import DATES, export, pilot, question
from test_reference import Q, event


def test_pilot_history_and_scope():
    log = pilot()
    for day, tick in product(DATES, (1, 2)):
        q = question(day)
        wire = export(batch(log, q, tick))
        assert verify(wire, log, q, tick)
        assert not verify(wire, log, q, 3 - tick)
        assert not verify(wire, log, replace(q, scope="other"), tick)
        assert not verify(wire, log, replace(q, region="other"), tick)
        assert not verify(wire, log, replace(q, complete=False), tick)
        assert not verify(wire, log, q, True)
        assert not verify(wire + " ", log, q, tick)
        assert not verify('{"cutoff": 1, ' + wire[1:], log, q, tick)
    before = Log((log.events[0],))
    wire = export(batch(before, question(DATES[0]), 1))
    assert verify(wire, log, question(DATES[0]), 1)


def test_omissions_false_claims_and_changed_evidence():
    q = replace(Q, facts=(("authorized", True),))
    log = Log().append(
        replace(event("base", requires=("authorized",)), priority=3),
        event("alt"),
        event("denial", effect="oppose"),
        event("except", effect="oppose", unless=("waiver",)),
    )
    wire = export(batch(log, q, 1))
    assert verify(wire, log, q, 1)
    assert not verify(wire, log, replace(q, facts=()), 1)
    assert not verify(wire, Log(log.events[:-1]), q, 1)
    for index in range(4):
        bad = json.loads(wire)
        del bad["steps"][index]
        assert not verify(json.dumps(bad, sort_keys=True), log, q, 1)
    for path, value in [
        (("status",), "oppose"),
        (("query", "facts", 0, 1), 1),
        (("query", "valid"), "2005-01-01"),
        (("steps", 3, "missing"), []),
        (("steps", 3, "state"), "blocked"),
        (("steps", 1, "rule", "version"), "fake"),
        (("steps", 1, "rule", "priority"), 0),
        (("steps", 1, "rule", "text_sha256"), "0" * 64),
        (("steps", 1, "rule", "evidence", "start"), 1),
        (("steps", 1, "rule", "evidence", "quote"), "fake"),
    ]:
        bad = json.loads(wire)
        obj = bad
        for key in path[:-1]:
            obj = obj[key]
        assert obj[path[-1]] != value or type(obj[path[-1]]) is not type(value)
        obj[path[-1]] = value
        assert not verify(json.dumps(bad, sort_keys=True), log, q, 1)


def test_all_ranks_signs_and_uncertainty():
    options = list(product(("support", "oppose", "withdraw"), range(2)))
    statuses = set()
    for (a, x), (b, y), f in product(options, options, (True, False, None)):
        q = replace(Q, facts=() if f is None else (("flag", f),))
        log = Log().append(
            replace(event("first", effect=a), priority=x),
            replace(
                event("second", effect=b),
                priority=y,
                unless=() if b == "withdraw" else ("flag",),
            ),
        )
        proof = batch(log, q, 1)
        statuses.add(proof.status)
        assert verify(export(proof), log, q, 1)
    assert statuses == {"support", "oppose", "conflict", "unknown"}
