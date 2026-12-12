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
import unicodedata
from collections.abc import Hashable, Iterable, Mapping
from datetime import date, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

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
    corpus (``app.benchmark.corpus``). The span is pinned by ``quote`` (must
    equal ``text[start:end]``), by ``quote_sha256`` (the sha256 of that text),
    or by both; ``verify_spans`` checks whichever is present, so a span
    silently drifting after a corpus change is detected instead of
    misattributed. Sets published while their corpus text is an external
    input carry only ``quote_sha256`` (B6-01); ``hydrate_spans`` restores the
    quote from the hash-checked corpus.
    """

    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(min_length=1, max_length=128)
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    quote: str | None = Field(default=None, min_length=1, max_length=2000)
    quote_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _ordered(self) -> EvidenceSpan:
        if self.end <= self.start:
            raise ValueError("evidence span end must be after start")
        if self.quote is None and self.quote_sha256 is None:
            raise ValueError("evidence span needs a quote or a quote_sha256")
        if self.quote is not None:
            if self.end - self.start != len(self.quote):
                raise ValueError("evidence span length must equal the quote length")
            if self.quote_sha256 is not None and sha256_text(self.quote) != self.quote_sha256:
                raise ValueError("evidence span quote does not match quote_sha256")
        return self

    def redacted(self) -> EvidenceSpan:
        """The same span pinned by hash only (no verbatim text)."""

        digest = self.quote_sha256 or sha256_text(self.quote or "")
        return EvidenceSpan(
            document_id=self.document_id, start=self.start, end=self.end, quote_sha256=digest
        )


class ItemStatus(StrEnum):
    CANDIDATE = "candidate"
    ACCEPTED = "accepted"
    REJECTED = "rejected"


class Annotation(BaseModel):
    """One annotator's independent judgement. ``annotator_id`` is pseudonymous."""

    model_config = ConfigDict(extra="forbid")

    annotator_id: str = Field(min_length=1, max_length=64)

    @field_validator("annotator_id")
    @classmethod
    def _annotator_id_names_someone(cls, value: str) -> str:
        return _named_identity(value)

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
    """An independent adjudicator's decision on a disagreeing item.

    The decided label values are recorded here (not only on the item), so the
    promotion rules can check that the item's final labels are exactly what
    an annotator consensus or this adjudication supports.
    """

    model_config = ConfigDict(extra="forbid")

    adjudicator_id: str = Field(min_length=1, max_length=64)

    @field_validator("adjudicator_id")
    @classmethod
    def _adjudicator_id_names_someone(cls, value: str) -> str:
        return _named_identity(value)

    verdict: str = Field(pattern=r"^(PASS|FIX|REJECT)$")
    rationale: str = Field(min_length=1, max_length=4000)
    resolved_fields: list[str] = Field(default_factory=list)
    adjudicated_at: datetime | None = None
    should_refuse: bool | None = None
    evidence_chunk_ids: list[str] | None = None
    evidence_spans: list[EvidenceSpan] | None = None
    question_type: QuestionType | None = None
    answer_points: list[str] | None = None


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
        if self.published_on is not None:
            parse_iso_date(self.published_on, what=f"{self.item_id}: published_on")
        # One rule set for every entry point: the constructor, ``load_items``
        # (direct JSON), the CLI and the annotation workflow all end here.
        errors = item_rule_errors(self)
        if errors:
            raise ValueError("; ".join(errors))
        if self.status is ItemStatus.ACCEPTED:
            if not self.should_refuse and not (self.evidence_chunk_ids or self.evidence_spans):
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


def parse_iso_date(value: str, *, what: str = "date") -> date:
    """Strict YYYY-MM-DD with calendar validation (2024-02-30 is rejected)."""

    if len(value) != 10 or value[4] != "-" or value[7] != "-":
        raise ValueError(f"{what} must be YYYY-MM-DD, got {value!r}")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{what} is not a calendar date: {value!r}") from exc


