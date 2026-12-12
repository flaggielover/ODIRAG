"""AURC with ties (V7-05): order invariance, closed forms and the legacy definition."""

from __future__ import annotations

import random

import pytest

from app.evaluation.paired_tests import passage_differences, sign_flip_test
from app.evaluation.risk_coverage import expected_aurc, risk_coverage, row_order_aurc


def test_reviewer_example_is_order_independent() -> None:
    assert row_order_aurc([1.0, 1.0], [True, False]) == pytest.approx(0.25)
    assert row_order_aurc([1.0, 1.0], [False, True]) == pytest.approx(0.75)
    assert risk_coverage([1.0, 1.0], [True, False])["aurc"] == 0.5
    assert risk_coverage([1.0, 1.0], [False, True])["aurc"] == 0.5


def test_any_permutation_of_rows_gives_the_same_report() -> None:
    rng = random.Random(7)
    scores = [rng.choice([0.0, 0.25, 0.5, 1.0]) for _ in range(40)]
    gold = [rng.random() < 0.6 for _ in range(40)]
    reference = risk_coverage(scores, gold)
    for _ in range(20):
        order = list(range(40))
        rng.shuffle(order)
        assert risk_coverage([scores[i] for i in order], [gold[i] for i in order]) == reference


def test_expectation_matches_the_average_over_all_tie_orders() -> None:
    scores = [0.9, 0.5, 0.5, 0.5, 0.1]
    gold = [True, True, False, False, True]
    # Average of row_order_aurc over every arrangement of the tied middle group.
    import itertools

    middle = [(0.5, True), (0.5, False), (0.5, False)]
    values = []
    for arrangement in itertools.permutations(middle):
        rows = [(0.9, True), *arrangement, (0.1, True)]
        value = row_order_aurc([s for s, _ in rows], [g for _, g in rows])
        assert value is not None
        values.append(value)
    assert expected_aurc(scores, gold) == pytest.approx(sum(values) / len(values))


def test_without_ties_it_equals_the_classical_aurc() -> None:
    scores = [0.9, 0.8, 0.7, 0.6]
    gold = [True, False, True, False]
    assert risk_coverage(scores, gold)["aurc"] == pytest.approx(
        round(row_order_aurc(scores, gold) or 0.0, 4)
    )
    assert risk_coverage(scores, gold)["tied_answers"] == 0


def test_bounds_step_integral_and_empty_input() -> None:
    report = risk_coverage([1.0, 1.0, 0.0], [True, True, False])
    assert report["aurc"] == report["optimal_aurc"] == 0.1111
    assert report["excess_aurc"] == 0
    assert report["aurc_step"] == pytest.approx(1 / 3 * (1 / 3), abs=1e-4)
    assert report["curve"][0] == {"threshold": 1.0, "coverage": 0.6667, "risk": 0.0}
    assert risk_coverage([], [])["aurc"] is None
    with pytest.raises(ValueError):
        risk_coverage([1.0], [])


def test_sign_flip_exact_and_passage_level() -> None:
    diffs = passage_differences([False, False, True, False], [True, True, True, True], [1, 1, 2, 3])
    assert sorted(diffs) == [0.0, 1.0, 1.0]
    result = sign_flip_test([1.0] * 15)
    assert result["method"] == "exact" and result["p_value"] == pytest.approx(2 / 2**15)
    assert sign_flip_test([0.0, 0.0])["p_value"] == 1.0
    many = sign_flip_test([1.0] * 30, samples=2000)
    assert many["method"].startswith("monte_carlo") and many["p_value"] < 0.01
