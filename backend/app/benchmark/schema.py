"""Benchmark V2 item and manifest schema.

Design rules (see docs/v2/BENCHMARK_V2_SPEC.md):

* Every item states where it came from (``provenance``). Synthetic,
  LLM-generated and legacy-imported items are for development and regression
  only: the schema rejects them in the ``test`` split, so they can never be
  reported as independent human evaluation.
* ``test`` items must be ``accepted`` with at least two independent
  annotations; when annotators disagree an adjudication is required.
* Leakage-relevant structure is explicit: source documents, a
  ``template_family`` for generated questions and ``variant_of`` for
  perturbation families (paraphrase, negation, numeric change, ...).
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

SCHEMA_VERSION = "benchmark-v2.0"
FREEFORM_TEMPLATE = "freeform"


class Split(StrEnum):
    TRAIN = "train"
    DEV = "dev"
    TEST = "test"


class Provenance(StrEnum):
    HUMAN_AUTHORED = "human_authored"
    HUMAN_VERIFIED_DRAFT = "human_verified_draft"
    SYNTHETIC_AUTHOR_WRITTEN = "synthetic_author_written"
    LLM_GENERATED = "llm_generated"
    LEGACY_IMPORT = "legacy_import"


# Provenances that may never be used as independent test evidence.
NON_INDEPENDENT_PROVENANCE = frozenset(
    {
        Provenance.SYNTHETIC_AUTHOR_WRITTEN,
        Provenance.LLM_GENERATED,
        Provenance.LEGACY_IMPORT,
    }
)


class Phenomenon(StrEnum):
    EXPLICIT_FACT = "explicit_fact"
    PARAPHRASE = "paraphrase"
    NEGATION = "negation"
    NUMERIC_CHANGE = "numeric_change"
    ENTITY_SUBSTITUTION = "entity_substitution"
    MULTI_EVIDENCE = "multi_evidence"
    TEMPORAL = "temporal"
    UNANSWERABLE = "unanswerable"
    REGIONAL = "regional"
    LIST = "list"
    CONDITION = "condition"


class ItemStatus(StrEnum):
    CANDIDATE = "candidate"
    ACCEPTED = "accepted"
    REJECTED = "rejected"


class Annotation(BaseModel):
    """One annotator's independent judgement. ``annotator_id`` is pseudonymous."""

    model_config = ConfigDict(extra="forbid")

    annotator_id: str = Field(min_length=1, max_length=64)
    verdict: str = Field(pattern=r"^(PASS|FIX|REJECT)$")
    should_refuse: bool
    answer_points: list[str] = Field(default_factory=list)
    evidence_chunk_ids: list[str] = Field(default_factory=list)
    phenomena: list[Phenomenon] = Field(default_factory=list)
    notes: str | None = Field(default=None, max_length=2000)
    annotated_at: datetime | None = None


class Adjudication(BaseModel):
    model_config = ConfigDict(extra="forbid")

    adjudicator_id: str = Field(min_length=1, max_length=64)
    verdict: str = Field(pattern=r"^(PASS|FIX|REJECT)$")
    rationale: str = Field(min_length=1, max_length=4000)
    resolved_fields: list[str] = Field(default_factory=list)
    adjudicated_at: datetime | None = None


class BenchmarkItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")
    question: str = Field(min_length=1, max_length=4000)
    split: Split
    provenance: Provenance
    status: ItemStatus = ItemStatus.CANDIDATE
    should_refuse: bool
    expected_answer_points: list[str] = Field(default_factory=list)
    evidence_chunk_ids: list[str] = Field(default_factory=list)
    source_document_ids: list[str] = Field(default_factory=list)
    phenomena: list[Phenomenon] = Field(default_factory=list)
    template_family: str = Field(default=FREEFORM_TEMPLATE, min_length=1, max_length=128)
    variant_of: str | None = Field(default=None, max_length=128)
    annotations: list[Annotation] = Field(default_factory=list)
    adjudication: Adjudication | None = None
    legacy: dict[str, Any] = Field(default_factory=dict)
    notes: str | None = Field(default=None, max_length=4000)

    @model_validator(mode="after")
    def enforce_split_rules(self) -> BenchmarkItem:
        if self.split is Split.TEST:
            if self.provenance in NON_INDEPENDENT_PROVENANCE:
                raise ValueError(
                    f"{self.item_id}: {self.provenance.value} items are dev/regression only "
                    "and cannot be placed in the test split"
                )
            if self.status is not ItemStatus.ACCEPTED:
                raise ValueError(f"{self.item_id}: test items must be accepted")
            if len({a.annotator_id for a in self.annotations}) < 2:
                raise ValueError(f"{self.item_id}: test items need two independent annotators")
            if annotations_disagree(self.annotations) and self.adjudication is None:
                raise ValueError(f"{self.item_id}: annotator disagreement requires adjudication")
        if self.status is ItemStatus.ACCEPTED:
            if not self.should_refuse and not self.evidence_chunk_ids:
                raise ValueError(f"{self.item_id}: answerable items need evidence_chunk_ids")
            if self.should_refuse and Phenomenon.UNANSWERABLE not in self.phenomena:
                raise ValueError(f"{self.item_id}: should_refuse items must be tagged unanswerable")
        if self.variant_of == self.item_id:
            raise ValueError(f"{self.item_id}: an item cannot be a variant of itself")
        return self


def annotations_disagree(annotations: list[Annotation]) -> bool:
    if len(annotations) < 2:
        return False
    keys = {
        (
            annotation.verdict,
            annotation.should_refuse,
            tuple(sorted(annotation.evidence_chunk_ids)),
        )
        for annotation in annotations
    }
    return len(keys) > 1


class BenchmarkManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    benchmark_id: str = Field(min_length=1, max_length=128)
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    status: str = Field(min_length=1, max_length=64)
    items_file: str
    items_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    item_count: int = Field(ge=0)
    counts: dict[str, dict[str, int]] = Field(default_factory=dict)
    parent: str | None = None
    created_at: datetime
    description: str = ""
    changelog: list[str] = Field(default_factory=list)


def items_to_jsonl(items: list[BenchmarkItem]) -> str:
    return "".join(
        json.dumps(
            item.model_dump(mode="json", exclude_none=True), ensure_ascii=False, sort_keys=True
        )
        + "\n"
        for item in items
    )


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_items(text: str) -> list[BenchmarkItem]:
    items: list[BenchmarkItem] = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            items.append(BenchmarkItem.model_validate_json(line))
        except ValueError as exc:
            raise ValueError(f"line {line_number}: {exc}") from exc
    return items


def manifest_counts(items: list[BenchmarkItem]) -> dict[str, dict[str, int]]:
    counts: dict[str, dict[str, int]] = {
        "split": {},
        "provenance": {},
        "status": {},
        "phenomenon": {},
    }
    for item in items:
        for key, value in (
            ("split", item.split.value),
            ("provenance", item.provenance.value),
            ("status", item.status.value),
        ):
            counts[key][value] = counts[key].get(value, 0) + 1
        for phenomenon in item.phenomena:
            counts["phenomenon"][phenomenon.value] = (
                counts["phenomenon"].get(phenomenon.value, 0) + 1
            )
    return {key: dict(sorted(value.items())) for key, value in counts.items()}