# Labels every annotator judges; an item's final value for each must be backed
# by the annotators' agreement or by an independent adjudication.
LABEL_FIELDS = (
    "verdict",
    "should_refuse",
    "evidence_chunk_ids",
    "evidence_spans",
    "question_type",
    "answer_points",
)


def _span_key(spans: list[EvidenceSpan] | None) -> frozenset[tuple[str, int, int]] | None:
    if spans is None:
        return None
    return frozenset((span.document_id, span.start, span.end) for span in spans)


def _points_key(points: list[str] | None) -> tuple[str, ...] | None:
    if not points:
        return None
    return tuple(sorted(" ".join(point.split()) for point in points))


def label_value(source: Annotation | Adjudication | BenchmarkItem, field: str) -> Hashable:
    """Comparable value of one label; ``None`` means "not given"."""

    if field == "verdict":
        return getattr(source, "verdict", None)
    if field == "should_refuse":
        return source.should_refuse
    if field == "evidence_chunk_ids":
        chunks = source.evidence_chunk_ids
        return None if chunks is None else frozenset(chunks)
    if field == "evidence_spans":
        return _span_key(source.evidence_spans)
    if field == "question_type":
        return source.question_type
    if field == "answer_points":
        points = (
            source.expected_answer_points
            if isinstance(source, BenchmarkItem)
            else source.answer_points
        )
        return _points_key(points)
    raise KeyError(field)


def disagreeing_label_fields(annotations: list[Annotation]) -> list[str]:
    """Label fields on which annotators who gave a value disagree."""

    if len(annotations) < 2:
        return []
    fields = []
    for field in LABEL_FIELDS:
        given = {label_value(a, field) for a in annotations} - {None}
        if len(given) > 1:
            fields.append(field)
    return fields


def annotations_disagree(annotations: list[Annotation]) -> bool:
    return bool(disagreeing_label_fields(annotations))


def unanimous_verdict(annotations: list[Annotation]) -> str | None:
    """The verdict every annotator gave, or ``None`` when the verdicts differ.

    Verdict agreement is judged on the verdict alone: a disagreement on another
    label field (answer points, evidence, ...) leaves a unanimous verdict
    unanimous, so it can never open the verdict to adjudication (B6-02-R).
    """

    verdicts = {a.verdict for a in annotations}
    return next(iter(verdicts)) if len(verdicts) == 1 else None


def adjudication_verdict_error(
    annotations: list[Annotation], adjudicated_verdict: str
) -> str | None:
    """Why an adjudicated verdict is not allowed (``None``: it is).

    An adjudicator decides a verdict only when the annotators' verdicts differ;
    when they agree, the adjudicator may settle other disputed fields but must
    keep that verdict.
    """

    unanimous = unanimous_verdict(annotations)
    if unanimous is not None and adjudicated_verdict != unanimous:
        return (
            f"an adjudication cannot overturn a unanimous verdict "
            f"(annotators: {unanimous}, adjudication: {adjudicated_verdict})"
        )
    return None


def annotator_key(name: str) -> str:
    """The identity an annotator or adjudicator id stands for.

    Ids are compared after NFKC normalisation, removal of invisible format
    characters (Unicode category Cf: zero-width space and joiners, soft hyphen,
    byte-order mark), whitespace collapsing and case folding, so ``"alice"``,
    ``"Alice"``, ``"alice "`` and ``"al\u200bice"`` are one person: a spelling
    variant can neither pass as a second independent annotator nor as an
    independent adjudicator. The stored id is kept as written.

    Distinct visible characters stay distinct: a Cyrillic ``"\u0430"`` or an accented
    ``"a\u0301"`` is a different id, as it would be to a human reader (no confusable
    or homoglyph table is applied).
    """

    visible = "".join(
        char for char in unicodedata.normalize("NFKC", name) if unicodedata.category(char) != "Cf"
    )
    return " ".join(visible.split()).casefold()


