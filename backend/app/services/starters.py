"""Evidence-backed starters. Only administrators have document/preview access."""

from __future__ import annotations

import asyncio
import re
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from time import monotonic
from typing import Literal
from weakref import ref
from zoneinfo import ZoneInfo

import structlog
from prometheus_client import CollectorRegistry
from pydantic import BaseModel
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.bm25 import BM25Index
from app.config import Settings
from app.corpus.manifest import content_sha256
from app.database.session import DatabaseManager
from app.models import Chunk, DataLineage, Document, DocumentVersion, Source, StructuredKnowledge
from app.policy_intelligence.extraction import date_pattern, parse_calendar_date
from app.providers import ProviderUnavailableError
from app.rag.policy_names import TITLE_MODIFIER
from app.rag.untrusted_content import screen_text
from app.rag.verification import CompositeAnswerVerifier, VerificationInput
from app.retrieval import RetrievalHit
from app.runtime import ApplicationRuntime
from app.services.chat import ChatAnswer, ChatService
from app.services.starter_budget import SharedChecks
from app.starter_metrics import StarterMetrics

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
_SUFFIX = re.compile(rf"{TITLE_MODIFIER}?(?:办法|细则|规定|方案|条例|指引|通知|指南)$")


def propose(row: Evidence) -> Candidate | None:
    """Ask for a field present in a short passage, without putting its value in the query."""
    body = " ".join(row.content.split())[:220]
    if screen_text(row.title + "\n" + row.content).suspicious:
        return None
    topic = _SUFFIX.sub("", row.title).removeprefix("关于")
    if topic == row.title or not re.fullmatch(r"[\w·（）()、 -]{3,42}", topic):
        return None
    if match := _RATIO.search(body):
        subject, basis, benefit = match.groups()
        query = f"{topic}中，{subject}按{basis.removesuffix('的')}的多少比例给予{benefit}？"
        return Candidate(row, "detail", query, match[0])
    if match := _LIMIT.search(body):
        basis, benefit, unit, currency = match.groups()
        return Candidate(
            row, "detail", f"{topic}中，{basis}{benefit}，{unit}最高多少{currency}？", match[0]
        )
    return _field_question(row, body, topic)


def _field_question(row: Evidence, body: str, topic: str) -> Candidate | None:
    # A verified structured key or heading has priority only if also visible in the quote.
    fields = [key for key in (row.field, row.section, body) if key and key in body]
    for field in fields:
        if (match := _DATE.search(field)) and _CALENDAR.search(body.partition(match[0])[2]):
            label = match[0]
            if "截止" in label:
                dated = _deadline_label(body, label)
                if not dated:
                    continue
                label = dated
            return Candidate(row, "date", f"{topic}的{label}是什么时候？", match[0])
        if (match := _SCOPE.search(field)) and len(body.partition(match[0])[2].strip()) >= 6:
            return Candidate(row, "scope", f"{topic}的{match[0]}是什么？", match[0])
        if (match := _DETAIL.search(field)) and len(body.partition(match[0])[2].strip()) >= 6:
            return Candidate(row, "detail", f"{topic}的{match[0]}是什么？", match[0])
        if (match := _ARTICLE.match(field)) and len(body) >= 20:
            return Candidate(row, "detail", f"{topic}的{match[0]}规定了什么？", match[0])
    return None


def _deadline_label(body: str, label: str) -> str | None:
    text = re.split(r"[。；;，,]", body.partition(label)[2], maxsplit=1)[0]
    day_match = re.search(date_pattern(iso=True), text.replace("/", "-"))
    if not day_match or not (day := parse_calendar_date(day_match[0])):
        return None
    if day < datetime.now(ZoneInfo("Asia/Shanghai")).date():
        return "历史" + label
    return label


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
            Document.source_url.label("url"),
            Chunk.chunk_id,
            Chunk.content,
            Chunk.section_title.label("section"),
            field.label("field"),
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
    rows = [Evidence(**dict(record)) for record in (await session.execute(query)).mappings()]
    ordered = _ordered_candidates(rows, index)
    if not ordered:
        return ()
    batch = ordered[:12]
    payloads = await runtime.vector_store.point_payloads([c.evidence.chunk_id for c in batch])
    return tuple(
        item
        for item in batch
        if _current_point(item.evidence, payloads.get(item.evidence.chunk_id, {}), runtime)
    )


