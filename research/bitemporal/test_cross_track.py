"""Development controls across independent code paths. No held-out files."""

from dataclasses import replace

import policy_pilot
import pytest
from certificate import verify
from cost_search import search
from counting import Counting
from date_filter import date_filter
from incremental import Indexed
from reference import batch
from replay import export
from test_reference import Q, event


def test_amendments_and_historical_wires():
    queries = policy_pilot.queries()
    log = policy_pilot.pilot()
    indexed = Indexed(queries)
    counter = Counting(queries)
    with date_filter(log) as select:
        for k in range(4):
            if k:
                indexed.update(log.events[k - 1])
                counter.update(log.events[k - 1])
            for i, q in enumerate(queries):
                current = indexed.proof(i)
                assert current == batch(log, q, k)
                assert current.status == counter.statuses()[i]
                assert (
                    tuple(s.rule for s in current.steps)
                    == counter.visible(i)
                    == select(q, k)
                )
                assert verify(export(current), log, q, k)
    # After 2026 instrument arrives, an old answer cannot be redated.
    prior, latest = indexed.proof(5, 2), indexed.proof(5, 3)
    assert (prior.status, latest.status) == ("support", "oppose")
    assert not verify(export(replace(prior, cutoff=3)), log, queries[5], 3)
    wires = (export(prior), export(latest))
    costs = {
        (p.steps[0].rule.evidence.document_id, p.steps[0].rule.version): 1
        for p in (prior, latest)
    }
    chosen = search(log, ((queries[5], 2), (queries[5], 3)), wires, costs, max_nodes=16)
    assert chosen.proven_optimal and chosen.cost == 2 and chosen.certificates == wires


def test_high_fanout_rebuild_matches_local_index_and_history():
    queries = tuple(replace(Q, scope=f"synthetic-{i}") for i in range(1025))
    limited, local = Indexed(queries), Indexed(queries, fanout_limit=10000)
    initial = tuple(event(str(i)) for i in range(4))
    assert limited.update(*initial).rebuilt
    assert not local.update(*initial).rebuilt
    later = (event("3", 2, "withdraw"), event("new", 2, "oppose", unless=("waiver",)))
    for engine in (limited, local):
        info = engine.update(*later)
        assert not info.rebuilt and info.evaluated == 2050
        assert info.overwritten == 1025 and info.decisions == tuple(range(1025))
    assert limited.proofs == local.proofs
    for i, q in enumerate(queries):
        for k in (1, 2):
            assert limited.proof(i, k) == batch(local.log, q, k)


@pytest.mark.parametrize(
    "damage", ["drop", "sign", "pending", "source", "stale", "status"]
)
def test_mutated_indexed_certificates_are_rejected(damage):
    panel = Indexed((Q,))
    panel.update(event("a"), event("b", effect="oppose", unless=("waiver",)))
    old = panel.proof(0)
    panel.update(replace(event("a", 2), priority=2))
    proof = panel.proof(0)
    a, b = proof.steps
    variants = {
        "drop": replace(proof, steps=(a,)),
        "sign": replace(
            proof, steps=(a, replace(b, rule=replace(b.rule, effect="support")))
        ),
        "pending": replace(proof, steps=(a, replace(b, missing=()))),
        "source": replace(
            proof, steps=(replace(a, rule=replace(a.rule, version="v3")), b)
        ),
        "stale": replace(old, cutoff=2, status=proof.status),
        "status": replace(proof, status="oppose"),
    }
    bad = variants[damage]
    assert verify(export(proof), panel.log, Q, 2)
    assert not verify(export(bad), panel.log, Q, 2)
    with pytest.raises(ValueError, match="unverified"):
        search(panel.log, ((Q, 2),), (export(bad),), {}, max_nodes=0)


def test_benchmark_checks_projections_and_counts_work():
    from benchmark import CASES, METHODS, SIZE, SLOTS, audit, quantiles, workload

    for name, (slots, days) in CASES.items():
        data = workload(name, 2)
        assert data == workload(name, 2)
        report = audit(*data)
        assert report["verified"] == {"full_proofs": 3 * SIZE, "history": 3}
        assert report["affected"] == [SIZE, days, days]
        assert report["rebuilt"] == [True, name == "global", name == "global"]
        for method in METHODS:
            expected = (
                SLOTS * SIZE
                if method == "batch"
                else (SLOTS if method == "naive" else slots) * days
            )
            assert report["evaluated"][method] == [SIZE * SLOTS, expected, expected]
    assert quantiles(list(range(100, 0, -1))) == [50, 95, 99]
    assert quantiles([]) == []
