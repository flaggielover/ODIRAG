"""Evidence-backed starters. Only administrators have document/preview access."""

from __future__ import annotations

import asyncio
import re
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, replace
from time import monotonic
from typing import Literal
from weakref import ref

import structlog
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bm25 import BM25Index
from app.config import Settings
from app.corpus.manifest import content_sha256
from app.database.session import DatabaseManager
from app.models import Chunk, DataLineage, Document, DocumentVersion, Source, StructuredKnowledge
from app.rag.untrusted_content import screen_text
from app.rag.verification import CompositeAnswerVerifier, VerificationInput
from app.runtime import ApplicationRuntime
from app.services.chat import ChatAnswer, ChatService

Direction = Literal["detail", "scope", "date"]
logger = structlog.get_logger(__name__)


class Starter(BaseModel):
    direction: Direction
    query: str
    document_id: int
    version: int
    title: str
    chunk_id: str
    quote: str


class StarterPage(BaseModel):
    pending: bool
    items: list[Starter]


@dataclass(frozen=True)
class Evidence:
    id: int
    document_id: str
    version: int
    title: str
    url: str
    chunk_id: str
    content: str
    section: str | None
    field: str | None


@dataclass(frozen=True)
class Candidate:
    evidence: Evidence
    direction: Direction
    query: str
    anchor: str


_SCOPE = re.compile(r"适用范围|支持对象|适用对象|申报对象|申请条件|申报条件|认定条件")
_DATE = re.compile(r"(?:申报|申请|报名|受理|提交)?截止(?:时间|日期)|施行日期|生效日期")
_CALENDAR = re.compile(r"\d{1,2}\s*月\s*\d{1,2}\s*日|\d{4}[-/]\d{1,2}[-/]\d{1,2}")
_DETAIL = re.compile(r"补贴标准|补助标准|奖励标准|申报材料|申请材料|办理流程|申报程序|支持措施")
_ARTICLE = re.compile(r"第[一二三四五六七八九十百零〇0-9]+条")
_RATIO = re.compile(
    r"([\u4e00-\u9fff]{3,16}(?:项目|企业|机构))按([\u4e00-\u9fff]{2,10})的?\s*"
    r"\d+(?:\.\d+)?\s*[%％]\s*(?:给予|予以)?(补贴|奖励|补助)"
)
_LIMIT = re.compile(
    r"(?:对|按)(?:符合条件的)?([\u4e00-\u9fff]{2,12})(?:给予|予以)(补贴|补助|奖励)"
    r"[，,]([\u4e00-\u9fff]{2,8})最高(?:不超过)?\s*\d+(?:\.\d+)?\s*(万元|元)"
)
_SUFFIX = re.compile(r"(?:管理|支持|实施|暂行|试行)?(?:办法|细则|规定|方案|条例|指引|通知|指南)$")


def propose(row: Evidence) -> Candidate | None:
    """Ask for a field present in a short passage, without putting its value in the query."""
    body = " ".join(row.content.split())[:220]
    if screen_text(row.title + "\n" + row.content).suspicious:
        return None
    if match := _RATIO.search(body):
        subject, basis, benefit = match.groups()
        query = f"{subject}按{basis.removesuffix('的')}的多少比例给予{benefit}？"
        return Candidate(row, "detail", query, match[0])
    if match := _LIMIT.search(body):
        basis, benefit, unit, currency = match.groups()
        return Candidate(row, "detail", f"{basis}{benefit}，{unit}最高多少{currency}？", match[0])
    topic = _SUFFIX.sub("", row.title).removeprefix("关于")
    if topic == row.title or not re.fullmatch(r"[\w·（）()、 -]{3,42}", topic):
        return None
    # A verified structured key or heading has priority only if also visible in the quote.
    fields = [key for key in (row.field, row.section, body) if key and key in body]
    for field in fields:
        if (match := _DATE.search(field)) and _CALENDAR.search(body.partition(match[0])[2]):
            return Candidate(row, "date", f"{topic}的{match[0]}是什么时候？", match[0])
        if (match := _SCOPE.search(field)) and len(body.partition(match[0])[2].strip()) >= 6:
            return Candidate(row, "scope", f"{topic}的{match[0]}是什么？", match[0])
        if (match := _DETAIL.search(field)) and len(body.partition(match[0])[2].strip()) >= 6:
            return Candidate(row, "detail", f"{topic}的{match[0]}是什么？", match[0])
        if (match := _ARTICLE.match(field)) and len(body) >= 20:
            return Candidate(row, "detail", f"{topic}的{match[0]}规定了什么？", match[0])
    return None