def _ordered_candidates(rows: list[Evidence], index: BM25Index) -> list[Candidate]:
    """Discard ambiguous and stale rows before interleaving the three directions."""
    unique: dict[str, Candidate] = {}
    ambiguous = set()
    for row in rows:
        if index.content_hash(row.chunk_id) != content_sha256(row.content):
            continue
        if candidate := propose(row):
            prior = unique.setdefault(candidate.query, candidate)
            if prior.evidence.document_id != row.document_id:
                ambiguous.add(candidate.query)
    for question in ambiguous:
        unique.pop(question)
    # Round robin across directions before applying the inference budget.
    groups = [
        [c for c in unique.values() if c.direction == key] for key in ("detail", "scope", "date")
    ]
    ordered = [group[i] for i in range(max(map(len, groups))) for group in groups if i < len(group)]
    return ordered


def _current_point(source: Evidence, point: dict[str, object], runtime: ApplicationRuntime) -> bool:
    return (
        point.get("document_id") == source.document_id
        and point.get("document_version") == source.version
        and point.get("title") == source.title
        and point.get("content") == source.content
        and point.get("source_url") == source.url
        and point.get("official_status") == "official"
        and point.get("embedding_model") == runtime.embedding_provider.model_name
        and point.get("embedding_version") == runtime.embedding_batcher.version
    )


async def verified(item: Candidate, result: ChatAnswer, chat: ChatService) -> Starter | None:
    if not _clean_result(result):
        return None
    hit = _verified_source(item, result)
    if hit is None:
        return None
    source = item.evidence
    citation = result.citations[0]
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


def _clean_result(result: ChatAnswer) -> bool:
    trace = result.retrieval_trace
    return not (
        result.refusal
        or not result.answer.strip()
        or result.answer_support_validated is not True
        or result.conflicts
        or result.outdated
        or len(result.citations) != 1
        or trace is None
        or trace.rerank_metadata.get("error")
        or any(w.startswith("index_inconsistent:") for w in trace.warnings)
    )


def _verified_source(item: Candidate, result: ChatAnswer) -> RetrievalHit | None:
    """Require one current citation whose literal quote contains the candidate anchor."""
    trace = result.retrieval_trace
    if trace is None:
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
    return hit


