"""Research-integrity regressions for Benchmark V2 (review round 2, PR #6).

B6-02: one promotion rule for the schema, the annotation workflow and direct
JSON loading. Final labels must come from a valid double annotation or an
independent adjudication, and every label must equal what they decided.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from pydantic import ValidationError

from app.benchmark.annotation import (
    ADJUDICATION_SCHEMA,
    AnnotationError,
    adjudication_packet,
    apply_adjudications,
    apply_consensus,
)
from app.benchmark.schema import (
    BenchmarkItem,
    Split,
    items_to_jsonl,
    load_items,
    promotion_errors,
)


def _ann(name: str, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "annotator_id": name,
        "verdict": "PASS",
        "should_refuse": False,
        "evidence_chunk_ids": ["c-1"],
        "answer_points": ["二十万元"],
    }
    payload.update(overrides)
    return payload


def _payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "item_id": "x",
        "question": "补贴最高多少",
        "split": "test",
        "provenance": "human_authored",
        "status": "accepted",
        "should_refuse": False,
        "expected_answer_points": ["二十万元"],
        "evidence_chunk_ids": ["c-1"],
        "source_document_ids": ["d-1"],
        "phenomena": ["explicit_fact"],
        "annotations": [_ann("a1"), _ann("a2")],
    }
    payload.update(overrides)
    return payload


def _rejected(payload: dict[str, Any], match: str) -> None:
    with pytest.raises(ValidationError, match=match):
        BenchmarkItem.model_validate(payload)
    # Direct loading of a JSONL line goes through the very same rule.
    with pytest.raises(ValueError, match=match):
        load_items(json.dumps(payload, ensure_ascii=False))


def test_valid_double_annotation_is_accepted_in_test() -> None:
    item = BenchmarkItem.model_validate(_payload())
    assert item.split is Split.TEST
    assert promotion_errors(item) == []


def test_two_reject_annotations_cannot_reach_accepted_or_test() -> None:
    _rejected(
        _payload(annotations=[_ann("a1", verdict="REJECT"), _ann("a2", verdict="REJECT")]),
        "final verdict is REJECT",
    )
    _rejected(
        _payload(
            split="dev",
            annotations=[_ann("a1", verdict="REJECT"), _ann("a2", verdict="REJECT")],
        ),
        "final verdict is REJECT",
    )


def test_single_or_duplicate_annotator_is_not_double_annotation() -> None:
    _rejected(_payload(annotations=[_ann("a1")]), "two independent annotators")
    _rejected(_payload(annotations=[_ann("a1"), _ann("a1")]), "more than once")


def test_adjudicator_must_not_be_an_original_annotator() -> None:
    adjudication = {"adjudicator_id": "a1", "verdict": "PASS", "rationale": "mine"}
    _rejected(
        _payload(annotations=[_ann("a1"), _ann("a2", verdict="FIX")], adjudication=adjudication),
        "adjudicator must not be one of the item's annotators",
    )


def test_adjudication_cannot_overturn_a_unanimous_verdict() -> None:
    adjudication = {"adjudicator_id": "lead", "verdict": "PASS", "rationale": "override"}
    _rejected(
        _payload(
            annotations=[_ann("a1", verdict="REJECT"), _ann("a2", verdict="REJECT")],
            adjudication=adjudication,
        ),
        "cannot overturn a unanimous verdict",
    )


@pytest.mark.parametrize(
    ("field", "left", "right"),
    [
        ("should_refuse", False, True),
        ("evidence_chunk_ids", ["c-1"], ["c-2"]),
        ("question_type", "fact_lookup", "temporal"),
        ("answer_points", ["二十万元"], ["十万元"]),
        (
            "evidence_spans",
            [{"document_id": "d-1", "start": 0, "end": 2, "quote": "补贴"}],
            [{"document_id": "d-1", "start": 4, "end": 6, "quote": "最高"}],
        ),
    ],
)
def test_any_label_disagreement_needs_adjudication(field: str, left: Any, right: Any) -> None:
    _rejected(
        _payload(annotations=[_ann("a1", **{field: left}), _ann("a2", **{field: right})]),
        rf"requires adjudication \(.*{field}",
    )


def test_adjudication_without_a_decided_value_does_not_settle_a_disputed_label() -> None:
    # The adjudicator chose a verdict but not the disputed evidence: the item's
    # evidence is then nobody's decision.
    _rejected(
        _payload(
            annotations=[_ann("a1"), _ann("a2", evidence_chunk_ids=["c-2"])],
            adjudication={"adjudicator_id": "lead", "verdict": "PASS", "rationale": "r"},
        ),
        "does not decide the disputed evidence_chunk_ids",
    )
    settled = BenchmarkItem.model_validate(
        _payload(
            evidence_chunk_ids=["c-2"],
            annotations=[_ann("a1"), _ann("a2", evidence_chunk_ids=["c-2"])],
            adjudication={
                "adjudicator_id": "lead",
                "verdict": "PASS",
                "rationale": "the second chunk states the cap",
                "evidence_chunk_ids": ["c-2"],
            },
        )
    )
    assert settled.evidence_chunk_ids == ["c-2"]


@pytest.mark.parametrize(
    ("overrides", "field"),
    [
        (
            {"should_refuse": True, "expected_answer_points": [], "phenomena": ["unanswerable"]},
            "should_refuse",
        ),
        ({"evidence_chunk_ids": ["c-9"]}, "evidence_chunk_ids"),
        ({"expected_answer_points": ["十万元"]}, "answer_points"),
        ({"question_type": "temporal"}, "question_type"),
    ],
)
def test_item_labels_must_equal_the_annotators_decision(
    overrides: dict[str, Any], field: str
) -> None:
    # Both annotators agree; the item claims something neither of them said.
    annotations = [_ann("a1", question_type="fact_lookup"), _ann("a2", question_type="fact_lookup")]
    payload = _payload(annotations=annotations, question_type="fact_lookup")
    payload.update(overrides)
    _rejected(payload, f"final {field} is not the consensus or adjudicated value")


def test_writers_revalidate_items_mutated_in_place() -> None:
    item = BenchmarkItem.model_validate(_payload())
    item.should_refuse = True  # attribute writes skip pydantic validators
    with pytest.raises(ValueError, match="refusing to write an invalid item"):
        items_to_jsonl([item])


def test_adjudication_workflow_records_decided_labels_and_rejects_self_adjudication() -> None:
    candidate = BenchmarkItem.model_validate(
        _payload(
            split="dev",
            status="candidate",
            annotations=[_ann("a1"), _ann("a2", evidence_chunk_ids=["c-2"])],
        )
    )
    forged = adjudication_packet([candidate], "lead")
    forged["adjudicator_id"] = "a1"  # an edited packet must not slip through either
    forged["tasks"][0]["decision"].update(verdict="PASS", rationale="mine")
    with pytest.raises(AnnotationError, match="adjudicator also annotated"):
        apply_adjudications([candidate], forged)
    packet = adjudication_packet([candidate], "lead")
    assert packet["schema"] == ADJUDICATION_SCHEMA
    packet["tasks"][0]["decision"].update(
        verdict="PASS", rationale="c-2 states the cap", evidence_chunk_ids=["c-2"]
    )
    (final,) = apply_adjudications([candidate], packet)
    assert final.adjudication is not None
    assert final.adjudication.evidence_chunk_ids == ["c-2"]
    assert final.evidence_chunk_ids == ["c-2"]
    promoted = BenchmarkItem.model_validate(
        final.model_dump(mode="json") | {"status": "accepted", "split": "test"}
    )
    assert promotion_errors(promoted) == []


def test_consensus_copies_every_agreed_label() -> None:
    candidate = BenchmarkItem.model_validate(
        _payload(
            split="dev",
            status="candidate",
            question_type=None,
            expected_answer_points=["旧答案"],
            annotations=[
                _ann("a1", question_type="fact_lookup"),
                _ann("a2", question_type="fact_lookup"),
            ],
        )
    )
    (updated,), changed = apply_consensus([candidate])
    assert changed == ["x"]
    assert updated.question_type == "fact_lookup"
    assert updated.expected_answer_points == ["二十万元"]
