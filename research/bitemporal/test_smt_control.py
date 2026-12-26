"""Check small archived SMT optima directly without requiring Z3."""

import json
from pathlib import Path

from cost_search import search
from smt_control import BUDGETS, CASES, fixtures, instance
from test_cost_search import subsets


def test_matrix_archive_and_budget_prefixes():
    source = Path(__file__).parent / "results" / "20261226-smt.jsonl"
    with source.open() as f:
        assert json.loads(next(f))["budgets"] == list(BUDGETS)
        for args, row in zip(CASES, map(json.loads, f), strict=True):
            assert row["case"] == list(args)
            groups, mandatory, prices = instance(*args)
            assert (groups, mandatory, prices) == (
                row["groups"],
                row["mandatory"],
                row["prices"],
            )
            assert row["optimum"] == powerset(groups, mandatory, prices)
            data = fixtures(groups, args[2])
            best = None
            for limit, expected in zip(BUDGETS, row["budgets"], strict=True):
                run = search(
                    *data, {(s, "1"): c for s, c in prices.items()}, max_nodes=limit
                )
                assert run.certificates == data[2]
                keys = [s for s, v in run.sources if v == "1"]
                assert len(keys) == len(run.sources)
                assert expected == {
                    "limit": limit,
                    "nodes": run.nodes,
                    "cost": run.cost,
                    "selected": keys,
                    "proven": run.proven_optimal,
                }
                assert set(mandatory) <= set(keys)
                assert all(set(keys).intersection(g) for g in groups)
                assert run.cost == sum(prices[s] for s in keys)
                assert all(
                    any(set(keys).intersection(g) == {k} for g in groups)
                    for k in set(keys) - set(mandatory)
                )
                rank = (run.cost, len(keys), keys)
                assert best is None or rank <= best
                best = rank
                if run.proven_optimal:
                    assert [run.cost, keys] == row["optimum"]
            assert run.proven_optimal


def powerset(groups, mandatory, prices):
    # Independent incidence-only enumeration. Include all required sources.
    cost, _, chosen = min(
        (sum(prices[k] for k in pick), len(pick), list(pick))
        for pick in subsets(sorted(prices))
        if set(mandatory) <= set(pick)
        and all(set(pick).intersection(g) for g in groups)
    )
    return [cost, chosen]
