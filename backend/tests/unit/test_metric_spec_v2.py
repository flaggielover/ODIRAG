"""Metric spec 2: independently verifiable values.

Expected numbers are derived by hand in the comments (or from a defining
property), not by calling the implementation under test.
"""

from __future__ import annotations

import math

import pytest

from app.evaluation.metric_spec import (
    METRIC_SPEC_VERSION,
    Level,
    QuestionRecord,
    RankedList,
    aggregate,
    evaluate_question,
    evidence_coverage_at_k,
    full_evidence_at_k,
    hit_at_k,
    ndcg_at_k,
    precision_at_k,
    recall_at_k,
    reciprocal_rank,
    refusal_confusion,
)
from app.evaluation.metrics import EvaluationSample, evaluate_sample
from app.evaluation.statistics import (
    cluster_bootstrap_ci,
    cluster_robust_mean_ci,
    cohen_h,
    cohens_dz,
    design_effect,
    discordant_odds_ratio,
    intraclass_correlation,
    paired_bootstrap_ci,
    wilson_interval,
)

REL = frozenset({"a", "c"})


def test_recall_precision_hit_by_hand() -> None:
    ranked = RankedList("final", ("a", "b", "c", "d"))
    # top-1 {a}: recall 1/2, precision 1/1
    assert recall_at_k(ranked, REL, 1) == 0.5
    assert precision_at_k(ranked, REL, 1) == 1.0
    # top-3 {a,b,c}: recall 2/2, precision 2/3
    assert recall_at_k(ranked, REL, 3) == 1.0
    assert precision_at_k(ranked, REL, 3) == pytest.approx(2 / 3)
    # Only 4 returned, no depth limit: P@10 = 2/10 (empty slots are misses).
    assert precision_at_k(ranked, REL, 10) == pytest.approx(0.2)
    assert hit_at_k(RankedList("final", ("b", "d")), REL, 2) == 0.0


def test_duplicates_are_removed_before_ranking() -> None:
    # Unique order: a, b, c. Without de-duplication top-3 would be {a, a, b}.
    ranked = RankedList("final", ("a", "a", "b", "c"))
    assert recall_at_k(ranked, REL, 3) == 1.0
    assert reciprocal_rank(RankedList("final", ("b", "b", "a")), REL) == 0.5


def test_ndcg_by_hand() -> None:
    # Ranked a, b, c with relevant {a, c}:
    # DCG = 1/log2(2) + 1/log2(4) = 1 + 0.5 = 1.5
    # IDCG = 1/log2(2) + 1/log2(3) = 1 + 0.6309297535714575 = 1.6309297535714575
    value = ndcg_at_k(RankedList("final", ("a", "b", "c")), REL, 3)
    assert value == pytest.approx(1.5 / 1.6309297535714575)
    assert ndcg_at_k(RankedList("final", ("a", "c")), REL, 2) == pytest.approx(1.0)
    assert ndcg_at_k(RankedList("final", ("x",)), REL, 5) == 0.0


def test_reciprocal_rank_edge_cases() -> None:
    assert reciprocal_rank(RankedList("final", ()), REL) == 0.0  # empty result: measured 0
    assert reciprocal_rank(RankedList("final", ("a",)), frozenset()) is None  # unlabeled


def test_k_beyond_configured_depth_is_not_measurable() -> None:
    final = RankedList("final", ("x1", "x2", "x3", "x4", "x5"), depth_limit=5)
    assert recall_at_k(final, frozenset({"r"}), 5) == 0.0
    assert recall_at_k(final, frozenset({"r"}), 10) is None
    assert ndcg_at_k(final, frozenset({"r"}), 10) is None


