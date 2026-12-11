from __future__ import annotations

import pytest

from app.evaluation.statistics import (
    cohen_kappa,
    mcnemar_exact,
    paired_bootstrap_ci,
    wilson_interval,
)


def test_wilson_interval_matches_reference_values() -> None:
    # Reference values: QUALITY_BASELINE run16 supported-answer rate 58/90.
    low, high = wilson_interval(58, 90)
    assert low == pytest.approx(0.5415, abs=1e-4)
    assert high == pytest.approx(0.7356, abs=1e-4)
    # 10/10 refusals: the interval is far from [1, 1].
    low, high = wilson_interval(10, 10)
    assert low == pytest.approx(0.7225, abs=1e-4)
    assert high == 1.0
    assert wilson_interval(0, 0) == [0.0, 1.0]
    with pytest.raises(ValueError):
        wilson_interval(3, 2)


def test_mcnemar_exact_two_sided() -> None:
    assert mcnemar_exact(8, 2) == pytest.approx(0.109375)
    assert mcnemar_exact(2, 8) == pytest.approx(0.109375)
    assert mcnemar_exact(0, 4) == pytest.approx(0.125)
    assert mcnemar_exact(0, 0) == 1.0
    assert mcnemar_exact(5, 5) == 1.0
    with pytest.raises(ValueError):
        mcnemar_exact(-1, 2)


def test_cohen_kappa() -> None:
    assert cohen_kappa(["a", "b", "a", "b"], ["a", "b", "a", "b"]) == 1.0
    # Classic example: 20 items, po = 0.7, pe = 0.5 -> 0.4
    first = ["y"] * 10 + ["n"] * 10
    second = ["y"] * 7 + ["n"] * 3 + ["y"] * 3 + ["n"] * 7
    assert cohen_kappa(first, second) == pytest.approx(0.4)
    with pytest.raises(ValueError, match="undefined"):
        cohen_kappa(["x", "x"], ["x", "x"])
    with pytest.raises(ValueError):
        cohen_kappa(["a"], [])


def test_paired_bootstrap_is_reproducible_and_brackets_the_difference() -> None:
    a = [1.0, 0.0, 1.0, 0.0, 1.0, 0.0, 1.0, 0.0, 1.0, 0.0]
    b = [1.0, 1.0, 1.0, 0.0, 1.0, 1.0, 1.0, 0.0, 1.0, 1.0]
    first = paired_bootstrap_ci(a, b, iterations=2000)
    second = paired_bootstrap_ci(a, b, iterations=2000)
    assert first == second
    assert first["difference"] == pytest.approx(0.3)
    assert first["low"] <= 0.3 <= first["high"]
    assert first["low"] >= 0.0
    with pytest.raises(ValueError):
        paired_bootstrap_ci([1.0], [])


def test_mcnemar_exact_handles_large_discordant_counts() -> None:
    # float(2**n) overflowed from n = 1024 discordant pairs.
    assert mcnemar_exact(512, 512) == 1.0
    assert mcnemar_exact(5000, 5000) == 1.0
    # By hand: n = 10, smaller = 1: 2 * (C(10,0) + C(10,1)) / 2**10 = 22 / 1024.
    assert mcnemar_exact(1, 9) == 22 / 1024
    # Far tail: 2 * 2**-2000 is below the smallest float; it rounds to 0.0.
    assert mcnemar_exact(0, 2000) == 0.0
    # Large-n agreement with the normal approximation, z = 200 / sqrt(1000).
    import math

    z = 200 / math.sqrt(1000)
    normal = math.erfc(z / math.sqrt(2))
    assert 0.5 < mcnemar_exact(400, 600) / normal < 2.0
