"""Risk-coverage curves and AURC that do not depend on row order.

Specification: docs/research/phase3/METRIC_SPEC_AURC.md (metric id
``aurc-ties-expected-v2``). Summary, for N answers with scores s_i and gold
labels y_i (True = the answer is supported):

* answers are accepted in decreasing score order; answers with equal scores
  form one group and are accepted together at that threshold;
* ``curve`` - one point per distinct score t: coverage = |{s_i >= t}| / N and
  selective risk = unsupported share of the accepted set;
* ``aurc`` - the expected value, over a uniformly random order within every
  tie group, of the mean selective risk after each single acceptance
  (1/N) * sum_k risk(k). For an accepted prefix of k answers that ends
  inside tie group g (n_before answers before g, w_before of them wrong,
  group size m_g with w_g wrong) the expected number of wrong answers is
  w_before + (k - n_before) * w_g / m_g, so the expectation is exact and is
  computed without sampling. Without ties it equals the classical AURC;
* ``aurc_step`` - the threshold-grouped integral sum_g (c_g - c_{g-1}) * r_g,
  the area under the curve's step function;
* ``optimal_aurc`` - the AURC of a perfect ranking (all supported answers
  first), the lower bound; ``excess_aurc`` = aurc - optimal_aurc.

The v1 function ranked tied answers in input order, so its AURC could change
with row order (scores [1, 1], gold [True, False] gave 0.25, the reverse 0.75;
the expectation is 0.5). :func:`row_order_aurc` reproduces that historical
definition for comparison with frozen v1 results only.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

METRIC_ID = "aurc-ties-expected-v2"


def _groups(scores: Sequence[float], gold: Sequence[bool]) -> list[tuple[float, int, int]]:
    """(score, size, wrong) per distinct score, in decreasing score order."""

    counts: dict[float, list[int]] = {}
    for score, supported in zip(scores, gold, strict=True):
        bucket = counts.setdefault(float(score), [0, 0])
        bucket[0] += 1
        bucket[1] += 0 if supported else 1
    return [(score, size, wrong) for score, (size, wrong) in sorted(counts.items(), reverse=True)]


def _optimal(gold: Sequence[bool]) -> float:
    total, wrong, risks = len(gold), 0, 0.0
    for rank, supported in enumerate(sorted(gold, reverse=True), 1):
        wrong += 0 if supported else 1
        risks += wrong / rank
    return risks / total


def expected_aurc(scores: Sequence[float], gold: Sequence[bool]) -> float | None:
    if not scores:
        return None
    total, accepted, wrong_before, area = len(scores), 0, 0, 0.0
    for _, size, wrong in _groups(scores, gold):
        for step in range(1, size + 1):
            area += (wrong_before + step * wrong / size) / (accepted + step)
        accepted += size
        wrong_before += wrong
    return area / total


def risk_coverage(scores: Sequence[float], gold: Sequence[bool]) -> dict[str, Any]:
    if len(scores) != len(gold):
        raise ValueError("scores and gold differ in length")
    if not scores:
        return {
            "metric": METRIC_ID,
            "aurc": None,
            "aurc_step": None,
            "optimal_aurc": None,
            "excess_aurc": None,
            "tied_answers": 0,
            "curve": [],
        }
    total = len(scores)
    curve: list[dict[str, float]] = []
    accepted = wrong_total = 0
    step_area, previous_coverage = 0.0, 0.0
    tied = 0
    for score, size, wrong in _groups(scores, gold):
        accepted += size
        wrong_total += wrong
        tied += size if size > 1 else 0
        coverage = accepted / total
        risk = wrong_total / accepted
        step_area += (coverage - previous_coverage) * risk
        previous_coverage = coverage
        curve.append(
            {"threshold": round(score, 4), "coverage": round(coverage, 4), "risk": round(risk, 4)}
        )
    aurc = expected_aurc(scores, gold)
    best = _optimal(gold)
    assert aurc is not None
    return {
        "metric": METRIC_ID,
        "aurc": round(aurc, 4),
        "aurc_step": round(step_area, 4),
        "optimal_aurc": round(best, 4),
        "excess_aurc": round(aurc - best, 4),
        "tied_answers": tied,
        "curve": curve,
    }


def row_order_aurc(scores: Sequence[float], gold: Sequence[bool]) -> float | None:
    """The historical v1 definition: ties ranked in input order (order-dependent)."""

    if not scores:
        return None
    order = sorted(range(len(scores)), key=lambda index: -scores[index])
    wrong, area = 0, 0.0
    for rank, index in enumerate(order, 1):
        wrong += 0 if gold[index] else 1
        area += wrong / rank
    return area / len(order)
