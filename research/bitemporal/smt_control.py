"""Optional RP-5 comparator on synthetic incidence matrices, no optimizer internals."""

import json
from dataclasses import replace
from itertools import product
from random import Random

from cost_search import search
from model import Log
from reference import batch
from replay import export
from test_reference import Q, event

BUDGETS = (0, 4, 32, 4096)
CASES = tuple(
    product((7, 9803, 20261226, 311), (4, 8, 12), (False, True), (False, True))
)


def instance(seed, width, incomplete, unit):
    rng = Random(seed)
    names = [f"s{i:02d}" for i in range(width)]
    groups = [
        sorted(rng.sample(names, rng.randint(2, min(5, width)))) for _ in range(width)
    ]
    mandatory = sorted({"counter", *(groups[0] if incomplete else ())})
    prices = {
        s: 1 if unit else rng.randrange(8) for s in sorted({"counter"}.union(*groups))
    }
    return groups, mandatory, prices


def fixtures(groups, incomplete):
    # A single shared lower-tier counter-source. Unknown rows require every source.
    rules, requests = [], []
    for i, group in enumerate(groups):
        claim = str(i)
        q = replace(Q, claim=claim, complete=not (incomplete and i == 0))
        requests.append((q, 1))
        for name in [*group, "counter"]:
            counter = name == "counter"
            rules.append(
                replace(
                    event(name, effect="oppose" if counter else "support"),
                    claim=claim,
                    slot=("p", name, claim),
                    priority=0 if counter else 1,
                )
            )
    log = Log(tuple(rules))
    return log, tuple(requests), tuple(export(batch(log, q, k)) for q, k in requests)


def optimum(groups, mandatory, prices):
    """Optimize from the matrix, then demand UNSAT for any lexicographic improvement."""
    import z3

    names = sorted(prices)
    take = {s: z3.Bool(s) for s in names}
    hard = [take[s] for s in mandatory]
    hard.extend(z3.Or([take[s] for s in group]) for group in groups)
    cost = z3.Sum([z3.If(take[s], prices[s], 0) for s in names])
    count = z3.Sum([z3.If(take[s], 1, 0) for s in names])
    opt = z3.Optimize()
    opt.add(*hard)
    opt.minimize(cost)
    opt.minimize(count)
    # Among equal-size sets, prefer including the first differing key.
    opt.minimize(
        z3.Sum([z3.If(take[s], 0, 1 << i) for i, s in enumerate(reversed(names))])
    )
    if opt.check() != z3.sat:
        raise AssertionError("no SMT incumbent")
    model = opt.model()
    chosen = [s for s in names if z3.is_true(model.eval(take[s]))]
    value = sum(prices[s] for s in chosen)
    proof = z3.Solver()
    proof.add(*hard)
    earlier = []
    prefix = []
    for s in names:
        if s not in chosen:
            earlier.append(z3.And(*prefix, take[s]))
        prefix.append(take[s] == (s in chosen))
    proof.add(
        z3.Or(
            cost < value,
            z3.And(cost == value, count < len(chosen)),
            z3.And(cost == value, count == len(chosen), z3.Or(earlier)),
        )
    )
    if proof.check() != z3.unsat:
        raise AssertionError("failed to exclude a better selection")
    return value, chosen


def run(seed, width, incomplete, unit):
    groups, mandatory, prices = instance(seed, width, incomplete, unit)
    target = optimum(groups, mandatory, prices)
    inputs = fixtures(groups, incomplete)
    budgets = []
    for limit in BUDGETS:
        result = search(
            *inputs, {(s, "1"): c for s, c in prices.items()}, max_nodes=limit
        )
        selected = [s for s, v in result.sources if v == "1"]
        selected_set = set(selected)
        if (
            result.certificates != inputs[2]
            or len(selected_set) != len(result.sources)
            or not set(mandatory) <= selected_set
            or any(selected_set.isdisjoint(g) for g in groups)
            or result.cost != sum(prices[s] for s in selected)
        ):
            raise AssertionError(("infeasible", limit))
        match = (result.cost, selected) == target
        if (result.proven_optimal and not match) or result.cost < target[0]:
            raise AssertionError(("invalid optimum", limit))
        budgets.append(
            {
                "limit": limit,
                "nodes": result.nodes,
                "proven": result.proven_optimal,
                "cost": result.cost,
                "selected": selected,
            }
        )
    return {
        "case": [seed, width, incomplete, unit],
        "groups": groups,
        "mandatory": mandatory,
        "prices": prices,
        "optimum": target,
        "budgets": budgets,
    }


if __name__ == "__main__":
    import z3

    print(json.dumps({"z3": z3.get_version_string(), "budgets": BUDGETS}))
    for case in CASES:
        print(json.dumps(run(*case), sort_keys=True), flush=True)
