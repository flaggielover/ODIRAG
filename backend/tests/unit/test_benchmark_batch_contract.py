"""Round 7 (PR #6): the contract of the annotation batch operations.

``merge_annotations``, ``apply_adjudications`` and ``apply_consensus`` share
one contract, checked here on the WHOLE returned collection:

* precondition - every input item passes the schema and record-integrity
  rules again, and item ids are unique; one invalid input refuses the batch,
  so no partial, valid-looking result exists;
* postcondition - every returned item, changed or not, is a re-validated item
  (re-validating it again changes nothing, and it has no rule errors), in the
  input's order with the input's ids;
* the input items are not modified, whether the call succeeds or fails.

Synthetic items only.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest

from app.benchmark.annotation import (
    ADJUDICATION_SCHEMA,
    PACKET_SCHEMA,
    AnnotationError,
    apply_adjudications,
    apply_consensus,
    merge_annotations,
)
from app.benchmark.corpus import hydrate_spans, redact_spans
from app.benchmark.schema import (
    Adjudication,
    Annotation,
    BatchError,
    BenchmarkItem,
    annotator_key,
    item_rule_errors,
    items_to_jsonl,
    revalidated,
)
from app.benchmark.splits import assign_splits, assign_temporal_splits


def _ann(name: str, verdict: str) -> dict[str, Any]:
    return {
        "annotator_id": name,
        "verdict": verdict,
        "should_refuse": False,
        "evidence_chunk_ids": ["c-1"],
        "answer_points": ["二十万元"],
    }


def _item(item_id: str, annotations: list[dict[str, Any]], **extra: Any) -> BenchmarkItem:
    return BenchmarkItem.model_validate(
        {
            "item_id": item_id,
            "question": "补贴最高多少",
            "split": "dev",
            "provenance": "human_authored",
            "status": "candidate",
            "should_refuse": False,
            "expected_answer_points": ["二十万元"],
            "evidence_chunk_ids": ["c-1"],
            "source_document_ids": ["d-1"],
            "phenomena": ["explicit_fact"],
            "annotations": annotations,
            **extra,
        }
    )


def _split() -> BenchmarkItem:
    """A real verdict split: an independent adjudicator may decide it."""

    return _item("split", [_ann("a1", "PASS"), _ann("a2", "REJECT")])


def _agreeing() -> BenchmarkItem:
    return _item("agree", [_ann("a1", "PASS"), _ann("a2", "PASS")])


def _incomplete() -> BenchmarkItem:
    """A legal, unfinished candidate: one judgement, no adjudication."""

    return _item("incomplete", [_ann("a1", "PASS")])


def _unannotated() -> BenchmarkItem:
    return _item("fresh", [])


def _batch() -> list[BenchmarkItem]:
    return [_split(), _agreeing(), _incomplete(), _unannotated()]


# ------------------------------------------------------------------ corruptions
def _appended_duplicate() -> BenchmarkItem:
    item = _agreeing()
    item.annotations.append(Annotation.model_validate(_ann("a1", "REJECT")))
    return item


def _duplicate_variant() -> BenchmarkItem:
    item = _agreeing()
    item.annotations.append(Annotation.model_validate(_ann(" A1 ", "PASS")))
    return item


def _overturned_after_construction() -> BenchmarkItem:
    item = _item("rr", [_ann("a1", "REJECT"), _ann("a2", "REJECT")])
    item.adjudication = Adjudication(adjudicator_id="z", verdict="PASS", rationale="r")
    return item


def _verdict_rewritten() -> BenchmarkItem:
    item = _agreeing()
    item.annotations[0].verdict = "MAYBE"  # type: ignore[assignment]
    return item


def _constructed() -> BenchmarkItem:
    good = _agreeing()
    return BenchmarkItem.model_construct(
        **{
            **good.model_dump(),
            "item_id": "constructed",
            "annotations": [
                Annotation.model_validate(_ann("a1", "PASS")),
                Annotation.model_validate(_ann("A1", "PASS")),
            ],
        }
    )


def _dependent_adjudicator() -> BenchmarkItem:
    item = _split()
    item.adjudication = Adjudication(adjudicator_id="a1", verdict="PASS", rationale="r")
    return item


CORRUPTIONS: dict[str, Callable[[], BenchmarkItem]] = {
    "annotation appended after construction": _appended_duplicate,
    "duplicate annotator id variant": _duplicate_variant,
    "unanimous verdict overturned after construction": _overturned_after_construction,
    "annotation verdict rewritten": _verdict_rewritten,
    "model_construct bypass": _constructed,
    "adjudicator is an annotator": _dependent_adjudicator,
}


# ------------------------------------------------------------------ operations
def _empty_packet(items: Sequence[BenchmarkItem]) -> list[BenchmarkItem]:
    return apply_adjudications(
        items, {"schema": ADJUDICATION_SCHEMA, "adjudicator_id": "z", "tasks": []}
    )


def _unfilled_task(items: Sequence[BenchmarkItem]) -> list[BenchmarkItem]:
    tasks = [
        {"item_id": item.item_id, "decision": {"verdict": None, "rationale": None}}
        for item in items
    ]
    packet = {"schema": ADJUDICATION_SCHEMA, "adjudicator_id": "z", "tasks": tasks}
    return apply_adjudications(items, packet)


def _adjudicate_split(items: Sequence[BenchmarkItem]) -> list[BenchmarkItem]:
    packet = {
        "schema": ADJUDICATION_SCHEMA,
        "adjudicator_id": "z",
        "tasks": [{"item_id": "split", "decision": {"verdict": "PASS", "rationale": "r"}}],
    }
    return apply_adjudications(items, packet)


def _merge_nothing(items: Sequence[BenchmarkItem]) -> list[BenchmarkItem]:
    return merge_annotations(items, [])


def _merge_unfilled(items: Sequence[BenchmarkItem]) -> list[BenchmarkItem]:
    tasks = [{"item_id": item.item_id, "judgement": {"verdict": None}} for item in items]
    return merge_annotations(
        items, [{"schema": PACKET_SCHEMA, "annotator_id": "a9", "tasks": tasks}]
    )


def _merge_one(items: Sequence[BenchmarkItem]) -> list[BenchmarkItem]:
    packet = {
        "schema": PACKET_SCHEMA,
        "annotator_id": "a2",
        "tasks": [
            {"item_id": "incomplete", "judgement": {"verdict": "PASS", "should_refuse": False}}
        ],
    }
    return merge_annotations(items, [packet])


def _consensus(items: Sequence[BenchmarkItem]) -> list[BenchmarkItem]:
    return apply_consensus(items)[0]


OPERATIONS: dict[str, Callable[[Sequence[BenchmarkItem]], list[BenchmarkItem]]] = {
    "apply_adjudications: empty packet": _empty_packet,
    "apply_adjudications: tasks without a verdict": _unfilled_task,
    "apply_adjudications: one real decision": _adjudicate_split,
    "merge_annotations: no packets": _merge_nothing,
    "merge_annotations: tasks without a verdict": _merge_unfilled,
    "merge_annotations: one judgement": _merge_one,
    "apply_consensus": _consensus,
}


def _dumps(items: Sequence[BenchmarkItem]) -> list[dict[str, Any]]:
    return [item.model_dump(mode="json") for item in items]


def _assert_postcondition(inputs: Sequence[BenchmarkItem], result: list[BenchmarkItem]) -> None:
    assert [item.item_id for item in result] == [item.item_id for item in inputs]
    for item in result:
        assert item_rule_errors(item) == [], item.item_id
        assert revalidated(item).model_dump(mode="json") == item.model_dump(mode="json")
        assert all(item is not source for source in inputs)


# ------------------------------------------------------------------ contract
@pytest.mark.parametrize("operation", OPERATIONS)
def test_every_returned_item_is_revalidated_and_the_input_is_untouched(operation: str) -> None:
    inputs = _batch()
    before = _dumps(inputs)
    result = OPERATIONS[operation](inputs)
    _assert_postcondition(inputs, result)
    assert _dumps(inputs) == before
    # Items the operation does not concern come back equal to their input.
    touched = {
        "apply_adjudications: one real decision": {"split"},
        "merge_annotations: one judgement": {"incomplete"},
        "apply_consensus": {"agree"},
    }.get(operation, set())
    for source, out in zip(inputs, result, strict=True):
        if source.item_id not in touched:
            assert out.model_dump(mode="json") == source.model_dump(mode="json")


@pytest.mark.parametrize("corruption", CORRUPTIONS)
@pytest.mark.parametrize("operation", OPERATIONS)
def test_one_invalid_item_refuses_the_whole_batch(operation: str, corruption: str) -> None:
    bad = CORRUPTIONS[corruption]()
    assert item_rule_errors(bad) or _fails_revalidation(bad)
    # The invalid item sits among valid ones it has nothing to do with.
    inputs = [*_batch()[:2], bad, *_batch()[2:]]
    inputs = [item for item in inputs if item.item_id != bad.item_id or item is bad]
    before = _dumps(inputs)
    with pytest.raises(AnnotationError, match="is invalid"):
        OPERATIONS[operation](inputs)
    assert _dumps(inputs) == before  # nothing was half-applied to the input


def _fails_revalidation(item: BenchmarkItem) -> bool:
    try:
        revalidated(item)
    except ValueError:
        return True
    return False


@pytest.mark.parametrize("operation", OPERATIONS)
def test_repeated_item_ids_are_refused(operation: str) -> None:
    inputs = [*_batch(), _agreeing()]
    with pytest.raises(AnnotationError, match="appears more than once"):
        OPERATIONS[operation](inputs)


def test_the_normal_adjudication_path_still_works() -> None:
    inputs = _batch()
    result = _adjudicate_split(inputs)
    decided = next(item for item in result if item.item_id == "split")
    assert decided.adjudication is not None and decided.adjudication.verdict == "PASS"
    assert decided.adjudication.adjudicator_id == "z"
    assert inputs[0].adjudication is None  # the input stayed as it was
    _assert_postcondition(inputs, result)


def test_a_refused_decision_leaves_no_partial_result() -> None:
    # The first task is legal, the second overturns a unanimous verdict: the
    # whole call is refused and the legal decision is not returned anywhere.
    inputs = [_split(), _item("rr", [_ann("a1", "REJECT"), _ann("a2", "REJECT")])]
    packet = {
        "schema": ADJUDICATION_SCHEMA,
        "adjudicator_id": "z",
        "tasks": [
            {"item_id": "split", "decision": {"verdict": "PASS", "rationale": "r"}},
            {"item_id": "rr", "decision": {"verdict": "PASS", "rationale": "r"}},
        ],
    }
    before = _dumps(inputs)
    with pytest.raises(AnnotationError, match="cannot overturn a unanimous verdict"):
        apply_adjudications(inputs, packet)
    assert _dumps(inputs) == before


def test_legal_unfinished_candidates_pass_every_operation() -> None:
    inputs = [_incomplete(), _unannotated()]
    for operation in OPERATIONS.values():
        if operation in (_adjudicate_split, _merge_one):
            continue
        assert _dumps(operation(inputs)) == _dumps(inputs)


# ------------------------------------- after the independent review (round 7)
# The other batch operations over items keep the same contract.
OTHER_OPERATIONS: dict[str, Callable[[Sequence[BenchmarkItem]], list[BenchmarkItem]]] = {
    "redact_spans": redact_spans,
    "hydrate_spans": lambda items: hydrate_spans(items, {}),
    "assign_splits": lambda items: assign_splits(items, seed="s"),
}


@pytest.mark.parametrize("operation", OTHER_OPERATIONS)
def test_the_other_batch_operations_keep_the_contract(operation: str) -> None:
    run = OTHER_OPERATIONS[operation]
    inputs = _batch()
    before = _dumps(inputs)
    _assert_postcondition(inputs, run(inputs))
    assert _dumps(inputs) == before
    with pytest.raises(BatchError, match="appears more than once"):
        run([*_batch(), _agreeing()])
    for corruption in ("model_construct bypass", "annotation appended after construction"):
        bad = CORRUPTIONS[corruption]()
        with pytest.raises(BatchError, match="is invalid"):
            run([*_batch()[:1], bad])


def test_the_temporal_split_refuses_invalid_or_repeated_inputs() -> None:
    # Its result drops excluded items, so only the precondition is shared.
    def run(items: Sequence[BenchmarkItem]) -> object:
        return assign_temporal_splits(items, seed="s", cutoff="2025-01-01")

    with pytest.raises(BatchError, match="appears more than once"):
        run([*_batch(), _agreeing()])
    with pytest.raises(BatchError, match="is invalid"):
        run([*_batch()[:1], CORRUPTIONS["model_construct bypass"]()])


_OK_JUDGEMENT = {"verdict": "PASS", "should_refuse": False}
MALFORMED: dict[str, Callable[[Sequence[BenchmarkItem]], object]] = {
    "packets is None": lambda items: merge_annotations(items, None),  # type: ignore[arg-type]
    "packet is None": lambda items: merge_annotations(items, [None]),  # type: ignore[list-item]
    "tasks is not a list": lambda items: merge_annotations(
        items, [{"schema": PACKET_SCHEMA, "annotator_id": "a9", "tasks": 5}]
    ),
    "task is a string": lambda items: merge_annotations(
        items, [{"schema": PACKET_SCHEMA, "annotator_id": "a9", "tasks": ["incomplete"]}]
    ),
    "judgement is a string": lambda items: merge_annotations(
        items,
        [
            {
                "schema": PACKET_SCHEMA,
                "annotator_id": "a9",
                "tasks": [{"item_id": "incomplete", "judgement": "PASS"}],
            }
        ],
    ),
    "item_id missing": lambda items: merge_annotations(
        items,
        [{"schema": PACKET_SCHEMA, "annotator_id": "a9", "tasks": [{"judgement": _OK_JUDGEMENT}]}],
    ),
    "adjudication packet is None": lambda items: apply_adjudications(
        items, None  # type: ignore[arg-type]
    ),
    "decision is a list": lambda items: apply_adjudications(
        items,
        {
            "schema": ADJUDICATION_SCHEMA,
            "adjudicator_id": "z",
            "tasks": [{"item_id": "split", "decision": ["PASS"]}],
        },
    ),
    "consensus over None": lambda items: apply_consensus(None),  # type: ignore[arg-type]
}


@pytest.mark.parametrize("case", MALFORMED)
def test_a_malformed_packet_is_an_annotation_error_and_changes_nothing(case: str) -> None:
    inputs = _batch()
    before = _dumps(inputs)
    with pytest.raises(AnnotationError):
        MALFORMED[case](inputs)
    assert _dumps(inputs) == before


def _merge_as(annotator_id: object) -> list[BenchmarkItem]:
    packet = {
        "schema": PACKET_SCHEMA,
        "annotator_id": annotator_id,
        "tasks": [{"item_id": "incomplete", "judgement": _OK_JUDGEMENT}],
    }
    return merge_annotations([_incomplete()], [packet])


@pytest.mark.parametrize(
    "variant",
    ["a\u200b1", "a1\u00ad", "\ufeffa1", "a\u200d1", "\uff21\uff11", " A1 "],
)
def test_invisible_and_compatibility_variants_are_the_same_annotator(variant: str) -> None:
    assert annotator_key(variant) == annotator_key("a1")
    with pytest.raises(AnnotationError, match="already annotated"):
        _merge_as(variant)
    packet = {
        "schema": ADJUDICATION_SCHEMA,
        "adjudicator_id": variant,
        "tasks": [{"item_id": "split", "decision": {"verdict": "PASS", "rationale": "r"}}],
    }
    with pytest.raises(AnnotationError):
        apply_adjudications([_split()], packet)


def test_distinct_visible_characters_are_distinct_ids() -> None:
    # Documented limit: no homoglyph table, so these are other people.
    for other in ("\u0430" + "1", "a\u03011"):
        assert annotator_key(other) != annotator_key("a1")
        assert len(_merge_as(other)[0].annotations) == 2


@pytest.mark.parametrize("blank", ["", "   ", "\u3000", "\u200b", ["x"], 5, None])
def test_blank_or_non_string_ids_are_refused(blank: object) -> None:
    with pytest.raises(AnnotationError):
        _merge_as(blank)
    packet = {
        "schema": ADJUDICATION_SCHEMA,
        "adjudicator_id": blank,
        "tasks": [{"item_id": "split", "decision": {"verdict": "PASS", "rationale": "r"}}],
    }
    with pytest.raises(AnnotationError):
        apply_adjudications([_split()], packet)
    if isinstance(blank, str):
        with pytest.raises(ValueError):
            Annotation.model_validate(_ann(blank, "PASS"))


def test_external_judgement_preserves_field_types() -> None:
    inputs = [_agreeing(), _incomplete()]
    before = _dumps(inputs)
    for field, invalid in (
        ("answer_points", 0),
        ("evidence_chunk_ids", False),
        ("phenomena", {}),
        ("answer_points", ""),
        ("should_refuse", "false"),
        ("evidence_chunk_ids", ("c-1",)),
        (
            "evidence_spans",
            [{"document_id": "d", "start": "0", "end": 1, "quote": "甲"}],
        ),
    ):
        packet = {
            "schema": PACKET_SCHEMA,
            "annotator_id": "a9",
            "tasks": [
                {"item_id": inputs[0].item_id, "judgement": _OK_JUDGEMENT},
                {
                    "item_id": inputs[1].item_id,
                    "judgement": {**_OK_JUDGEMENT, field: invalid},
                },
            ],
        }
        with pytest.raises(AnnotationError, match=field):
            merge_annotations(inputs, [packet])
        assert _dumps(inputs) == before


def test_unfinished_tasks_allow_unset_fields_but_reject_malformed_fields() -> None:
    item = _incomplete()
    packet = {
        "schema": PACKET_SCHEMA,
        "annotator_id": "a9",
        "tasks": [
            {
                "item_id": item.item_id,
                "judgement": {"verdict": None, "answer_points": None},
            }
        ],
    }
    assert _dumps(merge_annotations([item], [packet])) == _dumps([item])
    packet["tasks"][0]["judgement"]["answer_points"] = False
    with pytest.raises(AnnotationError, match="answer_points"):
        merge_annotations([item], [packet])


@pytest.mark.parametrize("adjudicate", [False, True])
def test_external_packet_cli_rejects_invalid_fields_without_output(
    tmp_path: Path, adjudicate: bool
) -> None:
    item = _split() if adjudicate else _incomplete()
    if adjudicate:
        labels = {"verdict": "PASS", "rationale": "合成依据", "should_refuse": 0}
        packet = {
            "schema": ADJUDICATION_SCHEMA,
            "adjudicator_id": "z",
            "tasks": [{"item_id": item.item_id, "decision": labels}],
        }
        with pytest.raises(AnnotationError, match="should_refuse"):
            apply_adjudications([item], packet)
    else:
        labels = {**_OK_JUDGEMENT, "should_refuse": 0}
        packet = {
            "schema": PACKET_SCHEMA,
            "annotator_id": "a9",
            "tasks": [{"item_id": item.item_id, "judgement": labels}],
        }
    items = tmp_path / "items.jsonl"
    items.write_text(items_to_jsonl([item]), encoding="utf-8")
    packet_path = tmp_path / "packet.json"
    packet_path.write_text(json.dumps(packet), encoding="utf-8")
    output = tmp_path / "output.jsonl"
    script = Path(__file__).resolve().parents[3] / "scripts/eval/benchmark_v2.py"
    command = (
        ["apply-adjudications", "--packet"] if adjudicate else ["merge-annotations", "--packets"]
    )
    result = subprocess.run(
        [
            sys.executable,
            str(script),
            *command,
            str(packet_path),
            "--items",
            str(items),
            "--out",
            str(output),
        ],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "PYTHONPATH": str(script.parents[2] / "backend")},
    )
    assert result.returncode != 0 and "should_refuse" in result.stderr
    assert not output.exists()
