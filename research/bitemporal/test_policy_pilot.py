"""AI-encoded public development fixtures, not independent human labels."""

from dataclasses import replace
from datetime import date
from itertools import pairwise

import pytest
from app.policy_intelligence.temporal import TemporalStatus
from certificate import verify
from policy_pilot import SOURCES, STOP, commencement, pilot, queries
from reference import batch
from replay import export


def test_amendment_history():
    log = pilot()
    # Expected governing amendment for each day in queries(), 0 means absent.
    by_cutoff = (
        (0, 0, 0, 0, 0, 0, 0),
        (0, 1, 1, 1, 1, 1, 0),
        (0, 1, 1, 2, 2, 2, 0),
        (0, 1, 1, 2, 2, 3, 0),
    )
    for cutoff, expected in enumerate(by_cutoff):
        for q, index in zip(queries(), expected, strict=True):
            proof = batch(log, q, cutoff)
            assert proof.status == ("unknown", "oppose", "support", "oppose")[index]
            assert tuple(s.rule.recorded for s in proof.steps) == (
                (index,) if index else ()
            )
            if index:
                assert (
                    proof.steps[0].rule.evidence.document_id == SOURCES[index - 1].url
                )
            assert verify(export(proof), log, q, cutoff)


def test_odirag_commencement_subset():
    log = pilot()
    for cutoff in range(4):
        for q in queries():
            statuses = commencement(q.valid, cutoff)
            for event, status in zip(log.events, statuses, strict=True):
                if event.recorded > cutoff:
                    assert status == TemporalStatus.UNKNOWN
                elif q.valid < event.start:
                    assert status == TemporalStatus.NOT_YET_EFFECTIVE
                else:
                    assert status == TemporalStatus.EFFECTIVE_NO_END_STATED
            # External adapter, valid only for this chain in amendment order.
            candidates = [
                i
                for i, s in enumerate(statuses, 1)
                if s == TemporalStatus.EFFECTIVE_NO_END_STATED and q.valid < STOP
            ]
            steps = batch(log, q, cutoff).steps
            assert [s.rule.recorded for s in steps] == candidates[-1:]


def test_scope_and_source_controls():
    log = pilot()
    q = queries()[3]
    assert q.valid == date(2025, 4, 1)
    assert batch(log, replace(q, region="elsewhere"), 3).status == "unknown"
    assert batch(log, replace(q, complete=False), 3).status == "unknown"
    assert all(a.new == b.old for a, b in pairwise(SOURCES))
    for row in SOURCES:
        with pytest.raises(ValueError, match="source changed"):
            row.check_source(b"unverified source")
    for cutoff in (-1, True, 4):
        with pytest.raises(ValueError):
            commencement(q.valid, cutoff)
