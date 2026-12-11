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
# Manifests of sets that use the v2.1 optional fields (question_type, evidence
# spans, isolation keys). v2.0 items are valid v2.1 items.
SCHEMA_VERSION_V21 = "benchmark-v2.1"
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
    # Added in benchmark-v2.1 (Phase 2 research); additive, older items still load.
    COMPARISON = "comparison"
    SUBJECT = "subject"
    EXCEPTION = "exception"
    CONFLICT = "conflict"
    HARD_NEGATIVE = "hard_negative"
    COUNTERFACTUAL = "counterfactual"


class QuestionType(StrEnum):
    """What reasoning the question asks for (one primary type per item)."""

    FACT_LOOKUP = "fact_lookup"
    MULTI_EVIDENCE = "multi_evidence"
    COMPARISON = "comparison"
    TEMPORAL = "temporal"
    SUBJECT_IDENTIFICATION = "subject_identification"
    CONDITION = "condition"
    EXCEPTION = "exception"
    CONFLICT = "conflict"
    UNANSWERABLE = "unanswerable"


class ExpectedBehavior(StrEnum):
    """What a correct system does, beyond the binary ``should_refuse``.

    ``correct_premise``: the question presupposes something the evidence
    contradicts; a correct answer states the evidence and does not accept the
    premise. ``answer_with_uncertainty``: part of the question is answerable,
    the rest must be stated as not covered by the evidence.
    """

    ANSWER = "answer"
    REFUSE = "refuse"
    CORRECT_PREMISE = "correct_premise"
    ANSWER_WITH_UNCERTAINTY = "answer_with_uncertainty"


class AnswerabilityScope(StrEnum):
    """Against what text the answerability label was decided.

    ``excerpt``: the annotator saw only an excerpt of each source document, so
    "unanswerable" means "not in the excerpt" and must be re-checked against the
    full document before the item can be accepted.
    """

    FULL_DOCUMENT = "full_document"
    EXCERPT = "excerpt"


class EvidenceSpan(BaseModel):
    """A character span of a registered source document that supports the answer.

    ``start``/``end`` index the document text exactly as registered in the
    corpus (``app.benchmark.corpus``); ``quote`` must equal ``text[start:end]``,
    which ``verify_spans`` checks, so a span silently drifting after a corpus
    change is detected instead of misattributed.
    """

    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(min_length=1, max_length=128)
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    quote: str = Field(min_length=1, max_length=2000)

    @model_validator(mode="after")
    def _ordered(self) -> EvidenceSpan:
        if self.end <= self.start:
            raise ValueError("evidence span end must be after start")
        if self.end - self.start != len(self.quote):
            raise ValueError("evidence span length must equal the quote length")
        return self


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
    question_type: QuestionType | None = None
    evidence_spans: list[EvidenceSpan] | None = None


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
    # benchmark-v2.1 optional fields. They default to None (not []) so that
    # ``items_to_jsonl`` (exclude_none) serialises v2.0 items byte-identically
    # and existing manifests keep their hashes.
    question_type: QuestionType | None = None
    expected_behavior: ExpectedBehavior | None = None
    evidence_spans: list[EvidenceSpan] | None = None
    answerability_scope: AnswerabilityScope | None = None
    # Isolation keys (BENCHMARK_V2_SPEC section 4): items sharing a document
    # family (versions / revisions / interpretations of one policy) or a topic
    # are kept in one split when the splitter is asked to isolate by them.
    document_family: str | None = Field(default=None, min_length=1, max_length=128)
    topic: str | None = Field(default=None, min_length=1, max_length=64)
    # Earliest publication date among the item's source documents, YYYY-MM-DD.
    published_on: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")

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
        if self.expected_behavior is not None:
            refuses = self.expected_behavior is ExpectedBehavior.REFUSE
            if refuses != self.should_refuse:
                raise ValueError(
                    f"{self.item_id}: expected_behavior {self.expected_behavior.value} "
                    f"contradicts should_refuse={self.should_refuse}"
                )
        if (
            self.status is ItemStatus.ACCEPTED
            and self.answerability_scope is AnswerabilityScope.EXCERPT
            and self.should_refuse
        ):
            raise ValueError(
                f"{self.item_id}: an unanswerable label decided on an excerpt must be "
                "re-checked against the full document before the item is accepted"
            )
        if self.evidence_spans:
            span_documents = {span.document_id for span in self.evidence_spans}
            missing = span_documents - set(self.source_document_ids)
            if missing:
                raise ValueError(
                    f"{self.item_id}: evidence spans cite documents not in "
                    f"source_document_ids: {sorted(missing)}"
                )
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
            item.model_dump(mode="json", exclude_none=True),
            ensure_ascii=False,
            sort_keys=True,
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
