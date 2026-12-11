"""Benchmark V2 schema rules, quality checks, leakage-free splitting and legacy import."""

from __future__ import annotations

import json
from typing import Any

import pytest
from pydantic import ValidationError

from app.benchmark import (
    BenchmarkItem,
    Split,
    assign_splits,
    load_items,
    question_skeleton,
    run_checks,
)
from app.benchmark.legacy import import_phase_j
from app.benchmark.schema import items_to_jsonl, sha256_text

TITLE_A = chr(0x300A) + "A" + chr(0x300B)


def _annotation(
    annotator: str, *, refuse: bool = False, verdict: str = "PASS", chunk: str = "c-x"
) -> dict[str, Any]:
    return {
        "annotator_id": annotator,
        "verdict": verdict,
        "should_refuse": refuse,
        "evidence_chunk_ids": [] if refuse else [chunk],
        "answer_points": [] if refuse else ["point"],
    }


def _item(item_id: str, **overrides: Any) -> BenchmarkItem:
    payload: dict[str, Any] = {
        "item_id": item_id,
        "question": f"question about topic {item_id}",
        "split": "dev",
        "provenance": "human_authored",
        "status": "accepted",
        "should_refuse": False,
        "expected_answer_points": ["point"],
        # one chunk per item: a shared chunk is shared evidence and links items
        "evidence_chunk_ids": [f"c-{item_id}"],
        "source_document_ids": [f"doc-{item_id}"],
        "phenomena": ["explicit_fact"],
    }
    payload.update(overrides)
    if payload["status"] == "accepted" and "annotations" not in overrides:
        # accepted items need two agreeing annotations that back their labels
        refuse = bool(payload["should_refuse"])
        payload["annotations"] = [
            {
                "annotator_id": name,
                "verdict": "PASS",
                "should_refuse": refuse,
                "evidence_chunk_ids": list(payload["evidence_chunk_ids"]),
                "answer_points": list(payload["expected_answer_points"]),
            }
            for name in ("fixture-a1", "fixture-a2")
        ]
    return BenchmarkItem.model_validate(payload)


@pytest.mark.parametrize(
    "provenance", ["synthetic_author_written", "llm_generated", "legacy_import"]
)
def test_non_independent_items_can_never_enter_test(provenance: str) -> None:
    with pytest.raises(ValidationError, match="dev/regression only"):
        _item(
            "x",
            split="test",
            provenance=provenance,
            annotations=[_annotation("a1"), _annotation("a2")],
        )


def test_test_items_need_two_annotators_and_adjudicated_disagreement() -> None:
    with pytest.raises(ValidationError, match="two independent annotators"):
        _item("x", split="test", annotations=[_annotation("a1")])
    with pytest.raises(ValidationError, match="requires adjudication"):
        _item(
            "x",
            split="test",
            annotations=[_annotation("a1"), _annotation("a2", verdict="FIX")],
        )
    adjudicated = _item(
        "x",
        split="test",
        annotations=[_annotation("a1"), _annotation("a2", verdict="FIX")],
        adjudication={"adjudicator_id": "lead", "verdict": "PASS", "rationale": "evidence holds"},
    )
    assert adjudicated.split is Split.TEST


def test_accepted_labels_must_be_consistent() -> None:
    with pytest.raises(ValidationError, match="need evidence_chunk_ids"):
        _item("x", evidence_chunk_ids=[])
    with pytest.raises(ValidationError, match="tagged unanswerable"):
        _item("x", should_refuse=True, evidence_chunk_ids=[], phenomena=["temporal"])


def test_skeleton_masks_nested_titles_numbers_and_document_numbers() -> None:
    nested = chr(0x300A) + "B" + TITLE_A + "C" + chr(0x300B)
    doc_number = chr(0x3014) + "2023" + chr(0x3015)
    assert question_skeleton(f"{nested} {doc_number} 105 items?") == "<T> <N> <D> items?"


def test_checks_detect_document_template_variant_and_near_duplicate_leakage() -> None:
    items = [
        _item("a", split="train", source_document_ids=["shared"]),
        _item("b", split="dev", source_document_ids=["shared"]),
        _item("c", split="train", template_family="tpl-1"),
        _item("d", split="dev", template_family="tpl-1"),
        _item("e", split="train"),
        _item("f", split="dev", variant_of="e", question="negated question about topic e"),
        _item("g", split="train", question="what support can software firms apply for"),
        _item("h", split="dev", question="what support can software firms apply for?"),
    ]
    report = run_checks(items).as_dict()
    messages = {error["message"] for error in report["errors"]}
    assert "source document spans multiple splits" in messages
    assert "template family spans multiple splits" in messages
    assert "variant family spans multiple splits" in messages
    # g/h normalize to the same text: an exact duplicate, which is an error too.
    assert "identical normalized questions" in messages
    assert report["passed"] is False