def _named_identity(value: str) -> str:
    if not annotator_key(value):
        raise ValueError("an annotator or adjudicator id must name someone (not blank)")
    return value


def annotation_integrity_errors(
    annotations: list[Annotation], adjudication: Adjudication | None
) -> list[str]:
    """Why the annotation and adjudication records contradict themselves.

    These rules are about the records, not about promotion, so they hold for
    every item whatever its split or status (round 6): a ``dev`` candidate or
    a rejected item may be unannotated or half-annotated, but the records it
    does carry must be coherent.

    * One judgement per annotator (``merge_annotations`` refuses a second one);
      ids are compared through :func:`annotator_key`.
    * An adjudication settles annotations: it needs at least one to settle.
    * The adjudicator is independent: not one of the item's annotators.
    * The adjudication keeps a unanimous verdict; only a real verdict split
      lets the adjudicator decide the verdict (B6-02-R).

    Empty means coherent. One rule for the constructor, ``load_items``, the
    CLI ``check`` and the ``apply-adjudications`` workflow.
    """

    errors: list[str] = []
    annotators = [annotator_key(a.annotator_id) for a in annotations]
    if len(set(annotators)) != len(annotators):
        errors.append("an annotator judged the item more than once")
    if adjudication is None:
        return errors
    if not annotations:
        errors.append("an adjudication needs the annotations it settles")
        return errors
    if annotator_key(adjudication.adjudicator_id) in annotators:
        errors.append("the adjudicator must not be one of the item's annotators")
    verdict_error = adjudication_verdict_error(annotations, adjudication.verdict)
    if verdict_error is not None:
        errors.append(verdict_error)
    return errors


def is_promotion(item: BenchmarkItem) -> bool:
    """The item claims ``accepted`` status or a place in ``test``."""

    return item.status is ItemStatus.ACCEPTED or item.split is Split.TEST


def promotion_errors(item: BenchmarkItem) -> list[str]:
    """Why ``item`` may not be ``accepted`` or placed in ``test`` (empty: it may).

    Only checked when the item claims either (:func:`is_promotion`); the
    record-integrity rules of :func:`annotation_integrity_errors` are separate
    and apply to every item (:func:`item_rule_errors` runs both).

    * Non-independent provenance (synthetic, LLM-generated, legacy) never
      enters ``test``; ``test`` items must be ``accepted``.
    * ``accepted`` needs two distinct annotators.
    * Any disagreement on a label field needs an adjudication that decides it.
    * The final verdict (consensus or adjudication) must not be REJECT: a
      unanimous REJECT stays a recorded, rejected candidate.
    * Every final label of the item (refusal, evidence chunks, evidence spans,
      question type, answer points) must equal the consensus or adjudicated
      value; a label no annotator or adjudicator gave is not supported.
    """

    errors: list[str] = []
    prefix = f"{item.item_id}:"
    if item.split is Split.TEST:
        if item.provenance in NON_INDEPENDENT_PROVENANCE:
            errors.append(
                f"{prefix} {item.provenance.value} items are dev/regression only "
                "and cannot be placed in the test split"
            )
        if item.status is not ItemStatus.ACCEPTED:
            errors.append(f"{prefix} test items must be accepted")
    if not is_promotion(item):
        return errors
    annotations = item.annotations
    annotators = {annotator_key(a.annotator_id) for a in annotations}
    if len(annotators) < 2:
        errors.append(f"{prefix} accepted and test items need two independent annotators")
        return errors
    disagreement = disagreeing_label_fields(annotations)
    adjudication = item.adjudication
    if disagreement and adjudication is None:
        errors.append(
            f"{prefix} annotator disagreement requires adjudication ({', '.join(disagreement)})"
        )
        return errors
    final_verdict = adjudication.verdict if adjudication is not None else annotations[0].verdict
    if final_verdict == "REJECT":
        errors.append(f"{prefix} the final verdict is REJECT")
    for field in LABEL_FIELDS[1:]:
        decided = None if adjudication is None else label_value(adjudication, field)
        if decided is not None:
            supported = decided
        elif field in disagreement:
            errors.append(f"{prefix} adjudication does not decide the disputed {field}")
            continue
        else:
            given = {label_value(a, field) for a in annotations} - {None}
            supported = next(iter(given)) if given else None
        actual = label_value(item, field)
        if field == "evidence_chunk_ids" and not actual and supported is None:
            continue
        if actual != supported:
            errors.append(f"{prefix} final {field} is not the consensus or adjudicated value")
    return errors