async def candidates(session: AsyncSession, runtime: ApplicationRuntime) -> tuple[Candidate, ...]:
    index = runtime.bm25_index
    if (
        not index.document_count
        or (index.embedding is not None and index.embedding != runtime.embedding_spec)
        or (index.chunking_signature and index.chunking_signature != runtime.chunking_signature)
    ):
        return ()
    field = (
        select(StructuredKnowledge.field_name)
        .where(
            StructuredKnowledge.evidence_chunk_id == Chunk.id,
            StructuredKnowledge.document_id == Document.id,
            StructuredKnowledge.verified.is_(True),
        )
        .order_by(StructuredKnowledge.id)
        .limit(1)
        .scalar_subquery()
    )
    query = (
        select(
            Document.id,
            Document.document_id,
            Document.version,
            Document.title,
            Document.source_url,
            Chunk.chunk_id,
            Chunk.content,
            Chunk.section_title,
            field,
        )
        .select_from(Chunk)
        .join(Document, Document.id == Chunk.document_id)
        .join(Source, Source.id == Document.source_id)
        .join(DataLineage, DataLineage.chunk_id == Chunk.id)
        .join(DocumentVersion, DocumentVersion.id == DataLineage.document_version_id)
        .where(
            Document.final_status == "approved",
            Document.index_status == "indexed",
            Document.duplicate_of_document_id.is_(None),
            DocumentVersion.document_id == Document.id,
            (
                Document.content_hash.is_(None)
                | (DocumentVersion.content_hash == Document.content_hash)
            ),
            DataLineage.document_id == Document.id,
            DocumentVersion.version == Document.version,
            DataLineage.vector_point_id == Chunk.chunk_id,
            Source.enabled.is_(True),
            Source.official_status == "official",
            Chunk.vector_status == "indexed",
            Chunk.attachment_id.is_(None),
            Chunk.embedding_model == runtime.embedding_provider.model_name,
            Chunk.embedding_version == runtime.embedding_batcher.version,
        )
        .order_by(Document.updated_at.desc(), Chunk.chunk_index, Document.id.desc())
        .limit(64)
    )
    unique: dict[str, Candidate] = {}
    for record in await session.execute(query):
        row = Evidence(*record)
        if index.content_hash(row.chunk_id) != content_sha256(row.content):
            continue
        if candidate := propose(row):
            unique.setdefault(candidate.query, candidate)
    # Round robin across directions before applying the inference budget.
    groups = [
        [c for c in unique.values() if c.direction == key] for key in ("detail", "scope", "date")
    ]
    ordered = [group[i] for i in range(max(map(len, groups))) for group in groups if i < len(group)]
    if not ordered:
        return ()
    batch = ordered[:12]
    payloads = await runtime.vector_store.point_payloads([c.evidence.chunk_id for c in batch])
    live: list[Candidate] = []
    for item in batch:
        source = item.evidence
        point = payloads.get(source.chunk_id, {})
        if (
            point.get("document_id") == source.document_id
            and point.get("document_version") == source.version
            and point.get("title") == source.title
            and point.get("content") == source.content
            and point.get("source_url") == source.url
            and point.get("official_status") == "official"
            and point.get("embedding_model") == runtime.embedding_provider.model_name
            and point.get("embedding_version") == runtime.embedding_batcher.version
        ):
            live.append(item)
    return tuple(live)


