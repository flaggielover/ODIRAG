"""RP-5 development controls. All synthetic except the two public literal probes."""

import json
from dataclasses import replace
from itertools import combinations, product

import pytest
from cost_search import is_minimal, search
from model import Log
from reference import batch
from replay import DATES, SOURCE, export, pilot, question
from test_reference import Q, event


def panel(log, requests):
    return log, requests, tuple(export(batch(log, q, k)) for q, k in requests)


def alternatives(groups):
    # Each group is one claim. Its letters are exactly the top-tier sources.
    rules, requests = [], []
    for i, group in enumerate(groups):
        claim = str(i)
        requests.append((replace(Q, claim=claim), 1))
        for name in group:
            rules.append(replace(event(name), slot=("p", name, claim), claim=claim))
    return panel(Log(tuple(rules)), tuple(requests))


A, B, C = ((s, "1") for s in "abc")


def test_shared_cost_and_inclusion_are_distinct_objectives():
    data = alternatives(["ab", "ac"])
    prices = {A: 5, B: 3, C: 3}
    greedy = search(*data, prices, max_nodes=0)
    assert greedy.sources == (B, C) and greedy.cost == 6
    assert greedy.nodes == 0 and not greedy.proven_optimal
    assert is_minimal(*data, greedy.sources)
    assert not is_minimal(*data, (A, B))
    assert not is_minimal(*data, (A, A))
    assert not is_minimal(*data, (B,))
    assert not is_minimal(*data, (("a", "2"),))
    best = search(*data, prices, max_nodes=100)
    assert best.sources == (A,) and best.cost == 5 and best.proven_optimal
    assert is_minimal(*data, best.sources)
    # Changing A's price makes the cheapest cover larger than the smallest cover.
    cheaper = search(*data, {**prices, A: 9}, max_nodes=100)
    smallest = search(*data, dict.fromkeys(prices, 1), max_nodes=100)
    assert cheaper.proven_optimal and cheaper.sources == (B, C)
    assert smallest.proven_optimal and smallest.sources == (A,)


def test_budget_prefix_deterministic_and_never_certifies_early():
    data = alternatives(["ab", "ac"])
    prices = {A: 5, B: 3, C: 3}
    complete = search(*data, prices, max_nodes=100)
    previous = 6
    for budget in range(complete.nodes):
        run = search(*data, prices, max_nodes=budget)
        assert run.nodes == budget and not run.proven_optimal
        assert complete.cost <= run.cost <= previous
        assert run == search(*data, dict(reversed(prices.items())), max_nodes=budget)
        assert is_minimal(*data, run.sources)
        previous = run.cost
    assert complete == search(*data, prices, max_nodes=complete.nodes)


@pytest.mark.parametrize(
    "sign,opposite", [("support", "oppose"), ("oppose", "support")]
)
def test_highest_witness_and_all_adverse_or_conditional_records(sign, opposite):
    log = Log().append(
        replace(event("a", effect=sign), priority=2),
        replace(event("b", effect=sign), priority=2),
        event("cheap", effect=sign),
        event("adverse", effect=opposite),
        event("pending", effect=opposite, requires=("unknown",)),
        event("blocked", effect=sign, requires=("permit",)),
        event("waiver", effect=sign, unless=("permit",)),
        event("gone", effect="withdraw"),
    )
    data = panel(log, ((replace(Q, facts=(("permit", False),)), 1),))
    prices = {(e.evidence.document_id, e.version): 50 for e in log.events}
    prices.update({A: 3, B: 4, ("cheap", "1"): 0})
    result = search(*data, prices, max_nodes=100)
    assert result.certificates == data[2]
    assert json.loads(data[2][0])["status"] == sign
    assert result.sources == tuple(sorted(set(prices) - {B, ("cheap", "1")}))
    assert result.cost == 253 and result.proven_optimal
    assert is_minimal(*data, result.sources)
    for source in result.sources:
        assert not is_minimal(*data, tuple(s for s in result.sources if s != source))


def test_undecidable_cases_keep_all_sources_and_no_synthetic_answer():
    for log, query, expected in [
        (Log((event("a"), event("b", effect="oppose"))), Q, "conflict"),
        (
            Log((event("a"), event("b", effect="oppose", unless=("waiver",)))),
            Q,
            "unknown",
        ),
        (Log((event("a"), event("b"))), replace(Q, complete=False), "unknown"),
    ]:
        data = panel(log, ((query, 1),))
        result = search(*data, {A: 100, B: 0}, max_nodes=100)
        assert json.loads(result.certificates[0])["status"] == expected
        assert result.sources == (A, B)
    empty = panel(Log(), ((Q, 0),))
    assert search(*empty, {}, max_nodes=1).sources == ()


def test_source_versions_are_charged_separately_but_exact_repeats_once():
    data = panel(
        pilot(),
        ((question(DATES[0]), 1), (question(DATES[0]), 2), (question(DATES[1]), 2)),
    )
    prices = {(SOURCE, day.isoformat()): 4 for day in DATES}
    result = search(*data, prices, max_nodes=100)
    assert result.sources == tuple(sorted(prices)) and result.cost == 8
    assert result.certificates == data[2]


def test_verify_entire_panel_before_display_reduction():
    log, req, wires = alternatives(["ab", "ac"])
    prices = {A: 1, B: 2, C: 2}
    # Even an omitted alternative must be present in the full certificate.
    bad = json.loads(wires[0])
    bad["steps"].pop()
    for altered in (
        wires[:1],
        wires[::-1],
        (wires[0] + " ", wires[1]),
        (json.dumps(bad, sort_keys=True), wires[1]),
    ):
        with pytest.raises(ValueError):
            search(log, req, altered, prices, max_nodes=0)
        with pytest.raises(ValueError):
            is_minimal(log, req, altered, (A,))
    with pytest.raises(ValueError):
        search(log, (), (), {}, max_nodes=1)


@pytest.mark.parametrize("invalid", [True, -1, 1.5, None])
def test_reject_invalid_budgets_and_prices(invalid):
    data = alternatives(["a"])
    with pytest.raises(ValueError):
        search(*data, {A: 1}, max_nodes=invalid)
    for prices in ({A: invalid}, {}, {A: 1, B: 0}):
        with pytest.raises(ValueError):
            search(*data, prices, max_nodes=10)


def subsets(domain):
    for count in range(len(domain) + 1):
        yield from combinations(domain, count)


def test_bounded_exact_against_independent_powerset_control():
    # Ground truth comes directly from a synthetic incidence matrix.
    choices = list(subsets("abc"))[1:]
    checked = 0
    for rows in product(choices, repeat=3):
        data = alternatives(rows)
        domain = sorted(set().union(*rows))
        costs = {s: i for s, i in zip("abc", (4, 2, 0), strict=True)}
        prices = {(s, "1"): costs[s] for s in domain}
        expected = min(
            (sum(costs[s] for s in pick), len(pick), tuple((s, "1") for s in pick))
            for pick in subsets(domain)
            if all(set(pick).intersection(row) for row in rows)
        )
        result = search(*data, prices, max_nodes=15)
        assert result.proven_optimal
        assert (result.cost, len(result.sources), result.sources) == expected
        checked += 1
    assert checked == 343
