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
    BatchError,
    BenchmarkItem,
    EvidenceSpan,
    annotation_integrity_errors,
    annotations_disagree,
    annotator_key,
    checked_batch,
    checked_results,
    disagreeing_label_fields,
    label_value,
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
_LIST_LABELS = {
    "answer_points": str,
    "evidence_chunk_ids": str,
    "evidence_spans": dict,
    "phenomena": str,
}


class AnnotationError(BatchError):
    pass


# Round 7: merge_annotations, apply_adjudications and apply_consensus keep the
# batch contract of ``app.benchmark.schema.checked_batch`` / ``checked_results``;
# a packet that is not well formed is refused as a whole, before any item changes.


def _checked_inputs(
    items: Sequence[BenchmarkItem], *, operation: str
) -> tuple[list[str], dict[str, BenchmarkItem]]:
    return checked_batch(items, operation=operation, error=AnnotationError)


def _checked_outputs(
    order: Sequence[str], by_id: Mapping[str, BenchmarkItem], *, operation: str
) -> list[BenchmarkItem]:
    return checked_results(order, by_id, operation=operation, error=AnnotationError)


def _identity(value: object, what: str) -> str:
    if not isinstance(value, str) or not annotator_key(value):
        raise AnnotationError(f"{what} must be a non-blank string, got {value!r}")
    return value


def _packet_labels(
    labels: Mapping[str, Any], allowed_fields: Sequence[str], *, task: str
) -> dict[str, Any]:
    """Check external types before the historical record models can coerce them."""
    checked: dict[str, Any] = {}
    for field, value in labels.items():
        if field not in allowed_fields:
            raise AnnotationError(f"{task}: unexpected field {field!r}")
        if value is None:
            continue  # generated packet templates use null for an unset label
        if element_type := _LIST_LABELS.get(field):
            if not isinstance(value, list) or not all(
                isinstance(element, element_type) for element in value
            ):
                raise AnnotationError(f"{task}: {field} must be a list of {element_type.__name__}")
        elif not isinstance(value, bool if field == "should_refuse" else str):
            expected = "a boolean" if field == "should_refuse" else "a string"
            raise AnnotationError(f"{task}: {field} must be {expected}")
        if field == "evidence_spans":
            try:
                value = [EvidenceSpan.model_validate(span, strict=True) for span in value]
            except ValueError as exc:
                raise AnnotationError(f"{task}: invalid evidence_spans: {exc}") from exc
        checked[field] = value
    return checked


def _filled_tasks(
    packet: object, *, schema: str, id_field: str, label_field: str
) -> tuple[str, list[tuple[str, dict[str, Any]]]]:
    """The packet's identity and its filled tasks, after checking its whole shape."""

    kind = "annotation" if schema == PACKET_SCHEMA else "adjudication"
    allowed_fields = (
        _JUDGEMENT_FIELDS
        if schema == PACKET_SCHEMA
        else ("verdict", "rationale", *_DECISION_FIELDS)
    )
    if not isinstance(packet, Mapping) or packet.get("schema") != schema:
        raise AnnotationError(f"not an {kind} packet")
    identity = _identity(packet.get(id_field), id_field)
    tasks = packet.get("tasks", [])
    if not isinstance(tasks, list):
        raise AnnotationError(f"{kind} packet: tasks must be a list")
    filled = []
    for position, task in enumerate(tasks):
        if not isinstance(task, Mapping):
            raise AnnotationError(f"{kind} packet: task #{position} is not an object")
        item_id = task.get("item_id")
        if not isinstance(item_id, str) or not item_id.strip():
            raise AnnotationError(f"{kind} packet: task #{position} has no item_id")
        raw = task.get(label_field)
        if raw is None:
            continue
        if not isinstance(raw, Mapping):
            raise AnnotationError(f"{kind} packet: task #{position} {label_field} is not an object")
        labels = _packet_labels(raw, allowed_fields, task=f"{kind} packet: item {item_id!r}")
        if "verdict" in labels:
            filled.append((item_id, labels))
    return identity, filled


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

    _identity(annotator_id, "annotator_id")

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
    if isinstance(packets, str | bytes | Mapping) or not isinstance(packets, Iterable):
        raise AnnotationError("merge_annotations: packets must be a sequence of packets")
    checked = [
        _filled_tasks(
            packet, schema=PACKET_SCHEMA, id_field="annotator_id", label_field="judgement"
        )
        for packet in packets
    ]
    for annotator_id, tasks in checked:
        for item_id, judgement in tasks:
            item = by_id.get(item_id)
            if item is None:
                raise AnnotationError(f"unknown item {item_id!r}")
            if any(
                annotator_key(a.annotator_id) == annotator_key(annotator_id)
                for a in item.annotations
            ):
                raise AnnotationError(f"{item.item_id}: {annotator_id} already annotated it")
            try:
                annotation = Annotation(
                    annotator_id=annotator_id,
                    annotated_at=datetime.now(UTC),
                    **judgement,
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
    adjudicator_id, tasks = _filled_tasks(
        packet, schema=ADJUDICATION_SCHEMA, id_field="adjudicator_id", label_field="decision"
    )
    order, by_id = _checked_inputs(items, operation="apply_adjudications")
    for item_id, decision in tasks:
        item = by_id.get(item_id)
        if item is None:
            raise AnnotationError(f"unknown item {item_id!r}")
        if item.adjudication is not None:
            raise AnnotationError(f"{item.item_id}: already adjudicated")
        resolved = [field for field in _DECISION_FIELDS if field in decision]
        try:
            adjudication = Adjudication(
                adjudicator_id=adjudicator_id,
                resolved_fields=resolved,
                adjudicated_at=datetime.now(UTC),
                **decision,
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
        item.should_refuse = source.should_refuse
    if source.evidence_chunk_ids is not None:
        item.evidence_chunk_ids = sorted(source.evidence_chunk_ids)
    if source.evidence_spans is not None:
        item.evidence_spans = [EvidenceSpan.model_validate(span) for span in source.evidence_spans]
    if source.question_type is not None:
        item.question_type = source.question_type
    if source.answer_points:
        item.expected_answer_points = list(source.answer_points)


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
