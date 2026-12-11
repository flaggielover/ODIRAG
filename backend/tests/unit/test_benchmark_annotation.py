"""Benchmark V2 annotation workflow (blind packets, merge, adjudication)."""

from __future__ import annotations

import json

import pytest

from app.benchmark import BenchmarkItem, Provenance, Split, run_checks
from app.benchmark.annotation import (
    AnnotationError,
    adjudication_packet,
    annotation_packet,
    apply_adjudications,
    apply_consensus,
    disagreeing_fields,
    merge_annotations,
)


def item(item_id: str, *, should_refuse: bool = False) -> BenchmarkItem:
    return BenchmarkItem(
        item_id=item_id,
        question=f"问题 {item_id}?",
        split=Split.DEV,
        provenance=Provenance.HUMAN_AUTHORED,
        should_refuse=should_refuse,
        expected_answer_points=["秘密标签"],
        evidence_chunk_ids=["gold-chunk"],
        source_document_ids=[f"doc-{item_id}"],
    )


def fill(packet: dict, answers: dict[str, dict]) -> dict:
    filled = json.loads(json.dumps(packet))
    for task in filled["tasks"]:
        if task["item_id"] in answers:
            task["judgement"].update(answers[task["item_id"]])
    return filled


ITEMS = [item("q1"), item("q2"), item("q3", should_refuse=True)]


def test_packets_are_blind_and_shuffled_per_annotator() -> None:
    packet_a = annotation_packet(ITEMS, "ann-a", seed="s1")
    packet_b = annotation_packet(ITEMS, "ann-b", seed="s1")
    text = json.dumps(packet_a, ensure_ascii=False)
    assert "秘密标签" not in text and "gold-chunk" not in text
    assert 'should_refuse": true' not in text
    assert {task["item_id"] for task in packet_a["tasks"]} == {"q1", "q2", "q3"}
    order_a = [task["item_id"] for task in packet_a["tasks"]]
    assert order_a == [
        task["item_id"] for task in annotation_packet(ITEMS, "ann-a", seed="s1")["tasks"]
    ]
    # Different annotators get independent orders (fixed seed: deterministic).
    assert order_a != [task["item_id"] for task in packet_b["tasks"]]
    with pytest.raises(AnnotationError):
        annotation_packet(ITEMS, " ", seed="s1")


def test_merge_validates_and_never_double_counts_an_annotator() -> None:
    packet = annotation_packet(ITEMS, "ann-a", seed="s")
    filled = fill(packet, {"q1": {"verdict": "PASS", "should_refuse": False}})
    merged = merge_annotations(ITEMS, [filled])
    assert [len(entry.annotations) for entry in merged] == [1, 0, 0]  # unfilled tasks skipped
    assert ITEMS[0].annotations == []  # inputs are not mutated
    with pytest.raises(AnnotationError, match="already annotated"):
        merge_annotations(merged, [filled])
    # A second packet for the same annotator excludes what they already did.
    assert "q1" not in {
        task["item_id"] for task in annotation_packet(merged, "ann-a", seed="s")["tasks"]
    }
    bad = fill(packet, {"q2": {"verdict": "MAYBE", "should_refuse": False}})
    with pytest.raises(AnnotationError, match="invalid judgement"):
        merge_annotations(ITEMS, [bad])


def _double_annotated() -> list[BenchmarkItem]:
    a = fill(
        annotation_packet(ITEMS, "ann-a", seed="s"),
        {
            "q1": {"verdict": "PASS", "should_refuse": False, "evidence_chunk_ids": ["c1"]},
            "q2": {"verdict": "PASS", "should_refuse": False, "evidence_chunk_ids": ["c2"]},
            "q3": {"verdict": "PASS", "should_refuse": True},
        },
    )
    b = fill(
        annotation_packet(ITEMS, "ann-b", seed="s"),
        {
            "q1": {"verdict": "PASS", "should_refuse": False, "evidence_chunk_ids": ["c1"]},
            "q2": {"verdict": "FIX", "should_refuse": True, "evidence_chunk_ids": []},
            "q3": {"verdict": "PASS", "should_refuse": True},
        },
    )
    return merge_annotations(ITEMS, [a, b])


def test_disagreements_and_adjudication_flow() -> None:
    merged = _double_annotated()
    assert [disagreeing_fields(entry) for entry in merged] == [
        [],
        ["verdict", "should_refuse", "evidence_chunk_ids"],
        [],
    ]
    packet = adjudication_packet(merged, "adj-c")
    assert [task["item_id"] for task in packet["tasks"]] == ["q2"]
    assert len(packet["tasks"][0]["annotations"]) == 2
    with pytest.raises(AnnotationError, match="adjudicator also annotated"):
        adjudication_packet(merged, "ann-a")
    packet["tasks"][0]["decision"].update(
        {
            "verdict": "PASS",
            "rationale": "第二条明确规定。",
            "should_refuse": False,
            "evidence_chunk_ids": ["c2"],
        }
    )
    adjudicated = apply_adjudications(merged, packet)
    q2 = adjudicated[1]
    assert q2.adjudication is not None
    assert q2.adjudication.resolved_fields == ["should_refuse", "evidence_chunk_ids"]
    assert q2.evidence_chunk_ids == ["c2"] and q2.should_refuse is False
    with pytest.raises(AnnotationError, match="already adjudicated"):
        apply_adjudications(adjudicated, packet)
    assert adjudication_packet(adjudicated, "adj-c")["tasks"] == []


def test_consensus_only_touches_agreeing_items() -> None:
    updated, changed = apply_consensus(_double_annotated())
    assert changed == ["q1", "q3"]
    assert updated[0].evidence_chunk_ids == ["c1"]
    assert updated[1].evidence_chunk_ids == ["gold-chunk"]  # disagreement: untouched
    assert updated[2].evidence_chunk_ids == [] and updated[2].should_refuse is True


def test_agreement_statistics_over_the_merged_items() -> None:
    report = run_checks(_double_annotated())
    agreement = report.stats["agreement"]
    assert agreement["double_annotated_items"] == 3
    assert agreement["disagreement_items"] == 1
    assert agreement["unadjudicated_disagreements"] == 1
    # should_refuse pairs (F,F) (F,T) (T,T): po = 2/3, pe = (2*1 + 1*2)/9 = 4/9,
    # kappa = (2/3 - 4/9) / (1 - 4/9) = (2/9) / (5/9) = 0.4.
    assert agreement["kappa_should_refuse"] == pytest.approx(0.4)
