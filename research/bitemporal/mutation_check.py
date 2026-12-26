"""Replay #76's frozen development probes with RP-4. No private inputs."""

import json
from collections import Counter
from dataclasses import replace
from unittest.mock import patch

import test_differential as cases
from certificate import verify
from incremental import Indexed
from replay import export


def audit(case):
    original = cases.advance
    indexed = None
    counts = Counter()

    def checked(panel, changes):
        nonlocal indexed
        if not panel.log.events:
            indexed = Indexed(tuple(p.query for p in panel.proofs))
        assert indexed is not None and indexed.log == panel.log
        current, cost = original(panel, changes)
        indexed.update(*changes)
        assert current.proofs == indexed.proofs
        for proof in indexed.proofs:
            context = current.log, proof.query, proof.cutoff
            assert verify(export(proof), *context)
            counts["verified"] += 1
            if proof.steps:
                corrupt = replace(proof, steps=proof.steps[:-1])
                counts["dropped_step"] += 1
            else:
                corrupt = replace(proof, status="support")
                counts["invented_support"] += 1
            assert not verify(export(corrupt), *context)
        return current, cost

    with patch.object(cases, "advance", checked):
        case()
    return counts


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run with assertions enabled")
    for scenario, expected in (
        (cases.test_exhaustive_two_slots_two_batches, (15552, 15552, 0)),
        (cases.test_seeded_history_replay, (1000, 979, 21)),
        (cases.test_official_text_probes, (4, 3, 1)),
    ):
        result = audit(scenario)
        assert (
            result["verified"],
            result["dropped_step"],
            result["invented_support"],
        ) == expected
        print(json.dumps({scenario.__name__: result}, sort_keys=True))
