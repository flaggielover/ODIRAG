# Metric specification: risk–coverage and AURC with tied scores

Metric id: `aurc-ties-expected-v2` (implementation `backend/app/evaluation/risk_coverage.py`).
Replaces the AURC in `scripts/eval/verifier_layers.py` used up to commit 906e7ad
(results file `results/verifier_layers_v1.json`, which is kept unchanged).

## Why it changed (review V7-05)

The v1 function sorted answers by score and broke ties by input row order. The
claim-level scores take few distinct values (0, 0.25·coverage, 0.5 + 0.5·coverage),
so ties are common, and the AURC depended on how the data file happened to be
ordered. Smallest example: scores `[1, 1]`, gold `[supported, unsupported]` gave
AURC 0.25; the same rows in reverse order gave 0.75.

## Definition

N answers, score `s_i`, gold `y_i` (true = supported). An answer is accepted when
its score is at least the threshold `t`.

1. **Tie groups.** Distinct scores `t_1 > t_2 > … > t_G`. Group `g` has `m_g`
   answers, `w_g` of them unsupported. `n_g = m_1 + … + m_g`, `W_g = w_1 + … + w_g`.
2. **Curve.** One point per threshold: coverage `c_g = n_g / N`, selective risk
   `r_g = W_g / n_g`. Deterministic; it does not depend on row order.
3. **AURC (primary).** The classical AURC is `(1/N) · Σ_{k=1..N} risk(k)`, where
   `risk(k)` is the unsupported share of the first `k` accepted answers. With
   ties, the order inside a group is not defined by the scores, so the metric is
   the expectation over a uniformly random order inside every group. If the
   `k`-th acceptance falls in group `g` (`n_{g-1} < k ≤ n_g`), the expected
   number of unsupported answers among the first `k` is
   `W_{g-1} + (k − n_{g-1}) · w_g / m_g`, and `k` is fixed, so

   `AURC = (1/N) · Σ_g Σ_{j=1..m_g} (W_{g-1} + j · w_g / m_g) / (n_{g-1} + j)`.

   This is exact (no sampling) and equals the classical AURC when there are no ties.
4. **AURC step (secondary).** `Σ_g (c_g − c_{g−1}) · r_g`, the area under the
   step function of the threshold curve. It is coarser than (3) and is reported
   for readers who integrate threshold curves directly.
5. **Optimal AURC.** The AURC of a perfect ranking (all supported answers first);
   `excess = AURC − optimal`.

## Tests

`backend/tests/unit/test_risk_coverage.py`: the 0.25/0.75 example gives 0.5 both
ways; any row permutation gives an identical report; the closed form equals the
average of the v1 definition over every arrangement of a tie group; without ties
it equals the classical AURC; bounds, step integral and empty input.

## Comparability with v1

`results/verifier_layers_v1.json` keeps the v1 values. `results/verifier_layers_v2.json`
reports `aurc` with this definition and, labelled `aurc_v1_row_order`, the old
definition on the same rows, so the effect of the change is visible. Values from
the two definitions must not be compared as if they measured the same thing.
