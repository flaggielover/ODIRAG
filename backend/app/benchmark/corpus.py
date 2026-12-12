"""Traceable source-document registry for Benchmark V2 candidate data.

Every document an evaluation item is written from is registered with:

* where it came from (URL, publisher, document number, publication date);
* what kind of document it is, and therefore what the reuse basis is;
* exactly which text was seen (``content_sha256`` over the registered text and
  whether that text is the full document or an excerpt);
* the corpus version it belongs to (a hash over every document's id and
  content hash, so two corpora with the same version are byte-identical).

Licensing is recorded as an *assessment that needs review*, never as a legal
conclusion. Article 5 of the PRC Copyright Law excludes "laws, regulations,
resolutions, decisions and orders of state organs, and other documents of a
legislative, administrative or judicial nature" from copyright protection; a
normative document or administrative notice is therefore a *candidate* for
that exclusion. Policy interpretations, interviews, news reports and standards
are not obviously covered and are marked ``needs_review``.

Three questions are kept apart (B6-01). *Publicly accessible* (a page answered),
*source verified* (the registered text was compared with that page) and *has a
redistribution basis* (someone with authority approved republishing it) are
separate fields with separate verification records. A government page being
reachable is not permission to redistribute its text, and an automatic Article 5
assessment is a candidate basis, not an approval. ``release_blockers`` is the
gate: a document may be published with the repository only when every one of
them is cleared by a recorded check. Until then the text is an external input
(see ``load_external_corpus``) and only non-sensitive metadata is committed.

Evidence spans (``EvidenceSpan``) index the registered text. ``verify_spans``
re-checks every span against the corpus, so an item whose evidence no longer
matches its document is reported instead of being silently misattributed.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.benchmark.schema import (
    BatchError,
    BenchmarkItem,
    checked_batch,
    checked_results,
    parse_iso_date,
)

CORPUS_SCHEMA_VERSION = "benchmark-corpus-v1"


class DocumentKind(StrEnum):
    NORMATIVE_DOCUMENT = "normative_document"  # 办法 / 规定 / 细则 / 意见 / 方案 issued as such
    ADMINISTRATIVE_NOTICE = "administrative_notice"  # 通知 / 公告 / 名单
    INTERPRETATION = "interpretation"  # 政策解读 / 答记者问 / 访谈
    NEWS_REPORT = "news_report"
    STANDARD = "standard"  # 地方标准 DB51/T ...
    UNKNOWN = "unknown"


class LicenseStatus(StrEnum):
    STATUTORY_EXCLUSION_CANDIDATE = "statutory_exclusion_candidate"
    NEEDS_REVIEW = "needs_review"
    RESTRICTED = "restricted"


class ContentScope(StrEnum):
    FULL = "full"
    EXCERPT = "excerpt"


ARTICLE_5_BASIS = (
    "《中华人民共和国著作权法》第五条：法律、法规，国家机关的决议、决定、命令和其他具有立法、"
    "行政、司法性质的文件不适用该法。本条目是否属于该类文件为自动候选判断，须法务确认。"
)
NEEDS_REVIEW_BASIS = (
    "政策解读、访谈、新闻稿、标准等不当然属于著作权法第五条所列文件；复用前须确认来源网站的"
    "使用条款或取得授权。"
)


class DateStatus(StrEnum):
    """How far ``published_on`` can be trusted."""

    VERIFIED = "verified"  # compared with the source page; needs a ``date`` record
    UNVERIFIED = "unverified"  # copied from an upstream file, never checked
    UNCERTAIN = "uncertain"  # the sources disagree or only a month/year is known


class AccessStatus(StrEnum):
    """Was the source URL reachable? Says nothing about the text or reuse."""

    NOT_CHECKED = "not_checked"
    REACHABLE = "reachable"
    UNREACHABLE = "unreachable"


class SourceVerification(StrEnum):
    """Was the registered text compared with the source page?"""

    UNVERIFIED = "unverified"
    MATCHED = "matched"
    MISMATCHED = "mismatched"


class RedistributionStatus(StrEnum):
    """May the text be republished? Only ``approved`` clears the release gate."""

    NOT_ASSESSED = "not_assessed"
    CANDIDATE_BASIS = "candidate_basis"  # an automatic assessment, e.g. Article 5
    APPROVED = "approved"  # a named person with authority signed off
    DENIED = "denied"


class SensitivityReview(StrEnum):
    NOT_REVIEWED = "not_reviewed"
    AUTOMATED_SCAN_ONLY = "automated_scan_only"  # patterns only; not a review
    REVIEWED_CLEAR = "reviewed_clear"
    REVIEWED_FLAGGED = "reviewed_flagged"


VerificationCheck = Literal["access", "source_match", "date", "redistribution", "sensitivity"]


class VerificationRecord(BaseModel):
    """One check actually performed on one document, by whom, how and when."""

    model_config = ConfigDict(extra="forbid")

    check: VerificationCheck
    result: str = Field(min_length=1, max_length=64)
    checked_at: datetime
    checker: str = Field(min_length=1, max_length=128)
    method: str = Field(min_length=1, max_length=500)
    evidence: str | None = Field(default=None, max_length=2000)


AUTOMATED_CHECKERS = frozenset({"automated", "automated-scan", "script"})


class DocumentMetadata(BaseModel):
    """Everything registered about a document except its text.

    This is what the repository may carry for a document whose text has not
    cleared ``release_blockers``: identity, provenance, governance state and
    the hash that pins the external text.
    """

    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(min_length=1, max_length=128)
    title: str | None = Field(default=None, max_length=500)
    source_url: str | None = Field(default=None, max_length=2000)
    publisher: str | None = Field(default=None, max_length=500)
    document_number: str | None = Field(default=None, max_length=128)
    published_on: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    region: str | None = Field(default=None, max_length=64)
    document_kind: DocumentKind = DocumentKind.UNKNOWN
    license_status: LicenseStatus = LicenseStatus.NEEDS_REVIEW
    license_basis: str = Field(default=NEEDS_REVIEW_BASIS, min_length=1, max_length=2000)
    content_scope: ContentScope
    content_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    char_count: int = Field(ge=1)
    retrieved_from: str = Field(min_length=1, max_length=500)
    retrieved_at: datetime | None = None
    document_family: str | None = Field(default=None, max_length=128)
    topic: str | None = Field(default=None, max_length=64)
    notes: str | None = Field(default=None, max_length=2000)
    # Governance (B6-01). Defaults are the honest "nothing has been checked".
    published_on_status: DateStatus = DateStatus.UNVERIFIED
    access_status: AccessStatus = AccessStatus.NOT_CHECKED
    source_verification: SourceVerification = SourceVerification.UNVERIFIED
    redistribution_status: RedistributionStatus = RedistributionStatus.NOT_ASSESSED
    redistribution_basis: str | None = Field(default=None, max_length=2000)
    redistribution_approved_by: str | None = Field(default=None, max_length=128)
    sensitivity_review: SensitivityReview = SensitivityReview.NOT_REVIEWED
    verification_records: list[VerificationRecord] = Field(default_factory=list)

    @model_validator(mode="after")
    def _governance_is_backed_by_records(self) -> DocumentMetadata:
        if self.published_on is not None:
            parse_iso_date(self.published_on, what=f"{self.document_id}: published_on")
        problems = governance_errors(self)
        if problems:
            raise ValueError(f"{self.document_id}: " + "; ".join(problems))
        return self


class SourceDocument(DocumentMetadata):
    text: str = Field(min_length=1)

    @model_validator(mode="after")
    def _content_matches_hash(self) -> SourceDocument:
        if sha256_text(self.text) != self.content_sha256:
            raise ValueError(f"{self.document_id}: content_sha256 does not match the text")
        if len(self.text) != self.char_count:
            raise ValueError(f"{self.document_id}: char_count does not match the text")
        return self

    def metadata(self) -> DocumentMetadata:
        return DocumentMetadata.model_validate(self.model_dump(exclude={"text"}))


def _records(document: DocumentMetadata, check: str) -> list[VerificationRecord]:
    return [record for record in document.verification_records if record.check == check]


def governance_errors(document: DocumentMetadata) -> list[str]:
    """A status other than "not checked" must be backed by a recorded check."""

    errors: list[str] = []
    if document.published_on_status is DateStatus.VERIFIED:
        if document.published_on is None:
            errors.append("a verified date needs published_on")
        if not _records(document, "date"):
            errors.append("published_on_status=verified needs a date verification record")
    if document.access_status is not AccessStatus.NOT_CHECKED and not _records(document, "access"):
        errors.append(f"access_status={document.access_status.value} needs an access record")
    if document.source_verification is not SourceVerification.UNVERIFIED and not _records(
        document, "source_match"
    ):
        errors.append(
            f"source_verification={document.source_verification.value} needs a "
            "source_match record"
        )
    if document.redistribution_status is RedistributionStatus.APPROVED:
        if not document.redistribution_basis:
            errors.append("redistribution approval needs a redistribution_basis")
        if not document.redistribution_approved_by:
            errors.append("redistribution approval needs redistribution_approved_by")
        approvals = [
            record
            for record in _records(document, "redistribution")
            if record.checker == document.redistribution_approved_by
        ]
        if not approvals:
            errors.append("redistribution approval needs a record signed by the approver")
    if document.sensitivity_review in {
        SensitivityReview.REVIEWED_CLEAR,
        SensitivityReview.REVIEWED_FLAGGED,
    }:
        human = [
            record
            for record in _records(document, "sensitivity")
            if record.checker not in AUTOMATED_CHECKERS
        ]
        if not human:
            errors.append("a sensitivity review needs a record by a human reviewer")
    return errors


def release_blockers(document: DocumentMetadata) -> list[str]:
    """Why this document's text may not be published with the repository.

    Empty means releasable. Each condition is independent: a reachable page
    whose text matched is still blocked without a redistribution approval, and
    an approval is still blocked while the text has not been compared with
    its source or reviewed for personal information.
    """

    blockers: list[str] = []
    if document.access_status is not AccessStatus.REACHABLE:
        blockers.append(f"source access {document.access_status.value}")
    if document.source_verification is not SourceVerification.MATCHED:
        blockers.append(f"source text {document.source_verification.value}")
    if document.redistribution_status is not RedistributionStatus.APPROVED:
        blockers.append(f"redistribution {document.redistribution_status.value}")
    if document.sensitivity_review is not SensitivityReview.REVIEWED_CLEAR:
        blockers.append(f"sensitivity {document.sensitivity_review.value}")
    if not document.publisher:
        blockers.append("publisher missing")
    if document.retrieved_at is None:
        blockers.append("retrieved_at missing")
    return blockers


class CorpusManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = CORPUS_SCHEMA_VERSION
    corpus_id: str = Field(min_length=1, max_length=128)
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    corpus_version: str = Field(min_length=1)
    documents_file: str
    documents_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    document_count: int = Field(ge=0)
    counts: dict[str, dict[str, int]] = Field(default_factory=dict)
    created_at: datetime
    description: str = ""
    limitations: list[str] = Field(default_factory=list)
    # B6-01: where the text lives. ``external_input`` means ``documents_file``
    # is a path relative to the manifest, under the gitignored data/external/, pinned by
    # ``documents_sha256``, and only ``metadata_file`` is committed.
    text_distribution: Literal["in_repository", "external_input"] = "in_repository"
    metadata_file: str | None = None
    metadata_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    release_gate: dict[str, int] = Field(default_factory=dict)
    history: list[dict[str, Any]] = Field(default_factory=list)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- #
# Classification and light metadata (deliberately conservative)
# --------------------------------------------------------------------------- #
_INTERPRETATION = re.compile(r"解读|答记者问|在线访谈|访谈|问答|一图读懂")
_NEWS = re.compile(r"^(?:我省|我市|近日|日前|\d{1,2}月\d{1,2}日[，,]?记者)|记者从")
_STANDARD = re.compile(r"\bDB\d{2}/T\s*\d+|GB/T\s*\d+")
_NOTICE = re.compile(r"通知|公告|通报|名单|函$")
_NORMATIVE = re.compile(r"办法|规定|细则|条例|意见|方案|规划|指引|目录|标准|规程")
DOCUMENT_NUMBER = re.compile(r"[一-鿿]{1,12}[〔\[(（](?:19|20)\d{2}[〕\])）][〕]?\s*第?\s*\d+\s*号")


def classify_document_kind(title: str | None, text: str) -> DocumentKind:
    """Kind from the title first, then the opening of the text.

    Order matters: an interpretation *of* a 办法 is an interpretation, so the
    interpretation and news cues are tested before the normative ones.
    """

    head = f"{title or ''}\n{text[:200]}"
    if _INTERPRETATION.search(head) or ("现将" in text[:300] and "解读" in text[:300]):
        return DocumentKind.INTERPRETATION
    if _NEWS.search(text[:40]):
        return DocumentKind.NEWS_REPORT
    if title and _STANDARD.search(title):
        return DocumentKind.STANDARD
    if title and _NOTICE.search(title):
        return DocumentKind.ADMINISTRATIVE_NOTICE
    if title and _NORMATIVE.search(title):
        return DocumentKind.NORMATIVE_DOCUMENT
    if DOCUMENT_NUMBER.search(text[:200]):
        return DocumentKind.ADMINISTRATIVE_NOTICE
    return DocumentKind.UNKNOWN


def assess_license(kind: DocumentKind) -> tuple[LicenseStatus, str]:
    if kind in {DocumentKind.NORMATIVE_DOCUMENT, DocumentKind.ADMINISTRATIVE_NOTICE}:
        return LicenseStatus.STATUTORY_EXCLUSION_CANDIDATE, ARTICLE_5_BASIS
    return LicenseStatus.NEEDS_REVIEW, NEEDS_REVIEW_BASIS


HEADER_NUMBER_WINDOW = 120


def header_document_number(text: str, kind: DocumentKind) -> str | None:
    """The document's own number (发文字号), only where it can be its own.

    A number is taken only from the header of a notice or normative document.
    Interpretations and news *cite* other documents' numbers (the superseded
    办法, the upstream notice); taking the first number there would attach the
    wrong identity, so they get ``None``.
    """

    if kind not in {
        DocumentKind.ADMINISTRATIVE_NOTICE,
        DocumentKind.NORMATIVE_DOCUMENT,
    }:
        return None
    match = DOCUMENT_NUMBER.search(text[:HEADER_NUMBER_WINDOW])
    return re.sub(r"\s+", "", match.group(0)) if match else None


def register_document(
    *,
    document_id: str,
    text: str,
    content_scope: ContentScope,
    retrieved_from: str,
    title: str | None = None,
    source_url: str | None = None,
    publisher: str | None = None,
    published_on: str | None = None,
    region: str | None = None,
    document_family: str | None = None,
    topic: str | None = None,
    retrieved_at: datetime | None = None,
    notes: str | None = None,
) -> SourceDocument:
    kind = classify_document_kind(title, text)
    status, basis = assess_license(kind)
    # An Article 5 assessment is at most a candidate basis; it never approves.
    redistribution = (
        RedistributionStatus.CANDIDATE_BASIS
        if status is LicenseStatus.STATUTORY_EXCLUSION_CANDIDATE
        else RedistributionStatus.NOT_ASSESSED
    )
    return SourceDocument(
        document_id=document_id,
        title=title,
        source_url=source_url,
        publisher=publisher,
        document_number=header_document_number(text, kind),
        published_on=published_on,
        region=region,
        document_kind=kind,
        license_status=status,
        license_basis=basis,
        content_scope=content_scope,
        text=text,
        content_sha256=sha256_text(text),
        char_count=len(text),
        retrieved_from=retrieved_from,
        retrieved_at=retrieved_at,
        document_family=document_family,
        topic=topic,
        notes=notes,
        redistribution_status=redistribution,
        redistribution_basis=(
            basis if status is LicenseStatus.STATUTORY_EXCLUSION_CANDIDATE else None
        ),
    )


# --------------------------------------------------------------------------- #
# Corpus identity and serialisation
# --------------------------------------------------------------------------- #
def corpus_version(documents: Iterable[SourceDocument]) -> str:
    lines = sorted(f"{doc.document_id}:{doc.content_sha256}" for doc in documents)
    digest = hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()
    return f"{CORPUS_SCHEMA_VERSION}:{digest}"


def documents_to_jsonl(documents: Sequence[SourceDocument]) -> str:
    ordered = sorted(documents, key=lambda doc: doc.document_id)
    return "".join(
        json.dumps(
            doc.model_dump(mode="json", exclude_none=True),
            ensure_ascii=False,
            sort_keys=True,
        )
        + "\n"
        for doc in ordered
    )


def metadata_to_jsonl(documents: Sequence[DocumentMetadata]) -> str:
    """The committed, text-free view of a corpus."""

    ordered = sorted(documents, key=lambda doc: doc.document_id)
    return "".join(
        json.dumps(
            DocumentMetadata.model_validate(doc.model_dump(exclude={"text"})).model_dump(
                mode="json", exclude_none=True
            ),
            ensure_ascii=False,
            sort_keys=True,
        )
        + "\n"
        for doc in ordered
    )


def texts_to_jsonl(documents: Sequence[SourceDocument]) -> str:
    """The external text file: one ``{"document_id", "text"}`` line per document."""

    ordered = sorted(documents, key=lambda doc: doc.document_id)
    return "".join(
        json.dumps(
            {"document_id": doc.document_id, "text": doc.text}, ensure_ascii=False, sort_keys=True
        )
        + "\n"
        for doc in ordered
    )


def load_metadata(text: str) -> list[DocumentMetadata]:
    documents = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            documents.append(DocumentMetadata.model_validate_json(line))
        except ValueError as exc:
            raise ValueError(f"line {line_number}: {exc}") from exc
    ids = [doc.document_id for doc in documents]
    duplicates = sorted(key for key, count in Counter(ids).items() if count > 1)
    if duplicates:
        raise ValueError(f"duplicate document ids: {duplicates[:10]}")
    return documents


class CorpusInputError(RuntimeError):
    """The external corpus text is missing or is not the pinned input."""


def load_external_corpus(
    manifest_path: Path, texts_path: Path | None = None
) -> list[SourceDocument]:
    """Join committed metadata with the external text file, checking both hashes.

    Fails (never falls back) when the text file is missing, when its sha256 is
    not the one pinned in the manifest, or when any document's text does not
    hash to the metadata's ``content_sha256``.
    """

    manifest = CorpusManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
    if manifest.text_distribution != "external_input" or manifest.metadata_file is None:
        raise CorpusInputError(f"{manifest_path} does not describe an external-input corpus")
    metadata_path = manifest_path.parent / manifest.metadata_file
    metadata_text = metadata_path.read_text(encoding="utf-8")
    if manifest.metadata_sha256 and sha256_text(metadata_text) != manifest.metadata_sha256:
        raise CorpusInputError(f"{metadata_path} does not match manifest.metadata_sha256")
    texts_path = texts_path or (manifest_path.parent / manifest.documents_file).resolve()
    if not texts_path.exists():
        raise CorpusInputError(
            f"external corpus text not found at {texts_path}; regenerate it with "
            "scripts/eval/build_candidate_corpus.py (see the corpus README)"
        )
    raw = texts_path.read_text(encoding="utf-8")
    if sha256_text(raw) != manifest.documents_sha256:
        raise CorpusInputError(
            f"{texts_path} sha256 {sha256_text(raw)[:12]}... is not the pinned "
            f"{manifest.documents_sha256[:12]}...; refusing to use an unpinned input"
        )
    texts: dict[str, str] = {}
    for line in raw.splitlines():
        if line.strip():
            entry = json.loads(line)
            texts[entry["document_id"]] = entry["text"]
    documents = []
    for meta in load_metadata(metadata_text):
        if meta.document_id not in texts:
            raise CorpusInputError(f"{texts_path} has no text for {meta.document_id}")
        documents.append(
            SourceDocument.model_validate(meta.model_dump() | {"text": texts.pop(meta.document_id)})
        )
    if texts:
        raise CorpusInputError(f"{texts_path} has unregistered documents: {sorted(texts)[:5]}")
    if corpus_version(documents) != manifest.corpus_version:
        raise CorpusInputError("joined corpus does not reproduce manifest.corpus_version")
    return documents


# --------------------------------------------------------------------------- #
# Automated personal-information scan (a screen, never a review)
# --------------------------------------------------------------------------- #
SENSITIVE_PATTERNS: dict[str, re.Pattern[str]] = {
    "mobile_number": re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"),
    "landline_number": re.compile(r"(?<!\d)0\d{2,3}[-\u2014\uff0d]?\d{7,8}(?!\d)"),
    "id_card_number": re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)"),
    "email": re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"),
    "long_digit_run": re.compile(r"(?<!\d)\d{16,19}(?!\d)"),
    "contact_label": re.compile(r"联系人|联系电话|咨询电话"),
    "honorific_name": re.compile(r"[\u4e00-\u9fff]{2,3}(?:先生|女士)"),
}


def sensitive_pattern_hits(text: str) -> dict[str, int]:
    """Counts of personal-information patterns; empty when nothing matched.

    A pattern screen finds phone numbers, ID numbers and named individuals in
    the obvious forms only. It cannot clear a document: ``reviewed_clear``
    needs a human record (``governance_errors`` enforces that).
    """

    hits = {name: len(pattern.findall(text)) for name, pattern in SENSITIVE_PATTERNS.items()}
    return {name: count for name, count in hits.items() if count}


def load_documents(text: str) -> list[SourceDocument]:
    documents = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            documents.append(SourceDocument.model_validate_json(line))
        except ValueError as exc:
            raise ValueError(f"line {line_number}: {exc}") from exc
    ids = [doc.document_id for doc in documents]
    duplicates = sorted(key for key, count in Counter(ids).items() if count > 1)
    if duplicates:
        raise ValueError(f"duplicate document ids: {duplicates[:10]}")
    return documents


def release_gate_counts(documents: Sequence[DocumentMetadata]) -> dict[str, int]:
    counts: Counter[str] = Counter()
    for doc in documents:
        blockers = release_blockers(doc)
        counts["releasable" if not blockers else "blocked"] += 1
        for blocker in blockers:
            counts[f"blocker:{blocker}"] += 1
    return dict(sorted(counts.items()))


def corpus_counts(documents: Sequence[DocumentMetadata]) -> dict[str, dict[str, int]]:
    counts: dict[str, Counter[str]] = {
        "document_kind": Counter(),
        "license_status": Counter(),
        "content_scope": Counter(),
        "region": Counter(),
        "published_year": Counter(),
        "published_on_status": Counter(),
        "access_status": Counter(),
        "source_verification": Counter(),
        "redistribution_status": Counter(),
        "sensitivity_review": Counter(),
    }
    for doc in documents:
        counts["document_kind"][doc.document_kind.value] += 1
        counts["license_status"][doc.license_status.value] += 1
        counts["content_scope"][doc.content_scope.value] += 1
        counts["region"][doc.region or "unknown"] += 1
        counts["published_year"][doc.published_on[:4] if doc.published_on else "unknown"] += 1
        counts["published_on_status"][
            doc.published_on_status.value if doc.published_on else "missing"
        ] += 1
        counts["access_status"][doc.access_status.value] += 1
        counts["source_verification"][doc.source_verification.value] += 1
        counts["redistribution_status"][doc.redistribution_status.value] += 1
        counts["sensitivity_review"][doc.sensitivity_review.value] += 1
    return {key: dict(sorted(value.items())) for key, value in counts.items()}


# --------------------------------------------------------------------------- #
# Evidence-span verification
# --------------------------------------------------------------------------- #
def verify_spans(
    items: Sequence[BenchmarkItem], documents: Mapping[str, SourceDocument]
) -> list[dict[str, Any]]:
    """Every evidence span must quote its document exactly at its offsets."""

    problems: list[dict[str, Any]] = []
    for item in items:
        for index, span in enumerate(item.evidence_spans or ()):
            document = documents.get(span.document_id)
            if document is None:
                problems.append(
                    {
                        "item_id": item.item_id,
                        "span": index,
                        "problem": "unknown_document",
                        "document_id": span.document_id,
                    }
                )
                continue
            if span.end > len(document.text):
                problems.append(
                    {
                        "item_id": item.item_id,
                        "span": index,
                        "problem": "out_of_range",
                        "document_id": span.document_id,
                    }
                )
                continue
            excerpt = document.text[span.start : span.end]
            if (span.quote is not None and excerpt != span.quote) or (
                span.quote_sha256 is not None and sha256_text(excerpt) != span.quote_sha256
            ):
                problems.append(
                    {
                        "item_id": item.item_id,
                        "span": index,
                        "problem": "quote_mismatch",
                        "document_id": span.document_id,
                    }
                )
    return problems


def redact_spans(items: Sequence[BenchmarkItem]) -> list[BenchmarkItem]:
    """Copies of ``items`` whose evidence spans carry hashes, not quotes.

    Keeps the batch contract of :func:`app.benchmark.schema.checked_batch`: every
    input is re-validated first, ids are unique, every returned item is a fresh,
    re-validated copy, and the input is not modified.
    """

    order, by_id = checked_batch(items, operation="redact_spans")
    for item in by_id.values():
        if item.evidence_spans:
            item.evidence_spans = [span.redacted() for span in item.evidence_spans]
    return checked_results(order, by_id, operation="redact_spans")


def hydrate_spans(
    items: Sequence[BenchmarkItem], documents: Mapping[str, SourceDocument]
) -> list[BenchmarkItem]:
    """Restore span quotes from the (hash-checked) corpus; fails on any mismatch."""

    order, by_id = checked_batch(items, operation="hydrate_spans")
    problems = verify_spans(list(by_id.values()), documents)
    if problems:
        raise BatchError(f"evidence spans do not match the corpus: {problems[:5]}")
    for item in by_id.values():
        if not item.evidence_spans:
            continue
        item.evidence_spans = [
            span.model_copy(
                update={"quote": documents[span.document_id].text[span.start : span.end]}
            )
            for span in item.evidence_spans
        ]
    return checked_results(order, by_id, operation="hydrate_spans")


def locate_span(document: SourceDocument, quote: str) -> tuple[int, int]:
    """Offsets of ``quote`` in the document; it must occur exactly once."""

    first = document.text.find(quote)
    if first < 0:
        raise ValueError(f"quote not found in {document.document_id}: {quote[:40]!r}")
    if document.text.find(quote, first + 1) >= 0:
        raise ValueError(f"quote is ambiguous in {document.document_id}: {quote[:40]!r}")
    return first, first + len(quote)


def span_overlap_f1(
    first: Sequence[tuple[str, int, int]], second: Sequence[tuple[str, int, int]]
) -> float | None:
    """Character-level F1 between two annotators' evidence selections.

    Each selection is a list of (document_id, start, end). Returns None when
    neither annotator selected anything (agreement on "no evidence" is
    measured by the should_refuse kappa instead).
    """

    def characters(spans: Sequence[tuple[str, int, int]]) -> set[tuple[str, int]]:
        return {(doc, offset) for doc, start, end in spans for offset in range(start, end)}

    left, right = characters(first), characters(second)
    if not left and not right:
        return None
    if not left or not right:
        return 0.0
    overlap = len(left & right)
    precision, recall = overlap / len(left), overlap / len(right)
    return 0.0 if overlap == 0 else 2 * precision * recall / (precision + recall)
