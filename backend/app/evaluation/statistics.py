"""Small-sample statistics for evaluation reporting.

Pure-Python, dependency-free implementations so every reported interval and
p-value can be reproduced from the per-question records.
"""

from __future__ import annotations

import math
import random
from collections import Counter
from collections.abc import Callable, Hashable, Sequence

__all__ = [
    "cohen_kappa",
    "mcnemar_exact",
    "paired_bootstrap_ci",
    "wilson_interval",
]


def wilson_interval(successes: int, total: int, z: float = 1.959963984540054) -> list[float]:
    """Wilson score interval for a binomial proportion (95% by default).

    Returns ``[0.0, 1.0]`` for ``total == 0`` (no information).
    """

    if total < 0 or not 0 <= successes <= max(total, 0):
        raise ValueError("require 0 <= successes <= total")
    if total == 0:
        return [0.0, 1.0]
    proportion = successes / total
    denominator = 1 + z * z / total
    centre = (proportion + z * z / (2 * total)) / denominator
    margin = z * math.sqrt(proportion * (1 - proportion) / total + z * z / (4 * total**2))
    margin /= denominator
    # Clamp floating-point drift at the boundaries (e.g. 10/10 -> upper 1.0).
    low = 0.0 if successes == 0 else max(0.0, centre - margin)
    high = 1.0 if successes == total else min(1.0, centre + margin)
    return [low, high]


def mcnemar_exact(only_a: int, only_b: int) -> float:
    """Two-sided exact McNemar test on discordant pair counts.

    ``only_a``: items where system A is correct and B is not; ``only_b`` the
    reverse. Under H0 each discordant pair is a fair coin flip.
    """

    if only_a < 0 or only_b < 0:
        raise ValueError("counts must be non-negative")
    discordant = only_a + only_b
    if discordant == 0:
        return 1.0
    smaller = min(only_a, only_b)
    tail = sum(math.comb(discordant, k) for k in range(smaller + 1)) / float(2**discordant)
    return float(min(1.0, 2 * tail))


def paired_bootstrap_ci(
    a: Sequence[float],
    b: Sequence[float],
    *,
    statistic: Callable[[Sequence[float]], float] | None = None,
    iterations: int = 10_000,
    confidence: float = 0.95,
    seed: int = 20261211,
) -> dict[str, float]:
    """Bootstrap CI of ``statistic(b) - statistic(a)`` resampling paired items.

    ``a`` and ``b`` are per-item scores of two systems on the same items.
    The seed is fixed so reports are reproducible.
    """

    if len(a) != len(b):
        raise ValueError("paired samples must have equal length")
    if not a:
        return {"difference": 0.0, "low": 0.0, "high": 0.0, "iterations": 0}
    stat = statistic or (lambda values: sum(values) / len(values))
    rng = random.Random(seed)
    n = len(a)
    observed = stat(b) - stat(a)
    deltas = []
    for _ in range(iterations):
        indices = [rng.randrange(n) for _ in range(n)]
        deltas.append(stat([b[i] for i in indices]) - stat([a[i] for i in indices]))
    deltas.sort()
    alpha = (1 - confidence) / 2
    low = deltas[math.floor(alpha * (iterations - 1))]
    high = deltas[math.ceil((1 - alpha) * (iterations - 1))]
    return {"difference": observed, "low": low, "high": high, "iterations": iterations}


def cohen_kappa(first: Sequence[Hashable], second: Sequence[Hashable]) -> float:
    """Cohen's kappa for two annotators labelling the same items."""

    if len(first) != len(second):
        raise ValueError("annotations must align")
    if not first:
        raise ValueError("no annotations")
    n = len(first)
    observed = sum(1 for left, right in zip(first, second, strict=True) if left == right) / n
    first_counts = Counter(first)
    second_counts = Counter(second)
    expected = sum(first_counts[label] * second_counts[label] for label in first_counts) / n**2
    if expected == 1.0:
        return 1.0
    return (observed - expected) / (1 - expected)