def test_v1_recall_at_10_on_truncated_list_equals_recall_at_5() -> None:
    """Documents the spec-1 defect fixed by spec 2.

    The gold chunk is at fused rank 7, but only the final 5 reach the metric:
    spec 1 reports recall@10 = 0 (= recall@5); spec 2 reports it as not
    measurable on the final stage and measures it on the fusion stage.
    """

    final_ids = ("x1", "x2", "x3", "x4", "x5")
    v1 = evaluate_sample(
        EvaluationSample(retrieved_ids=final_ids, relevant_ids=frozenset({"gold"}))
    )
    assert v1.recall_at_10 == v1.recall_at_5 == 0.0
    record = QuestionRecord(
        question_id="q",
        should_refuse=False,
        refused=False,
        relevant={Level.CHUNK: frozenset({"gold"})},
        stages={
            "final": {Level.CHUNK: RankedList("final", final_ids, depth_limit=5)},
            "fusion": {
                Level.CHUNK: RankedList("fusion", (*final_ids, "x6", "gold", "x8"), depth_limit=20)
            },
        },
    )
    values = evaluate_question(record)
    assert values["values"]["final.chunk.recall@10"] is None
    assert values["undefined"]["final.chunk.recall@10"] == "k_beyond_stage_depth"
    assert values["values"]["fusion.chunk.recall@10"] == 1.0
    assert values["values"]["fusion.chunk.recall@5"] == 0.0


def test_levels_never_fall_back_to_each_other() -> None:
    # Only document labels: chunk metrics are undefined, not document values.
    record = QuestionRecord(
        question_id="q",
        should_refuse=False,
        refused=False,
        relevant={Level.DOCUMENT: frozenset({"d1"})},
        stages={
            "final": {
                Level.DOCUMENT: RankedList("final", ("d1",)),
                Level.CHUNK: RankedList("final", ("c9",)),
            }
        },
    )
    result = evaluate_question(record, ks=(1,))
    assert result["values"]["final.document.recall@1"] == 1.0
    assert result["values"]["final.chunk.recall@1"] is None
    assert result["undefined"]["final.chunk.recall@1"] == "unlabeled"


def test_multi_evidence_coverage() -> None:
    # Two required pieces; the second accepts either c2 or c3.
    groups = (frozenset({"c1"}), frozenset({"c2", "c3"}))
    ranked = RankedList("final", ("c3", "x", "y"))
    assert evidence_coverage_at_k(ranked, groups, 3) == 0.5
    assert full_evidence_at_k(ranked, groups, 3) == 0.0
    ranked = RankedList("final", ("c3", "c1"))
    assert full_evidence_at_k(ranked, groups, 2) == 1.0


def test_sample_rules_unanswerable_failed_and_wrong_refusal() -> None:
    unanswerable = evaluate_question(QuestionRecord("u", should_refuse=True, refused=True), ks=(5,))
    assert unanswerable["undefined"]["citation.chunk.recall"] == "unanswerable"
    failed = evaluate_question(
        QuestionRecord(
            "f",
            should_refuse=False,
            refused=False,
            evaluation_failed=True,
            relevant={Level.CHUNK: frozenset({"c"})},
            stages={"final": {Level.CHUNK: RankedList("final", ("c",))}},
        ),
        ks=(5,),
    )
    assert failed["values"]["final.chunk.recall@5"] is None
    assert failed["undefined"]["final.chunk.recall@5"] == "evaluation_failed"
    wrong_refusal = evaluate_question(
        QuestionRecord(
            "w",
            should_refuse=False,
            refused=True,
            relevant={Level.CHUNK: frozenset({"c"})},
            cited={Level.CHUNK: frozenset()},
        ),
        ks=(5,),
    )
    assert wrong_refusal["values"]["citation.chunk.recall"] == 0.0
    assert wrong_refusal["values"]["citation.chunk.precision"] is None


def test_answer_point_coverage_is_diagnostic_only() -> None:
    record = QuestionRecord(
        "q",
        should_refuse=False,
        refused=False,
        expected_answer_points=frozenset({"p1", "p2"}),
        covered_answer_points=frozenset({"p1"}),
    )
    summary = aggregate([evaluate_question(record, ks=(1,))])
    entry = summary["metrics"]["diagnostic.answer_point_substring_coverage"]
    assert entry["mean"] == 0.5
    assert entry["diagnostic_only"] is True
    assert summary["metric_spec_version"] == METRIC_SPEC_VERSION


def test_aggregate_reports_denominators_and_reasons() -> None:
    labelled = QuestionRecord(
        "a",
        should_refuse=False,
        refused=False,
        relevant={Level.CHUNK: frozenset({"c"})},
        stages={"final": {Level.CHUNK: RankedList("final", ("c",))}},
    )
    unlabeled = QuestionRecord(
        "b",
        should_refuse=False,
        refused=False,
        stages={"final": {Level.CHUNK: RankedList("final", ("c",))}},
    )
    refuse = QuestionRecord("c", should_refuse=True, refused=True)
    summary = aggregate([evaluate_question(r, ks=(1,)) for r in (labelled, unlabeled, refuse)])
    entry = summary["metrics"]["final.chunk.recall@1"]
    # The unlabeled and the unanswerable question are excluded and counted.
    assert entry == {
        "mean": 1.0,
        "n": 1,
        "undefined": {"unlabeled": 1},
        "diagnostic_only": False,
    }


