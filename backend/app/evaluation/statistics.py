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
    "cluster_bootstrap_ci",
    "cluster_robust_mean_ci",
    "cohen_h",
    "cohen_kappa",
    "cohens_dz",
    "design_effect",
    "discordant_odds_ratio",
    "intraclass_correlation",
    "mcnemar_exact",
    "paired_bootstrap_ci",
    "wilson_interval",
]

Z_95 = 1.959963984540054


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
    # Integer true division: exact operands, one correctly rounded result.
    # float(2**n) overflowed from n = 1024 discordant pairs.
    tail = sum(math.comb(discordant, k) for k in range(smaller + 1)) / 2**discordant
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
        # Both annotators used one and the same label for every item: kappa is
        # 0/0. Reporting 1.0 (the previous convention) would claim perfect
        # chance-corrected agreement on a set with no variability.
        raise ValueError("kappa is undefined when both annotators use a single label")
    return (observed - expected) / (1 - expected)


# --------------------------------------------------------------------------- #
# Clustered data (Phase 1.5). Questions generated from one template, about one
# document or as variants of one question are not independent; treating them
# as independent understates uncertainty (audit D-01/D-06).
# --------------------------------------------------------------------------- #
def _groups(values: Sequence[float], clusters: Sequence[Hashable]) -> list[list[float]]:
    if len(values) != len(clusters):
        raise ValueError("values and clusters must align")
    grouped: dict[Hashable, list[float]] = {}
    for value, cluster in zip(values, clusters, strict=True):
        grouped.setdefault(cluster, []).append(float(value))
    # Insertion order of first appearance: deterministic for a given input order.
    return list(grouped.values())


def cluster_bootstrap_ci(
    a: Sequence[float],
    b: Sequence[float],
    clusters: Sequence[Hashable],
    *,
    iterations: int = 10_000,
    confidence: float = 0.95,
    seed: int = 20261211,
) -> dict[str, float]:
    """Bootstrap CI of mean(b) - mean(a), resampling whole clusters.

    With every cluster of size one this draws exactly the same indices as
    :func:`paired_bootstrap_ci` for the same seed, so the two agree.
    """

    if len(a) != len(b):
        raise ValueError("paired samples must have equal length")
    differences = [y - x for x, y in zip(a, b, strict=True)]
    groups = _groups(differences, clusters)
    if not groups:
        return {"difference": 0.0, "low": 0.0, "high": 0.0, "iterations": 0, "clusters": 0}
    sums = [sum(group) for group in groups]
    sizes = [len(group) for group in groups]
    rng = random.Random(seed)
    count = len(groups)
    observed = sum(sums) / sum(sizes)
    deltas = []
    for _ in range(iterations):
        indices = [rng.randrange(count) for _ in range(count)]
        deltas.append(sum(sums[i] for i in indices) / sum(sizes[i] for i in indices))
    deltas.sort()
    alpha = (1 - confidence) / 2
    return {
        "difference": observed,
        "low": deltas[math.floor(alpha * (iterations - 1))],
        "high": deltas[math.ceil((1 - alpha) * (iterations - 1))],
        "iterations": iterations,
        "clusters": count,
    }


def intraclass_correlation(values: Sequence[float], clusters: Sequence[Hashable]) -> float | None:
    """ICC(1) from one-way ANOVA, unequal cluster sizes (n0 adjustment).

    ``None`` when undefined (fewer than two clusters, or no within-cluster
    degrees of freedom, or zero total variance). Can be negative.
    """

    groups = _groups(values, clusters)
    total = sum(len(group) for group in groups)
    count = len(groups)
    if count < 2 or total - count < 1:
        return None
    grand = sum(sum(group) for group in groups) / total
    between = sum(len(g) * (sum(g) / len(g) - grand) ** 2 for g in groups) / (count - 1)
    within = sum((value - sum(g) / len(g)) ** 2 for g in groups for value in g) / (total - count)
    n0 = (total - sum(len(g) ** 2 for g in groups) / total) / (count - 1)
    denominator = between + (n0 - 1) * within
    if denominator == 0:
        return None
    return (between - within) / denominator