class StarterCache:
    """One role-scoped generation per API worker. Recheck live evidence before serving."""

    def __init__(
        self,
        database: DatabaseManager,
        runtime: ApplicationRuntime,
        settings: Settings,
        chat_factory: Callable[[AsyncSession], ChatService],
        registry: CollectorRegistry,
    ) -> None:
        self.database = database
        self.runtime = runtime
        self.settings = settings
        self.chat_factory = chat_factory
        self.metrics = StarterMetrics(registry)
        self.shared = (
            SharedChecks(settings.redis_url, settings.dependency_timeout_seconds)
            if settings.rate_limit_backend == "redis" and settings.environment != "test"
            else None
        )
        self._fingerprint = ""
        self._remaining: tuple[Candidate, ...] = ()
        self._retry_at = 0.0
        self._refresh_at = 0.0
        self._lock = asyncio.Lock()
        self._index: ref[BM25Index] = ref(runtime.bm25_index)
        self._batch: tuple[Candidate, ...] = ()
        self._items: list[Starter] = []
        self._task: asyncio.Task[None] | None = None
        self._expires = 0.0
        self._checks: deque[float] = deque()

    def _enabled(self) -> bool:
        remote = (
            self.settings.answer_provider == "llm"
            or self.settings.rerank_provider == "remote"
            or self.settings.embedding_provider == "remote"
        )
        return bool(
            self.settings.starter_checks_per_minute
            and (not remote or self.settings.starter_remote_enabled)
        )

    def _configuration(self) -> str:
        # A digest only. Never serialize credentials, questions or passages to Redis.
        fields = {
            k: v
            for k, v in self.settings.model_dump(mode="json").items()
            if k.startswith(
                (
                    "retrieval_",
                    "rerank_",
                    "embedding_",
                    "grounding_",
                    "evidence_",
                    "grounded_",
                    "untrusted_",
                    "direct_llm_",
                    "qdrant_",
                    "coze_",
                    "starter_",
                )
            )
            and not k.endswith(("_key", "_token"))
        }
        return content_sha256(
            repr(
                (
                    fields,
                    self.settings.answer_provider,
                    self.settings.llm_provider,
                    self.runtime.grounded_answer_prompt,
                    self.runtime.evidence_sufficiency_gate.model_name,
                    self.runtime.bm25_index.retrieval_fingerprint(),
                )
            )
        )

    async def read(self, session: AsyncSession) -> StarterPage:
        async with self._lock:
            if not self._enabled():
                await self._cancel()
                self._fingerprint = ""
                return StarterPage(items=[], pending=False)
            index = self.runtime.bm25_index
            batch = await candidates(session, self.runtime)
            fingerprint = await asyncio.to_thread(self._configuration)
            if index is not self.runtime.bm25_index:
                return StarterPage(items=[], pending=True)
            now = monotonic()
            changed = (
                index is not self._index()
                or batch != self._batch
                or fingerprint != self._fingerprint
            )
            if changed or now >= self._expires:
                await self._cancel()
                self._index = ref(index)
                self._fingerprint = fingerprint
                self._batch = batch
                self._items = []
                if changed or not self._remaining:
                    self._remaining = batch
                    self._retry_at = 0
                self._renew()
            return self._schedule(batch, now)

    def _schedule(self, batch: tuple[Candidate, ...], now: float) -> StarterPage:
        """Under the cache lock, resume queued work or refresh live receipts."""
        if not self._task or self._task.done():
            if self._remaining and now >= self._retry_at:
                self._task = asyncio.create_task(self._build(self._remaining))
            elif not self._remaining and batch and now >= self._refresh_at:
                # Keep only still-live, unexpired receipts while refreshing.
                self._task = asyncio.create_task(self._build(batch))
        pending = bool(self._task and not self._task.done())
        return StarterPage(
            items=list(self._items),
            pending=pending or bool(self._remaining and 0 < self._retry_at - now <= 1),
        )

    def _renew(self) -> None:
        self._expires = monotonic() + self.settings.starter_cache_seconds
        self._refresh_at = self._expires - min(120, self.settings.starter_cache_seconds * 0.25)

    async def _cancel(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def close(self) -> None:
        await self._cancel()
        if self.shared:
            await self.shared.close()

    async def _check(self, candidate: Candidate) -> Starter | None:
        async with asyncio.timeout(30), self.database.session_factory() as session:
            chat = self.chat_factory(session)
            chat.recorder = self.metrics
            chat.retrieval_engine.recorder = self.metrics
            with self.metrics.activate():
                result = await chat.preview(candidate.query)
                if result.retrieval_trace and result.retrieval_trace.rerank_metadata.get("error"):
                    raise ProviderUnavailableError("rerank", "starter_preflight_failed")
                return await verified(candidate, result, chat)

    async def _admit(self, candidate: Candidate) -> tuple[Starter | None, float]:
        now = monotonic()
        limit = self.settings.starter_checks_per_minute
        while self._checks and self._checks[0] <= now - 60:
            self._checks.popleft()
        if not self._enabled():
            return None, 60
        if self.shared:
            key = content_sha256(self._fingerprint + repr(candidate))
            receipt, token = await self.shared.claim(key, limit)
            if receipt == "budget":
                return None, 60
            if receipt.startswith("running:"):
                return None, 1
            if receipt != "claimed":
                return _restore(candidate, receipt), 0
        elif len(self._checks) >= limit:
            return None, max(0.01, self._checks[0] + 60 - now)
        self._checks.append(now)
        item = await self._check(candidate)
        self.metrics.checks.labels("accepted" if item else "rejected").inc()
        if self.shared:
            await self.shared.finish(key, token, _receipt(candidate, item))
        return item, 0

    async def _build(self, batch: tuple[Candidate, ...]) -> None:
        errors = 0
        self._remaining = ()
        for i, candidate in enumerate(batch):
            if self._index() is not self.runtime.bm25_index:
                return
            try:
                item, delay = await self._admit(candidate)
                if delay:
                    self._remaining = batch[i:]
                    self._retry_at = monotonic() + delay
                    return
            except Exception as exc:
                self.metrics.checks.labels("error").inc()
                errors += 1
                logger.warning("starter_validation_failed", error_type=type(exc).__name__)
                if errors >= 2 or isinstance(
                    exc, (ProviderUnavailableError, SQLAlchemyError, RedisError, ConnectionError)
                ):
                    self._refresh_at = monotonic() + 60
                    return
                item = None
            self._items = [s for s in self._items if s.query != candidate.query]
            if item:
                self._items.append(item)
            self._items.sort(
                key=lambda s: next(i for i, c in enumerate(self._batch) if c.query == s.query)
            )
        self._renew()


def _receipt(candidate: Candidate, item: Starter | None) -> str:
    if not item:
        return "rejected"
    start = " ".join(candidate.evidence.content.split()).index(item.quote)
    return f"{start}:{len(item.quote)}:{content_sha256(item.quote)}"


def _restore(candidate: Candidate, receipt: str) -> Starter | None:
    # Only offsets and a digest cross workers. Reconstruct from live authorized SQL text.
    m = re.fullmatch(r"(\d{1,6}):(\d{1,3}):([a-f0-9]{64})", receipt)
    if not m:
        return None
    source = candidate.evidence
    start = int(m[1])
    quote = " ".join(source.content.split())[start : start + int(m[2])]
    if candidate.anchor not in quote or content_sha256(quote) != m[3]:
        return None
    return Starter(
        query=candidate.query,
        direction=candidate.direction,
        document_id=source.id,
        version=source.version,
        title=source.title,
        chunk_id=source.chunk_id,
        quote=quote,
    )