def test_refusal_confusion_by_hand() -> None:
    records = [
        QuestionRecord("1", should_refuse=True, refused=True),  # TP
        QuestionRecord("2", should_refuse=True, refused=False),  # FN
        QuestionRecord("3", should_refuse=False, refused=True),  # FP
        QuestionRecord("4", should_refuse=False, refused=False),  # TN
        QuestionRecord("5", should_refuse=False, refused=False),  # TN
        QuestionRecord("6", should_refuse=True, refused=True, evaluation_failed=True),
    ]
    matrix = refusal_confusion(records)
    assert (matrix["true_refusal"], matrix["missed_refusal"]) == (1, 1)
    assert (matrix["false_refusal"], matrix["answered_answerable"]) == (1, 2)
    assert matrix["n"] == 5 and matrix["excluded_evaluation_failed"] == 1
    assert matrix["refusal_recall"] == 0.5
    assert matrix["false_refusal_rate"] == pytest.approx(1 / 3)
    assert matrix["accuracy"] == pytest.approx(3 / 5)


# --------------------------------------------------------------------------- #
# Statistics
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(("successes", "total"), [(0, 10), (3, 10), (81, 263), (10, 10)])
def test_wilson_bounds_solve_the_score_equation(successes: int, total: int) -> None:
    """Defining property: each bound p satisfies (p_hat - p)^2 = z^2 p (1 - p) / n."""

    z = 1.959963984540054
    p_hat = successes / total
    for bound in wilson_interval(successes, total):
        if bound in (0.0, 1.0) and bound == p_hat:
            continue
        assert (p_hat - bound) ** 2 == pytest.approx(z * z * bound * (1 - bound) / total)


def test_icc_by_hand() -> None:
    # Clusters g1=[1,1], g2=[0,0], g3=[1,0]; N=6, J=3, grand mean 0.5.
    # MSB = (2*0.25 + 2*0.25 + 2*0) / 2 = 0.5
    # MSW = (0 + 0 + 0.25 + 0.25) / 3 = 1/6
    # n0 = (6 - 12/6) / 2 = 2  ->  ICC = (0.5 - 1/6) / (0.5 + 1/6) = 0.5
    values = [1, 1, 0, 0, 1, 0]
    clusters = ["g1", "g1", "g2", "g2", "g3", "g3"]
    assert intraclass_correlation(values, clusters) == pytest.approx(0.5)
    effect = design_effect(values, clusters)
    # deff = 1 + (2 - 1) * 0.5 = 1.5; effective n = 6 / 1.5 = 4
    assert effect["design_effect"] == pytest.approx(1.5)
    assert effect["effective_n"] == pytest.approx(4.0)


def test_cluster_robust_se_by_hand() -> None:
    # values 1,1 | 0,0; mean 0.5; cluster score sums +1 and -1.
    # SE = sqrt(J/(J-1) * (1 + 1)) / N = sqrt(2 * 2) / 4 = 0.5
    # (the naive i.i.d. SE would be sqrt(0.25 / 4) = 0.25).
    result = cluster_robust_mean_ci([1, 1, 0, 0], ["a", "a", "b", "b"])
    assert result["mean"] == 0.5
    assert result["se"] == pytest.approx(0.5)


def test_cluster_bootstrap_equals_paired_bootstrap_for_singleton_clusters() -> None:
    a = [0, 1, 0, 1, 1, 0, 0, 1]
    b = [1, 1, 0, 1, 1, 1, 0, 1]
    paired = paired_bootstrap_ci(a, b, iterations=500)
    clustered = cluster_bootstrap_ci(a, b, list(range(len(a))), iterations=500)
    assert clustered["difference"] == pytest.approx(paired["difference"])
    assert clustered["low"] == pytest.approx(paired["low"])
    assert clustered["high"] == pytest.approx(paired["high"])