async def verified(item: Candidate, result: ChatAnswer, chat: ChatService) -> Starter | None:
    trace = result.retrieval_trace
    if (
        result.refusal
        or not result.answer.strip()
        or result.answer_support_validated is not True
        or result.conflicts
        or result.outdated
        or len(result.citations) != 1
        or trace is None
        or trace.rerank_metadata.get("error")
        or any(w.startswith("index_inconsistent:") for w in trace.warnings)
    ):
        return None
    source = item.evidence
    citation = result.citations[0]
    hit = next((h for h in trace.final_results if h.chunk_id == source.chunk_id), None)
    if (
        not hit
        or hit.metadata.get("document_version") != source.version
        or hit.content != source.content
        or citation.chunk_id != source.chunk_id
        or citation.document_id != source.document_id
        or citation.title != source.title
        or not citation.url
        or citation.url != source.url
        or not citation.quote.strip()
        or citation.quote not in " ".join(source.content.split())
        or item.anchor not in citation.quote
    ):
        return None
    # Check the actual user-visible passage, including in extractive mode where
    # chat otherwise trusts the first 220 characters of each selected chunk.
    if not chat.orchestrator and citation.quote not in result.answer:
        return None
    support = await CompositeAnswerVerifier(chat.answer_verifier).verify(
        VerificationInput(
            query=item.query,
            answer=result.answer if chat.orchestrator else citation.quote,
            cited_hits=[replace(hit, content=citation.quote)],
        )
    )
    if not support.accepted:
        return None
    return Starter(
        direction=item.direction,
        query=item.query,
        document_id=source.id,
        version=source.version,
        title=source.title,
        chunk_id=source.chunk_id,
        quote=citation.quote,
    )


class StarterCache:
    """One role-scoped generation per API worker. Recheck live evidence before serving."""

    def __init__(
        self,
        database: DatabaseManager,
        runtime: ApplicationRuntime,
        settings: Settings,
        chat_factory: Callable[[AsyncSession], ChatService],
    ) -> None:
        self.database = database
        self.runtime = runtime
        self.settings = settings
        self.chat_factory = chat_factory
        self._lock = asyncio.Lock()
        self._index: ref[BM25Index] = ref(runtime.bm25_index)
        self._batch: tuple[Candidate, ...] = ()
        self._items: list[Starter] = []
        self._task: asyncio.Task[None] | None = None
        self._expires = 0.0
        self._checks: deque[float] = deque()

    async def read(self, session: AsyncSession) -> StarterPage:
        if not self.settings.starter_checks_per_minute:
            return StarterPage(items=[], pending=False)
        index = self.runtime.bm25_index
        async with self._lock:
            batch = await candidates(session, self.runtime)
            if index is not self.runtime.bm25_index:
                return StarterPage(items=[], pending=True)
            if index is not self._index() or batch != self._batch or monotonic() >= self._expires:
                await self.close()
                self._index = ref(index)
                self._batch = batch
                self._items = []
                self._expires = monotonic() + self.settings.starter_cache_seconds
                if batch:
                    self._task = asyncio.create_task(self._build(batch))
            return StarterPage(
                items=list(self._items), pending=self._task is not None and not self._task.done()
            )

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def _build(self, batch: tuple[Candidate, ...]) -> None:
        for candidate in batch:
            if self._index() is not self.runtime.bm25_index:
                return
            now = monotonic()
            while self._checks and self._checks[0] <= now - 60:
                self._checks.popleft()
            if len(self._checks) >= self.settings.starter_checks_per_minute:
                if not self._items:
                    self._expires = self._checks[0] + 60
                return
            self._checks.append(now)
            try:
                async with asyncio.timeout(30), self.database.session_factory() as session:
                    chat = self.chat_factory(session)
                    result = await chat.preview(candidate.query)
                    if item := await verified(candidate, result, chat):
                        self._items.append(item)
            except Exception as exc:
                logger.warning("starter_validation_failed", error_type=type(exc).__name__)
                self._expires = min(self._expires, monotonic() + 60)
                return