def test_checks_report_agreement_and_unadjudicated_disagreement() -> None:
    # still being annotated (candidate): disagreements are reported, not accepted
    items = [
        _item("a", status="candidate", annotations=[_annotation("x"), _annotation("y")]),
        _item(
            "b",
            status="candidate",
            annotations=[_annotation("x"), _annotation("y", verdict="REJECT")],
        ),
        _item(
            "c",
            status="candidate",
            annotations=[_annotation("x", refuse=True), _annotation("y")],
        ),
    ]
    stats = run_checks(items).as_dict()["stats"]["agreement"]
    assert stats["double_annotated_items"] == 3
    assert stats["disagreement_items"] == 2
    assert stats["unadjudicated_disagreements"] == 2
    assert stats["kappa_should_refuse"] == 0.0


def test_splitter_groups_near_duplicate_questions() -> None:
    items = [
        _item("a", question="what support can software firms apply for in 2026"),
        _item("b", question="what support can software firms apply for in 2027"),
        _item("c", question="completely unrelated question on tariffs"),
    ]
    from app.benchmark import leakage_groups

    groups = sorted(sorted(i.item_id for i in g) for g in leakage_groups(items).values())
    assert groups == [["a", "b"], ["c"]]


def test_assign_splits_keeps_groups_together_and_synthetic_out_of_test() -> None:
    words = [f"{chr(0x4E00 + 37 * index)}{chr(0x4E00 + 53 * index + 7)}" for index in range(30)]
    items = [
        _item(
            f"h{index}",
            question=f"{words[index]} policy {index * 7919} scope?",
            annotations=[_annotation(name, chunk=f"c-h{index}") for name in ("a1", "a2")],
            source_document_ids=[f"d{index // 2}"],
        )
        for index in range(20)
    ] + [
        _item(
            f"s{index}",
            question=f"{words[20 + index]} synthetic {index * 104729} check?",
            provenance="synthetic_author_written",
            source_document_ids=[f"s{index}"],
        )
        for index in range(10)
    ]
    first = assign_splits(items, seed="seed-1")
    again = assign_splits(items, seed="seed-1")
    assert [item.split for item in first] == [item.split for item in again]
    assert run_checks(first).as_dict()["stats"]["leakage"] == {}
    by_id = {item.item_id: item.split for item in first}
    for index in range(0, 20, 2):
        assert by_id[f"h{index}"] is by_id[f"h{index + 1}"]
    assert all(by_id[f"s{index}"] is not Split.TEST for index in range(10))
    assert any(split is Split.TEST for split in by_id.values())


def test_legacy_import_is_dev_only_candidate_and_hash_pinned() -> None:
    source = json.dumps(
        {
            "status": "DRAFT_EVAL_SET",
            "cases": [
                {
                    "id": "legacy-1",
                    "question": f"{TITLE_A} what?",
                    "category": "number",
                    "should_refuse": False,
                    "expected_answer": "text",
                    "expected_chunk_ids": ["c1"],
                    "expected_documents": ["d1"],
                    "human_verified": False,
                },
                {
                    "id": "legacy-2",
                    "question": "unanswerable?",
                    "category": "no_evidence",
                    "should_refuse": True,
                    "expected_chunk_ids": [],
                    "expected_documents": [],
                    "human_verified": False,
                },
            ],
        },
        ensure_ascii=False,
    )
    items, manifest = import_phase_j(source, source_path="legacy.json")
    assert {item.split for item in items} == {Split.DEV}
    assert {item.provenance.value for item in items} == {"legacy_import"}
    assert {item.status.value for item in items} == {"candidate"}
    # "number" asks about numbers in the text; it is not a numeric-change phenomenon.
    assert items[0].phenomena == []
    assert [p.value for p in items[1].phenomena] == ["unanswerable"]
    assert manifest.status == "LEGACY_BENCHMARK"
    assert manifest.parent == f"legacy.json@sha256:{sha256_text(source)}"
    jsonl = items_to_jsonl(items)
    assert manifest.items_sha256 == sha256_text(jsonl)
    assert [item.item_id for item in load_items(jsonl)] == ["legacy-1", "legacy-2"]
