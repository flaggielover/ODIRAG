"""Optional RP-5 development cross-check. No solver dependency for other modules."""

import json
import random
from dataclasses import replace

from cost_search import is_minimal, search
from incremental import Indexed
from model import Log
from replay import export
from test_reference import Q, event


def exercise(seed=20261226, trials=64):
    import z3

    rng = random.Random(seed)
    limited, worse = 0, 0
    for case in range(trials):
        n = rng.randint(4, 10)
        groups = [rng.sample(range(n), rng.randint(1, n)) for _ in range(7)]
        # External incidence, not recovered by calling the searcher's cover builder.
        ids = sorted(set().union(*groups))
        prices = {i: rng.randrange(8) for i in ids}
        solver = z3.Optimize()
        solver.set(timeout=5000)
        use = {i: z3.Bool(f"s{i}") for i in ids}
        for g in groups:
            solver.add(z3.Or(*(use[i] for i in g)))
        objectives = [
            z3.Sum([z3.If(use[i], prices[i], 0) for i in ids]),
            z3.Sum([z3.If(use[i], 1, 0) for i in ids]),
            *(z3.If(use[i], 0, 1) for i in ids),
        ]
        handles = [solver.minimize(v) for v in objectives]
        if solver.check() != z3.sat or any(
            not z3.eq(h.lower(), h.upper()) for h in handles
        ):
            raise RuntimeError(f"unproven solver optimum in trial {case}")
        model = solver.model()
        expected = {(str(i), "1") for i in ids if z3.is_true(model.eval(use[i]))}

        # Encode the same incidence in v0 plus an unavoidable suppressed rebuttal.
        rules = []
        queries = []
        for j, group in enumerate(groups):
            claim = f"c{j}"
            queries.append(replace(Q, claim=claim))
            for i in group:
                rules.append(
                    replace(
                        event(str(i)),
                        slot=("p", claim, str(i)),
                        claim=claim,
                        priority=2,
                    )
                )
        rules.append(replace(event("against", effect="oppose"), claim="c0"))
        expected.add(("against", "1"))
        costs = {(str(i), "1"): price for i, price in prices.items()}
        costs["against", "1"] = 10
        log = Log(tuple(rules))
        panel = Indexed.replay(tuple(queries), log)
        requests = tuple((q, 1) for q in queries)
        wires = tuple(map(export, panel.proofs))
        inputs = log, requests, wires
        exact = search(*inputs, costs, max_nodes=4096)
        if not (
            exact.proven_optimal
            and exact.sources == tuple(sorted(expected))
            and exact.cost == sum(costs[s] for s in expected)
            and is_minimal(*inputs, exact.sources)
        ):
            raise AssertionError((case, exact.sources, expected))
        prefix = search(*inputs, costs, max_nodes=3)
        if not is_minimal(*inputs, prefix.sources) or prefix.cost < exact.cost:
            raise AssertionError(case)
        if prefix.proven_optimal and prefix.sources != exact.sources:
            raise AssertionError(case)
        limited += not prefix.proven_optimal
        worse += prefix.cost > exact.cost
    return {
        "seed": seed,
        "trials": trials,
        "z3": z3.get_version_string(),
        "unproven_at_three_nodes": limited,
        "costlier_at_three_nodes": worse,
    }


if __name__ == "__main__":
    print(json.dumps(exercise(), sort_keys=True))