def test_duplicated_items_do_not_narrow_the_cluster_bootstrap() -> None:
    """Each item duplicated inside its own cluster carries no new information."""

    a = [0, 1, 0, 1, 1, 0, 0, 1]
    b = [1, 1, 0, 1, 1, 1, 0, 1]
    base = cluster_bootstrap_ci(a, b, list(range(len(a))), iterations=500)
    doubled = cluster_bootstrap_ci(
        [x for x in a for _ in (0, 1)],
        [y for y in b for _ in (0, 1)],
        [i for i in range(len(a)) for _ in (0, 1)],
        iterations=500,
    )
    assert (doubled["low"], doubled["high"]) == pytest.approx((base["low"], base["high"]))
    naive = paired_bootstrap_ci(
        [x for x in a for _ in (0, 1)], [y for y in b for _ in (0, 1)], iterations=500
    )
    assert naive["high"] - naive["low"] < base["high"] - base["low"]


def test_effect_sizes_by_hand() -> None:
    # h = 2 asin(sqrt(0.5)) - 2 asin(sqrt(0.2)) = 1.5707963 - 0.9272952 = 0.6435011
    assert cohen_h(0.2, 0.5) == pytest.approx(0.6435011, abs=1e-7)
    assert cohen_h(0.5, 0.5) == 0.0
    # OR = 8 / 2 = 4; log-CI half-width = 1.959964 * sqrt(1/2 + 1/8)
    #                                   = 1.959964 * 0.7905694 = 1.549488
    ratio = discordant_odds_ratio(2, 8)
    assert ratio["odds_ratio"] == 4.0
    assert ratio["low"] == pytest.approx(4 * math.exp(-1.549488), rel=1e-5)
    assert ratio["high"] == pytest.approx(4 * math.exp(1.549488), rel=1e-5)
    assert discordant_odds_ratio(0, 3)["corrected"] == 1.0
    # d = 1,0,1,1: mean 0.75, sample variance ((3 * 0.0625) + 0.5625) / 3 = 0.25 -> dz 1.5
    assert cohens_dz([0, 0, 0, 0], [1, 0, 1, 1]) == pytest.approx(1.5)
    assert cohens_dz([0, 0], [1, 1]) is None


# --------------------------------------------------------------------------- #
# Spec 2.1.0: document lists derived from a cut chunk list
# --------------------------------------------------------------------------- #
def test_document_depth_is_the_unique_document_count_when_the_chunk_list_was_cut() -> None:
    from app.evaluation.reports import document_depth_limit

    # Final context cut at 5 chunks: c1(d1) c2(d1) c3(d2) c4(d1) c5(d2).
    # Only d1, d2 are known to be the top-2 documents; a d3 could have been
    # the 6th chunk. So Document@K is exact for K <= 2 only.
    assert document_depth_limit(5, 5, ("d1", "d2")) == 2
    # Not cut (3 chunks returned of 5 allowed): the system found no more.
    assert document_depth_limit(5, 3, ("d1", "d2")) == 5
    assert document_depth_limit(5, 0, ()) == 5
    # Uncut stage (no configured limit).
    assert document_depth_limit(None, 7, ("d1",)) is None
    # Never above the chunk depth.
    assert document_depth_limit(3, 3, ("d1", "d2", "d3")) == 3


def test_cut_document_list_reports_recall_beyond_seen_documents_as_undefined() -> None:
    from app.evaluation.reports import document_depth_limit

    documents = ("d1", "d2")
    record = QuestionRecord(
        question_id="q",
        should_refuse=False,
        refused=False,
        relevant={Level.DOCUMENT: frozenset({"d1", "d3"})},
        stages={
            "final": {
                Level.DOCUMENT: RankedList(
                    "final", documents, document_depth_limit(5, 5, documents)
                )
            }
        },
    )
    result = evaluate_question(record, ks=(1, 3, 5))
    # d1 at rank 1 of relevant {d1, d3}: recall@1 = 1/2.
    assert result["values"]["final.document.recall@1"] == 0.5
    # Spec 2.0.0 reported recall@5 = 0.5 here although d3 may rank 3rd.
    assert result["values"]["final.document.recall@3"] is None
    assert result["values"]["final.document.recall@5"] is None
    assert result["undefined"]["final.document.recall@5"] == "k_beyond_stage_depth"
    assert METRIC_SPEC_VERSION == "2.1.0"
