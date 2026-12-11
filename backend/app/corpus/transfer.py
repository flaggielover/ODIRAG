"""Corpus export/import for local experiments, with de-identification.

``export_corpus`` writes approved documents as JSON lines; ``import_corpus``
loads such a file into another database (for example the local experiment
stack) as approved, not-yet-indexed documents under one experiment source.

De-identification is heuristic and conservative: it masks mobile and
landline numbers, e-mail addresses, 18-digit resident ID numbers and the
name after contact labels (联系人/经办人/咨询人…). Policy documents are public
government text, but they routinely carry staff names and phone numbers that
an experiment corpus does not need. Names elsewhere in the text, addresses
and free-form personal data are NOT detected; review an export before
sharing it.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.corpus.manifest import content_sha256
from app.models import Document, Source, SourceColumn

EXPORT_SCHEMA = "odirag-corpus-export-v1"
IMPORT_SOURCE_KEY = "experiment-import"

_PATTERNS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("email", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+"), "[邮箱]"),
    ("id_number", re.compile(r"(?<![0-9A-Za-z])\d{17}[\dXx](?![0-9A-Za-z])"), "[身份证号]"),
    ("mobile", re.compile(r"(?<!\d)(?:\+?86[- ]?)?1[3-9]\d[- ]?\d{4}[- ]?\d{4}(?!\d)"), "[手机号]"),
    (
        "landline",
        re.compile(r"(?<![\d-])(?:[(（]0\d{2,3}[)）]|0\d{2,3})[- ]?\d{7,8}(?:[-转]\d{1,6})?(?!\d)"),
        "[电话]",
    ),
    (
        "contact_name",
        re.compile(
            r"((?:联系人|联系人员|经办人|咨询人|联络人|负责人)\s*[:：]\s*)"
            r"[一-鿿]{1,4}(?:老师|先生|女士|同志)?"
        ),
        r"\1[姓名]",
    ),
)


def deidentify(text: str) -> tuple[str, dict[str, int]]:
    counts: Counter[str] = Counter()
    for kind, pattern, replacement in _PATTERNS:
        text, replaced = pattern.subn(replacement, text)
        if replaced:
            counts[kind] += replaced
    return text, dict(counts)


@dataclass(frozen=True, slots=True)
class ExportSummary:
    documents: int
    masked: dict[str, int]


def document_record(document: Document, *, deidentified: bool = True) -> dict[str, Any]:
    content = document.content
    title = document.title
    masked: dict[str, int] = {}
    if deidentified:
        content, masked = deidentify(content)
        title, title_masked = deidentify(title)
        for kind, count in title_masked.items():
            masked[kind] = masked.get(kind, 0) + count
    return {
        "schema": EXPORT_SCHEMA,
        "document_id": document.document_id,
        "title": title,
        "source_url": document.source_url,
        "publish_date": document.publish_date.isoformat() if document.publish_date else None,
        "issuing_authority": document.issuing_authority,
        "document_number": document.document_number,
        "region": document.region,
        "city": document.city,
        "document_type": document.document_type,
        "language": document.language,
        "version": document.version,
        "content": content,
        "content_sha256": content_sha256(content),
        "deidentified": deidentified,
        "masked": masked,
    }


async def export_corpus(
    session: AsyncSession, *, deidentified: bool = True
) -> Iterator[dict[str, Any]]:
    documents = (
        await session.scalars(
            select(Document).where(Document.final_status == "approved").order_by(Document.id)
        )
    ).all()
    return iter([document_record(document, deidentified=deidentified) for document in documents])


def summarise(records: Iterable[dict[str, Any]]) -> ExportSummary:
    total = 0
    masked: Counter[str] = Counter()
    for record in records:
        total += 1
        masked.update(record.get("masked") or {})
    return ExportSummary(total, dict(masked))


def parse_records(lines: Iterable[str]) -> list[dict[str, Any]]:
    records = []
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        record = json.loads(line)
        if record.get("schema") != EXPORT_SCHEMA:
            raise ValueError(f"line {number}: not an {EXPORT_SCHEMA} record")
        if content_sha256(record["content"]) != record.get("content_sha256"):
            raise ValueError(f"line {number}: content does not match content_sha256")
        records.append(record)
    return records


async def import_corpus(session: AsyncSession, records: Iterable[dict[str, Any]]) -> list[int]:
    """Insert records as approved, pending-index documents; skip existing ids.

    Returns the database ids of the inserted documents (to index them).
    """

    source = await session.scalar(select(Source).where(Source.source_key == IMPORT_SOURCE_KEY))
    if source is None:
        source = Source(
            source_key=IMPORT_SOURCE_KEY,
            name="Experiment corpus import",
            domain="experiment.invalid",
            homepage_url="https://experiment.invalid/",
            official_status="official",
        )
        session.add(source)
    column = await session.scalar(
        select(SourceColumn).where(SourceColumn.column_key == IMPORT_SOURCE_KEY)
    )
    if column is None:
        column = SourceColumn(
            source=source,
            column_key=IMPORT_SOURCE_KEY,
            column_name="Imported",
            column_url="https://experiment.invalid/imported",
            request_interval_seconds=0,
        )
        session.add(column)
    existing = set((await session.scalars(select(Document.document_id))).all())
    inserted: list[Document] = []
    for record in records:
        if record["document_id"] in existing:
            continue
        content = record["content"]
        document = Document(
            document_id=record["document_id"],
            source=source,
            source_column=column,
            title=record["title"],
            source_url=record["source_url"],
            publish_date=(
                date.fromisoformat(record["publish_date"]) if record.get("publish_date") else None
            ),
            issuing_authority=record.get("issuing_authority"),
            document_number=record.get("document_number"),
            region=record.get("region"),
            city=record.get("city"),
            document_type=record.get("document_type"),
            language=record.get("language"),
            content=content,
            raw_content=content,
            content_hash=record["content_sha256"],
            word_count=len(content),
            rule_filter_status="approved",
            llm_review_status="approved",
            manual_review_status="approved",
            final_status="approved",
            index_status="pending",
            version=int(record.get("version") or 1),
        )
        session.add(document)
        inserted.append(document)
        existing.add(record["document_id"])
    await session.commit()
    return [document.id for document in inserted]
