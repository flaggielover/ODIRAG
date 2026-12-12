"""Benchmark V2 annotation workflow: blind packets, merge, disagreements, adjudication.

The flow follows docs/v2/BENCHMARK_V2_SPEC.md section 8:

1. :func:`annotation_packet` - one packet per annotator. It contains the
   question and its source material but none of the item's current labels
   and none of the other annotators' judgements, in an order shuffled per
   annotator (seeded) so position effects do not line up across annotators.
2. :func:`merge_annotations` - validate filled packets and append each
   judgement to its item (one judgement per annotator per item).
3. :func:`adjudication_packet` - items whose annotators disagree (verdict,
   refusal or evidence; :func:`annotations_disagree`) and that have no
   adjudication yet, with every judgement side by side.
4. :func:`apply_adjudications` - record the adjudicator's decision and
   rationale; fields the adjudicator sets replace the item's labels.
5. :func:`apply_consensus` - for items whose annotators agree, copy the
   agreed refusal label and evidence to the item; never touches disagreeing
   or unadjudicated items.

Agreement statistics (Cohen's kappa) are computed by ``run_checks``.
Nothing here invents a label: every label comes from a named annotator or
adjudicator.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from app.benchmark.schema import (
    Adjudication,
    Annotation,
    BenchmarkItem,
    EvidenceSpan,
    annotation_integrity_errors,
    annotations_disagree,
    annotator_key,
    disagreeing_label_fields,
    label_value,
    revalidated,
    unanimous_verdict,
)

PACKET_SCHEMA = "odirag-annotation-packet-v1"
ADJUDICATION_SCHEMA = "odirag-adjudication-packet-v1"
_JUDGEMENT_FIELDS = (
    "verdict",
    "should_refuse",
    "answer_points",
    "evidence_chunk_ids",
    "evidence_spans",
    "question_type",
    "phenomena",
    "notes",
)
_DECISION_FIELDS = (
    "should_refuse",
    "evidence_chunk_ids",
    "evidence_spans",
    "question_type",
    "answer_points",
)


class AnnotationError(ValueError):
    pass


# Round 7: the contract every batch operation here (merge_annotations,
# apply_adjudications, apply_consensus) keeps.
#
# * Precondition: every input item passes the schema and the record-integrity
#   rules again (``revalidated``), and item ids are unique. One invalid input
#   refuses the whole batch; there is no partial result.
# * Postcondition: every returned item - changed or not - is the result of
#   ``revalidated``; the result has the input's ids in the input's order.
# * The input items are never modified: the operation works on the fresh
#   copies ``revalidated`` returns.
_REVALIDATION_ERRORS = (ValueError, TypeError, AttributeError, KeyError)


def _checked_inputs(
    items: Sequence[BenchmarkItem], *, operation: str
) -> tuple[list[str], dict[str, BenchmarkItem]]:
    order: list[str] = []
    by_id: dict[str, BenchmarkItem] = {}
    for position, item in enumerate(items):
        try:
            checked = revalidated(item)
        except _REVALIDATION_ERRORS as exc:
            name = getattr(item, "item_id", f"#{position}")
            raise AnnotationError(f"{operation}: input item {name} is invalid: {exc}") from exc
        if checked.item_id in by_id:
            raise AnnotationError(f"{operation}: item {checked.item_id} appears more than once")
        order.append(checked.item_id)
        by_id[checked.item_id] = checked
    return order, by_id


def _checked_outputs(
    order: Sequence[str], by_id: Mapping[str, BenchmarkItem], *, operation: str
) -> list[BenchmarkItem]:
    result = []
    for item_id in order:
        try:
            result.append(revalidated(by_id[item_id]))
        except _REVALIDATION_ERRORS as exc:
            raise AnnotationError(f"{operation}: {item_id} would be invalid: {exc}") from exc
    return result


def annotation_packet(
    items: Sequence[BenchmarkItem],
    annotator_id: str,
    *,
    seed: str,
    context: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Blind packet for one annotator.

    ``context`` optionally maps an item id to material the annotator may see
    (e.g. source document text); labels must not be put there.
    """

    if not annotator_id.strip():
        raise AnnotationError("annotator_id is required")

    def order(item: BenchmarkItem) -> str:
        return hashlib.sha256(f"{seed}:{annotator_id}:{item.item_id}".encode()).hexdigest()

    tasks = []
    for item in sorted(items, key=order):
        if any(
            annotator_key(annotation.annotator_id) == annotator_key(annotator_id)
            for annotation in item.annotations
        ):
            continue  # already judged by this annotator
        tasks.append(
            {
                "item_id": item.item_id,
                "question": item.question,
                "source_document_ids": list(item.source_document_ids),
                "context": dict((context or {}).get(item.item_id, {})),
                "judgement": {field: None for field in _JUDGEMENT_FIELDS},
            }
        )
    return {
        "schema": PACKET_SCHEMA,
        "annotator_id": annotator_id,
        "seed": seed,
        "instructions": (
            "Judge each item independently. Do not consult other annotators. "
            "verdict: PASS (usable as is), FIX (usable after the correction in notes), "
            "REJECT. should_refuse: true if the documents do not answer the question."
        ),
        "tasks": tasks,
    }


