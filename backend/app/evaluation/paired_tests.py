"""Paired comparisons of two verifiers on the same items, item- and passage-level.

Items generated from one passage are not independent, so every comparison is
also reported with the passage as the unit:

* :func:`passage_differences` - per passage, the mean correctness of B minus
  that of A;
* :func:`sign_flip_test` - two-sided permutation test of the mean passage
  difference: under H0 each passage's difference is symmetric around 0, so
  its sign is flipped at random. Exact enumeration up to ``exact_limit``
  non-zero passages, otherwise a seeded Monte Carlo estimate with the
  (k + 1) / (n + 1) correction.
"""

from __future__ import annotations

import random
from collections.abc import Hashable, Sequence
from itertools import product
from typing import Any


def passage_differences(
    correct_a: Sequence[bool], correct_b: Sequence[bool], clusters: Sequence[Hashable]
) -> list[float]:
    sums: dict[Hashable, list[float]] = {}
    for a, b, cluster in zip(correct_a, correct_b, clusters, strict=True):
        bucket = sums.setdefault(cluster, [0.0, 0.0])
        bucket[0] += float(b) - float(a)
        bucket[1] += 1
    return [total / count for total, count in sums.values()]


def sign_flip_test(
    differences: Sequence[float],
    *,
    exact_limit: int = 20,
    samples: int = 100_000,
    seed: int = 20261211,
) -> dict[str, Any]:
    nonzero = [value for value in differences if abs(value) > 1e-12]
    observed = abs(sum(differences)) / len(differences) if differences else 0.0
    if not nonzero:
        return {"passages": len(differences), "nonzero": 0, "p_value": 1.0, "method": "exact"}
    scale = len(differences)
    if len(nonzero) <= exact_limit:
        extreme = total = 0
        for signs in product((1, -1), repeat=len(nonzero)):
            statistic = abs(sum(s * v for s, v in zip(signs, nonzero, strict=True))) / scale
            extreme += statistic >= observed - 1e-12
            total += 1
        p_value, method = extreme / total, "exact"
    else:
        rng = random.Random(seed)
        extreme = 0
        for _ in range(samples):
            statistic = abs(sum(v if rng.random() < 0.5 else -v for v in nonzero)) / scale
            extreme += statistic >= observed - 1e-12
        p_value, method = (extreme + 1) / (samples + 1), f"monte_carlo({samples},seed={seed})"
    return {
        "passages": len(differences),
        "nonzero": len(nonzero),
        "mean_difference": round(sum(differences) / len(differences), 4),
        "p_value": p_value,
        "method": method,
    }
