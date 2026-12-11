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
    annotations_disagree,
)

PACKET_SCHEMA = "odirag-annotation-packet-v1"
ADJUDICATION_SCHEMA = "odirag-adjudication-packet-v1"
_JUDGEMENT_FIELDS = (
    "verdict",
    "should_refuse",
    "answer_points",
    "evidence_chunk_ids",
    "phenomena",
    "notes",
)


class AnnotationError(ValueError):
    pass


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
        if any(annotation.annotator_id == annotator_id for annotation in item.annotations):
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

    by_id = {item.item_id: item.model_copy(deep=True) for item in items}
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
            if any(a.annotator_id == annotator_id for a in item.annotations):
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
                )
            except ValueError as exc:
                raise AnnotationError(f"{item.item_id}: invalid judgement: {exc}") from exc
            item.annotations.append(annotation)
    return [by_id[item.item_id] for item in items]


def disagreeing_fields(item: BenchmarkItem) -> list[str]:
    annotations = item.annotations
    if len(annotations) < 2:
        return []
    fields = []
    if len({a.verdict for a in annotations}) > 1:
        fields.append("verdict")
    if len({a.should_refuse for a in annotations}) > 1:
        fields.append("should_refuse")
    if len({frozenset(a.evidence_chunk_ids) for a in annotations}) > 1:
        fields.append("evidence_chunk_ids")
    return fields


def adjudication_packet(items: Sequence[BenchmarkItem], adjudicator_id: str) -> dict[str, Any]:
    tasks = []
    for item in items:
        if item.adjudication is not None or not annotations_disagree(item.annotations):
            continue
        if adjudicator_id in {a.annotator_id for a in item.annotations}:
            raise AnnotationError(f"{item.item_id}: adjudicator also annotated this item")
        tasks.append(
            {
                "item_id": item.item_id,
                "question": item.question,
                "disagreeing_fields": disagreeing_fields(item),
                "annotations": [
                    annotation.model_dump(mode="json", exclude={"annotated_at"})
                    for annotation in item.annotations
                ],
                "decision": {
                    "verdict": None,
                    "rationale": None,
                    "should_refuse": None,
                    "evidence_chunk_ids": None,
                    "answer_points": None,
                },
            }
        )
    return {"schema": ADJUDICATION_SCHEMA, "adjudicator_id": adjudicator_id, "tasks": tasks}


def apply_adjudications(
    items: Sequence[BenchmarkItem], packet: Mapping[str, Any]
) -> list[BenchmarkItem]:
    if packet.get("schema") != ADJUDICATION_SCHEMA:
        raise AnnotationError("not an adjudication packet")
    adjudicator_id = str(packet.get("adjudicator_id") or "")
    by_id = {item.item_id: item.model_copy(deep=True) for item in items}
    for task in packet.get("tasks") or []:
        decision = task.get("decision") or {}
        if decision.get("verdict") is None:
            continue
        item = by_id.get(str(task.get("item_id")))
        if item is None:
            raise AnnotationError(f"unknown item {task.get('item_id')!r}")
        if item.adjudication is not None:
            raise AnnotationError(f"{item.item_id}: already adjudicated")
        if adjudicator_id in {a.annotator_id for a in item.annotations}:
            raise AnnotationError(f"{item.item_id}: adjudicator also annotated this item")
        resolved = []
        for field in ("should_refuse", "evidence_chunk_ids", "answer_points"):
            if decision.get(field) is not None:
                resolved.append(field)
        try:
            item.adjudication = Adjudication(
                adjudicator_id=adjudicator_id,
                verdict=decision["verdict"],
                rationale=decision.get("rationale") or "",
                resolved_fields=resolved,
                adjudicated_at=datetime.now(UTC),
            )
        except ValueError as exc:
            raise AnnotationError(f"{item.item_id}: invalid decision: {exc}") from exc
        if decision.get("should_refuse") is not None:
            item.should_refuse = bool(decision["should_refuse"])
        if decision.get("evidence_chunk_ids") is not None:
            item.evidence_chunk_ids = [str(v) for v in decision["evidence_chunk_ids"]]
        if decision.get("answer_points") is not None:
            item.expected_answer_points = [str(v) for v in decision["answer_points"]]
    return [by_id[item.item_id] for item in items]


def apply_consensus(items: Sequence[BenchmarkItem]) -> tuple[list[BenchmarkItem], list[str]]:
    """Copy agreed labels to items with >= 2 agreeing annotations.

    Returns the updated items and the ids that were changed.
    """

    updated: list[BenchmarkItem] = []
    changed: list[str] = []
    for item in items:
        copy = item.model_copy(deep=True)
        if len(copy.annotations) >= 2 and not annotations_disagree(copy.annotations):
            first = copy.annotations[0]
            before = (copy.should_refuse, list(copy.evidence_chunk_ids))
            copy.should_refuse = first.should_refuse
            copy.evidence_chunk_ids = sorted(first.evidence_chunk_ids)
            if (copy.should_refuse, copy.evidence_chunk_ids) != before:
                changed.append(copy.item_id)
        updated.append(copy)
    return updated, changed