def merge_annotations(
    items: Sequence[BenchmarkItem], packets: Iterable[Mapping[str, Any]]
) -> list[BenchmarkItem]:
    """Items with the packets' judgements appended. Unfilled tasks are skipped."""

    order, by_id = _checked_inputs(items, operation="merge_annotations")
    for packet in packets:
        if packet.get("schema") != PACKET_SCHEMA:
            raise AnnotationError("not an annotation packet")
        annotator_id = str(packet.get("annotator_id") or "")
        if not annotator_id:
            raise AnnotationError("packet has no annotator_id")
        for task in packet.get("tasks") or []:
            judgement = task.get("judgement") or {}
            if judgement.get("verdict") is None:
                continue
            item = by_id.get(str(task.get("item_id")))
            if item is None:
                raise AnnotationError(f"unknown item {task.get('item_id')!r}")
            if any(
                annotator_key(a.annotator_id) == annotator_key(annotator_id)
                for a in item.annotations
            ):
                raise AnnotationError(f"{item.item_id}: {annotator_id} already annotated it")
            try:
                annotation = Annotation(
                    annotator_id=annotator_id,
                    verdict=judgement["verdict"],
                    should_refuse=judgement.get("should_refuse"),
                    answer_points=judgement.get("answer_points") or [],
                    evidence_chunk_ids=judgement.get("evidence_chunk_ids") or [],
                    phenomena=judgement.get("phenomena") or [],
                    notes=judgement.get("notes"),
                    annotated_at=datetime.now(UTC),
                    question_type=judgement.get("question_type"),
                    evidence_spans=judgement.get("evidence_spans"),
                )
            except ValueError as exc:
                raise AnnotationError(f"{item.item_id}: invalid judgement: {exc}") from exc
            item.annotations.append(annotation)
    return _checked_outputs(order, by_id, operation="merge_annotations")


def disagreeing_fields(item: BenchmarkItem) -> list[str]:
    return disagreeing_label_fields(item.annotations)


def adjudication_packet(items: Sequence[BenchmarkItem], adjudicator_id: str) -> dict[str, Any]:
    tasks = []
    for item in items:
        if item.adjudication is not None or not annotations_disagree(item.annotations):
            continue
        if annotator_key(adjudicator_id) in {
            annotator_key(a.annotator_id) for a in item.annotations
        }:
            raise AnnotationError(f"{item.item_id}: adjudicator also annotated this item")
        tasks.append(
            {
                "item_id": item.item_id,
                "question": item.question,
                "disagreeing_fields": disagreeing_fields(item),
                # B6-02-R: when the verdicts agree only the other fields are open;
                # the decision must repeat this verdict.
                "unanimous_verdict": unanimous_verdict(item.annotations),
                "annotations": [
                    annotation.model_dump(mode="json", exclude={"annotated_at"})
                    for annotation in item.annotations
                ],
                "decision": {"verdict": None, "rationale": None} | dict.fromkeys(_DECISION_FIELDS),
            }
        )
    return {"schema": ADJUDICATION_SCHEMA, "adjudicator_id": adjudicator_id, "tasks": tasks}