def design_effect(values: Sequence[float], clusters: Sequence[Hashable]) -> dict[str, float | None]:
    """Kish design effect 1 + (m - 1) * ICC and the effective sample size."""

    groups = _groups(values, clusters)
    total = sum(len(group) for group in groups)
    icc = intraclass_correlation(values, clusters)
    if icc is None or not groups:
        return {"icc": icc, "mean_cluster_size": None, "design_effect": None, "effective_n": None}
    mean_size = total / len(groups)
    deff = max(1.0, 1 + (mean_size - 1) * icc)
    return {
        "icc": icc,
        "mean_cluster_size": mean_size,
        "design_effect": deff,
        "effective_n": total / deff,
    }


def cluster_robust_mean_ci(
    values: Sequence[float], clusters: Sequence[Hashable], z: float = Z_95
) -> dict[str, float | int | None]:
    """Mean with a cluster-robust (CR1) standard error and normal-approximation CI.

    Approximate with few clusters (report ``clusters`` and prefer the cluster
    bootstrap below ~30 clusters).
    """

    groups = _groups(values, clusters)
    total = sum(len(group) for group in groups)
    count = len(groups)
    if total == 0:
        return {"mean": None, "se": None, "low": None, "high": None, "clusters": 0}
    grand = sum(sum(group) for group in groups) / total
    if count < 2:
        return {"mean": grand, "se": None, "low": None, "high": None, "clusters": count}
    score = sum(sum(value - grand for value in group) ** 2 for group in groups)
    se = math.sqrt(count / (count - 1) * score) / total
    return {
        "mean": grand,
        "se": se,
        "low": grand - z * se,
        "high": grand + z * se,
        "clusters": count,
    }


# --------------------------------------------------------------------------- #
# Effect sizes for paired comparisons
# --------------------------------------------------------------------------- #
def cohen_h(p_baseline: float, p_candidate: float) -> float:
    """Cohen's h for two proportions: 2*asin(sqrt(p2)) - 2*asin(sqrt(p1))."""

    for value in (p_baseline, p_candidate):
        if not 0.0 <= value <= 1.0:
            raise ValueError("proportions must be in [0, 1]")
    return 2 * math.asin(math.sqrt(p_candidate)) - 2 * math.asin(math.sqrt(p_baseline))


def discordant_odds_ratio(
    only_baseline: int, only_candidate: int, z: float = Z_95
) -> dict[str, float]:
    """Conditional (McNemar) odds ratio only_candidate / only_baseline with a log-Wald CI.

    A 0.5 continuity correction is applied to both counts when either is zero;
    ``corrected`` reports it.
    """

    if only_baseline < 0 or only_candidate < 0:
        raise ValueError("counts must be non-negative")
    corrected = only_baseline == 0 or only_candidate == 0
    left = only_baseline + (0.5 if corrected else 0.0)
    right = only_candidate + (0.5 if corrected else 0.0)
    ratio = right / left
    spread = z * math.sqrt(1 / left + 1 / right)
    return {
        "odds_ratio": ratio,
        "low": math.exp(math.log(ratio) - spread),
        "high": math.exp(math.log(ratio) + spread),
        "corrected": float(corrected),
    }


def cohens_dz(a: Sequence[float], b: Sequence[float]) -> float | None:
    """Standardised mean of paired differences (b - a): mean(d) / sd(d), sd with n - 1.

    ``None`` for fewer than two pairs or zero variance of the differences.
    """

    if len(a) != len(b):
        raise ValueError("paired samples must have equal length")
    differences = [y - x for x, y in zip(a, b, strict=True)]
    if len(differences) < 2:
        return None
    average = sum(differences) / len(differences)
    variance = sum((d - average) ** 2 for d in differences) / (len(differences) - 1)
    if variance == 0:
        return None
    return average / math.sqrt(variance)
