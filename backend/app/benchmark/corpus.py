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
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.benchmark.schema import BenchmarkItem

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


class SourceDocument(BaseModel):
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
    text: str = Field(min_length=1)
    content_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    char_count: int = Field(ge=1)
    retrieved_from: str = Field(min_length=1, max_length=500)
    retrieved_at: datetime | None = None
    document_family: str | None = Field(default=None, max_length=128)
    topic: str | None = Field(default=None, max_length=64)
    notes: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def _content_matches_hash(self) -> SourceDocument:
        if sha256_text(self.text) != self.content_sha256:
            raise ValueError(f"{self.document_id}: content_sha256 does not match the text")
        if len(self.text) != self.char_count:
            raise ValueError(f"{self.document_id}: char_count does not match the text")
        return self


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


def corpus_counts(documents: Sequence[SourceDocument]) -> dict[str, dict[str, int]]:
    counts: dict[str, Counter[str]] = {
        "document_kind": Counter(),
        "license_status": Counter(),
        "content_scope": Counter(),
        "region": Counter(),
        "published_year": Counter(),
    }
    for doc in documents:
        counts["document_kind"][doc.document_kind.value] += 1
        counts["license_status"][doc.license_status.value] += 1
        counts["content_scope"][doc.content_scope.value] += 1
        counts["region"][doc.region or "unknown"] += 1
        counts["published_year"][doc.published_on[:4] if doc.published_on else "unknown"] += 1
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
            if document.text[span.start : span.end] != span.quote:
                problems.append(
                    {
                        "item_id": item.item_id,
                        "span": index,
                        "problem": "quote_mismatch",
                        "document_id": span.document_id,
                    }
                )
    return problems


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