def apply_adjudications(
    items: Sequence[BenchmarkItem], packet: Mapping[str, Any]
) -> list[BenchmarkItem]:
    if packet.get("schema") != ADJUDICATION_SCHEMA:
        raise AnnotationError("not an adjudication packet")
    adjudicator_id = str(packet.get("adjudicator_id") or "")
    order, by_id = _checked_inputs(items, operation="apply_adjudications")
    for task in packet.get("tasks") or []:
        decision = task.get("decision") or {}
        if decision.get("verdict") is None:
            continue
        item = by_id.get(str(task.get("item_id")))
        if item is None:
            raise AnnotationError(f"unknown item {task.get('item_id')!r}")
        if item.adjudication is not None:
            raise AnnotationError(f"{item.item_id}: already adjudicated")
        resolved = [field for field in _DECISION_FIELDS if decision.get(field) is not None]
        try:
            adjudication = Adjudication(
                adjudicator_id=adjudicator_id,
                verdict=decision["verdict"],
                rationale=decision.get("rationale") or "",
                resolved_fields=resolved,
                adjudicated_at=datetime.now(UTC),
                **{field: decision[field] for field in resolved},
            )
        except ValueError as exc:
            raise AnnotationError(f"{item.item_id}: invalid decision: {exc}") from exc
        # The same record-integrity rule the schema applies to every item,
        # checked before the item is touched (round 6).
        integrity = annotation_integrity_errors(item.annotations, adjudication)
        if integrity:
            raise AnnotationError(f"{item.item_id}: {'; '.join(integrity)}")
        item.adjudication = adjudication
        _apply_labels(item, adjudication)
    # Every returned item, adjudicated or not, is re-validated (round 7).
    return _checked_outputs(order, by_id, operation="apply_adjudications")


def _apply_labels(item: BenchmarkItem, source: Annotation | Adjudication) -> None:
    """Copy the labels ``source`` gives onto ``item`` (unset labels are left alone)."""

    if source.should_refuse is not None:
        item.should_refuse = bool(source.should_refuse)
    if source.evidence_chunk_ids is not None:
        item.evidence_chunk_ids = sorted(str(value) for value in source.evidence_chunk_ids)
    if source.evidence_spans is not None:
        item.evidence_spans = [EvidenceSpan.model_validate(span) for span in source.evidence_spans]
    if source.question_type is not None:
        item.question_type = source.question_type
    if source.answer_points:
        item.expected_answer_points = [str(value) for value in source.answer_points]


def apply_consensus(items: Sequence[BenchmarkItem]) -> tuple[list[BenchmarkItem], list[str]]:
    """Copy agreed labels to items with >= 2 agreeing annotations.

    Every label the annotators agree on (refusal, evidence chunks and spans,
    question type, answer points) is copied. Returns the updated items and the
    ids that were changed. Disagreeing or unadjudicated items are untouched.
    """

    order, by_id = _checked_inputs(items, operation="apply_consensus")
    changed: list[str] = []
    for item_id in order:
        copy = by_id[item_id]
        if len(copy.annotations) >= 2 and not annotations_disagree(copy.annotations):
            before = [label_value(copy, field) for field in _DECISION_FIELDS]
            for annotation in copy.annotations:
                _apply_labels(copy, annotation)
            if [label_value(copy, field) for field in _DECISION_FIELDS] != before:
                changed.append(copy.item_id)
    return _checked_outputs(order, by_id, operation="apply_consensus"), changed