def item_rule_errors(item: BenchmarkItem) -> list[str]:
    """Every annotation rule ``item`` breaks: record integrity (always) and
    promotion (when it claims ``accepted`` or ``test``)."""

    prefix = f"{item.item_id}:"
    integrity = [
        f"{prefix} {error}"
        for error in annotation_integrity_errors(item.annotations, item.adjudication)
    ]
    return integrity + promotion_errors(item)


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


def revalidated(item: BenchmarkItem) -> BenchmarkItem:
    """Run every validator again (``model_copy`` and attribute writes skip them)."""

    return BenchmarkItem.model_validate(item.model_dump(mode="json"))


class BatchError(ValueError):
    """A batch operation refused its input, or would have returned an invalid item."""


# Round 7: the contract every batch operation over items keeps (annotation
# merge, adjudication and consensus; span redaction and hydration; split
# assignment).
#
# * Precondition: the input is a sequence of items, every item passes the schema
#   and the record-integrity rules again (``revalidated``), and item ids are
#   unique. One invalid input refuses the whole batch; there is no partial result.
# * Postcondition: every returned item - changed or not - is the result of
#   ``revalidated``; the result has the input's ids in the input's order.
# * The input items are never modified: the operation works on the fresh copies
#   ``revalidated`` returns.
_REVALIDATION_ERRORS = (ValueError, TypeError, AttributeError, KeyError)


def checked_batch(
    items: Iterable[BenchmarkItem], *, operation: str, error: type[BatchError] = BatchError
) -> tuple[list[str], dict[str, BenchmarkItem]]:
    """Fresh, re-validated copies of ``items`` by id, and their order."""

    if isinstance(items, str | bytes | Mapping) or not isinstance(items, Iterable):
        raise error(f"{operation}: expected a sequence of items, got {type(items).__name__}")
    order: list[str] = []
    by_id: dict[str, BenchmarkItem] = {}
    for position, item in enumerate(items):
        try:
            checked = revalidated(item)
        except _REVALIDATION_ERRORS as exc:
            name = getattr(item, "item_id", f"#{position}")
            raise error(f"{operation}: input item {name} is invalid: {exc}") from exc
        if checked.item_id in by_id:
            raise error(f"{operation}: item {checked.item_id} appears more than once")
        order.append(checked.item_id)
        by_id[checked.item_id] = checked
    return order, by_id


def checked_results(
    order: Iterable[str],
    by_id: Mapping[str, BenchmarkItem],
    *,
    operation: str,
    error: type[BatchError] = BatchError,
) -> list[BenchmarkItem]:
    """Every item of the result, re-validated, in the input's order."""

    result = []
    for item_id in order:
        try:
            result.append(revalidated(by_id[item_id]))
        except _REVALIDATION_ERRORS as exc:
            raise error(f"{operation}: {item_id} would be invalid: {exc}") from exc
    return result


def items_to_jsonl(items: list[BenchmarkItem]) -> str:
    """Serialise items, re-validating each so no write path skips promotion checks."""

    lines = []
    for item in items:
        try:
            checked = revalidated(item)
        except ValueError as exc:
            raise ValueError(f"{item.item_id}: refusing to write an invalid item: {exc}") from exc
        lines.append(
            json.dumps(
                checked.model_dump(mode="json", exclude_none=True),
                ensure_ascii=False,
                sort_keys=True,
            )
            + "\n"
        )
    return "".join(lines)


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
