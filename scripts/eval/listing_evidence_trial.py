"""Offline, closed-corpus experiment. Never produces a ChatResponse or a body quote."""

from __future__ import annotations

import math
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from typing import NamedTuple
from urllib.parse import urlsplit

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from sqlalchemy.sql import ColumnElement

from app.models import Chunk, Document, Source
from app.rag.output_safety import inspect_model_output, is_safe_external_url
from app.rag.untrusted_content import screen_text
from app.retrieval.models import RetrievalHit

_BOUND = r"(20[0-9]{2})年(以前|之前|以后|之后)发布的"
_LIST = re.compile(
    _BOUND
    + r"《([一-鿿]{4,64}(?:办法|条例|细则|规定))》(?:，限"
    + _BOUND
    + r"文件，)?有哪些[？?]?"
)
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")


@dataclass(frozen=True)
class Window:
    heading: str
    first: date | None
    last: date | None

    def covers(self, day: date) -> bool:
        return (self.first or date.min) <= day <= (self.last or date.max)


@dataclass(frozen=True)
class Selection:
    """Independent snapshot from dispatch, not inferred from retrieved ids."""

    owners: frozenset[str]
    notices: frozenset[str]
    filters: dict[str, str]
    authorized: bool
    same_generation: bool
    evidence_ok: bool


@dataclass(frozen=True)
class Dispatch:
    """Observed channel arguments, independent citation rights and gate support."""

    lexical_filters: dict[str, object]
    vector_filters: dict[str, object]
    citable: frozenset[str]
    supported: tuple[str, ...]


@dataclass(frozen=True)
class FieldSource:
    document_id: str
    version: int
    source_id: int
    title: str
    publish_date: date


@dataclass(frozen=True)
class Trial:
    sources: tuple[FieldSource, ...] = ()
    preview: str = ""


def _safe(text: str) -> bool:
    check = screen_text(text.replace("【", "\n").replace("[", "\n"))
    return not check.suspicious and "role_line_prefix" not in check.kinds


def _parse(query: str) -> Window | None:
    if type(query) is not str or not (match := _LIST.fullmatch(query)):
        return None
    year, op, heading, y2, op2 = match.groups()
    if not _safe(heading):
        return None
    first = last = None
    for value, relation in ((year, op), (y2, op2)):
        if value and relation.endswith("前"):
            last = date(int(value) - 1, 12, 31)
        elif value:
            first = date(int(value) + 1, 1, 1)
    if y2 and (first is None or last is None or first > last):
        return None
    return Window(heading, first, last)


def _in_scope(window: Window, selection: Selection) -> bool:
    if any(
        x is not True
        for x in (
            selection.authorized,
            selection.same_generation,
            selection.evidence_ok,
        )
    ):
        return False
    if (
        type(selection.owners) is not frozenset
        or type(selection.notices) is not frozenset
    ):
        return False
    if not selection.owners or selection.owners & selection.notices:
        return False
    limits = {}
    if window.first:
        limits["publish_date_gte"] = window.first.isoformat()
    if window.last:
        limits["publish_date_lte"] = window.last.isoformat()
    if selection.notices:
        return len(limits) == 2 and selection.filters == {}
    return selection.filters == limits


def _usable(hit: RetrievalHit, *, dense: bool) -> bool:
    if (
        type(hit.score) not in (float, int)
        or (type(hit.score) is int and hit.score.bit_length() > 1023)
        or not math.isfinite(hit.score)
        or hit.score < (-1 if dense else 0)
    ):
        return False
    if any(
        type(k) is not str or not _ID.fullmatch(k)
        for k in (hit.chunk_id, hit.document_id)
    ):
        return False
    if (
        type(hit.content) is not str
        or not hit.content.strip()
        or not _safe(hit.content)
    ):
        return False
    meta = hit.metadata
    if not all(
        type(meta.get(k)) is int and meta[k] > 0
        for k in ("document_version", "source_id")
    ):
        return False
    return all(
        meta.get(k) is None
        for k in ("attachment_id", "page_number", "attachment_snapshot")
    )


class _Current(NamedTuple):
    document_id: str
    title: str
    source_url: str
    content: str
    version: int
    publish_date: date
    city: str
    issuing_authority: str
    source_id: int
    name: str
    official_status: str
    final_status: str
    index_status: str
    enabled: bool
    domain: str
    chunk_id: str
    duplicate_of_document_id: int | None
    parent_document_id: int | None
    body: str
    digest: str
    region: str | None
    source_city: str | None
    source_region: str | None


def _snapshot(
    lanes: tuple[list[RetrievalHit], ...], selection: Selection
) -> dict[str, tuple[object, ...]]:
    if len(lanes) != 3:
        return {}
    by_chunk: dict[str, tuple[object, ...]] = {}
    # Raw cosine similarity may be negative. The final ranked list
    # independently retains its non-negative threshold.
    for index, lane in enumerate(lanes):
        if not 1 <= len(lane) <= 120 or not all(
            _usable(hit, dense=index == 1) for hit in lane
        ):
            return {}
        ids = {h.chunk_id for h in lane}
        if index == 2 and not ids <= by_chunk.keys():
            return {}
        if len(ids) != len(lane):
            return {}
        if {h.document_id for h in lane} != selection.owners | selection.notices:
            return {}
        for hit in lane:
            identity = _fields(hit)
            if by_chunk.setdefault(hit.chunk_id, identity) != identity:
                return {}
    return by_chunk


def _fields(hit: RetrievalHit) -> tuple[object, ...]:
    meta = hit.metadata
    return (
        hit.document_id,
        hit.title,
        hit.source_url,
        hit.content,
        meta.get("document_version"),
        meta.get("publish_date"),
        meta.get("city"),
        meta.get("issuing_authority"),
        meta.get("source_id"),
        meta.get("source_name"),
        meta.get("official_status"),
        meta.get("region"),
    )


@asynccontextmanager
async def _reader(session: AsyncSession) -> AsyncIterator[AsyncSession]:
    if session.in_transaction():
        yield session
    elif isinstance(session.bind, AsyncEngine):
        async with AsyncSession(session.bind) as reader:
            yield reader
    else:
        raise ValueError("an isolated reader is required")


def _references(window: Window) -> tuple[str, ...]:
    names = [window.heading]
    match = re.match(r"[一-鿿]{1,6}?市", window.heading)
    if match and len(local := window.heading[match.end() :]) >= 6:
        names.append(local)
    return tuple(f"《{name}》" for name in names)


def _catalogue(window: Window, selection: Selection) -> ColumnElement[bool]:
    selected = or_(
        Document.title == window.heading,
        Document.document_id.in_(selection.owners | selection.notices),
    )
    if not window.first or not window.last:
        return selected
    # In this bounded experiment, even simultaneous loss in dispatch and
    # retrieval must not hide a later explicit challenge. This predicate
    # can only veto a preview. It never grants citation rights.
    mentions = [
        or_(Document.title.contains(name), Document.content.contains(name))
        for name in _references(window)
    ]
    return or_(
        selected,
        and_(
            or_(Document.publish_date > window.last, Document.publish_date.is_(None)),
            or_(*mentions),
        ),
    )


async def _read(
    session: AsyncSession, window: Window, selection: Selection, chunks: set[str]
) -> list[_Current]:
    # Keep unreturned same-title records visible to this completeness check.
    statement = (
        select(
            Document.document_id,
            Document.title,
            Document.source_url,
            Chunk.content,
            Document.version,
            Document.publish_date,
            Document.city,
            Document.issuing_authority,
            Document.source_id,
            Source.name,
            Source.official_status,
            Document.final_status,
            Document.index_status,
            Source.enabled,
            Source.domain,
            Chunk.chunk_id,
            Document.duplicate_of_document_id,
            Document.parent_document_id,
            Document.content,
            Chunk.content_hash,
            Document.region,
            Source.city,
            Source.region,
        )
        .select_from(Document)
        .outerjoin(Source, Source.id == Document.source_id)
        .outerjoin(
            Chunk,
            and_(
                Chunk.document_id == Document.id,
                Chunk.chunk_id.in_(chunks),
                Chunk.vector_status == "indexed",
                Chunk.attachment_id.is_(None),
                Chunk.attachment_snapshot.is_(None),
                Chunk.page_number.is_(None),
            ),
        )
        .where(_catalogue(window, selection))
        .limit(361)
    )
    async with _reader(session) as reader:
        with reader.no_autoflush:
            return [_Current(*row) for row in await reader.execute(statement)]


def _trusted(row: _Current) -> bool:
    if (row.final_status, row.index_status, row.enabled, row.official_status) != (
        "approved",
        "indexed",
        True,
        "official",
    ):
        return False
    if (
        row.content not in row.body
        or sha256(row.content.encode()).hexdigest() != row.digest
    ):
        return False
    if row.source_city is not None and row.source_city != row.city:
        return False
    if row.source_region is not None and row.source_region != row.region:
        return False
    if row.duplicate_of_document_id is not None or row.parent_document_id is not None:
        return False
    if (
        not is_safe_external_url(row.source_url)
        or urlsplit(row.source_url).hostname != row.domain
    ):
        return False
    return all(
        type(x) is str and x.strip() and _safe(x)
        for x in (row.name, row.title, row.city, row.issuing_authority)
    )


def _bound(fields: tuple[object, ...], row: _Current) -> bool:
    return fields == (
        row.document_id,
        row.title,
        row.source_url,
        row.content,
        row.version,
        row.publish_date.isoformat(),
        row.city,
        row.issuing_authority,
        row.source_id,
        row.name,
        row.official_status,
        row.region,
    )


def _notice(window: Window, row: _Current) -> bool:
    return (
        window.last is not None
        and row.publish_date > window.last
        and row.title != window.heading
        and _city(window.heading, row.city)
        and any(
            token in row.title or token in row.body for token in _references(window)
        )
    )


def _project(
    window: Window,
    selection: Selection,
    hits: dict[str, tuple[object, ...]],
    rows: list[_Current],
) -> Trial:
    owners: dict[str, FieldSource] = {}
    seen = set()
    regions = set()
    if len(rows) > 360:
        return Trial()
    for row in rows:
        if not row.publish_date:
            return Trial()
        if row.title == window.heading and not window.covers(row.publish_date):
            continue
        if (
            row.chunk_id not in hits
            or not _trusted(row)
            or not _bound(hits[row.chunk_id], row)
        ):
            return Trial()
        seen.add(row.chunk_id)
        regions.add(row.region)
        if row.document_id in selection.notices:
            if not _notice(window, row):
                return Trial()
            continue
        if row.title != window.heading or not _city(row.title, row.city):
            return Trial()
        owners[row.document_id] = FieldSource(
            row.document_id, row.version, row.source_id, row.title, row.publish_date
        )
    if len(regions) != 1 or seen != hits.keys() or owners.keys() != selection.owners:
        return Trial()
    items = tuple(
        sorted(owners.values(), key=lambda c: (c.publish_date, c.document_id))
    )
    header = "仅列出实验目录中已核对的题名和发布日期，不说明现行效力。"
    text = header + "".join(
        f"《{item.title}》发布于{item.publish_date.isoformat()}。" for item in items
    )
    if not _safe(text) or not inspect_model_output(text, ()).safe:
        return Trial()
    return Trial(items, text)


def _city(title: str, city: str) -> bool:
    match = re.match(r"[一-鿿]{1,6}?市", title)
    return match is not None and match[0] == city


async def observe(
    session: AsyncSession,
    query: str,
    selection: Selection,
    *,
    lexical: list[RetrievalHit],
    vector: list[RetrievalHit],
    final: list[RetrievalHit],
) -> Trial:
    """Controlled fixtures only. For channel traces use observe_dispatch."""
    if session.dirty or session.deleted or session.new:
        return Trial()
    window = _parse(query)
    if window is None or not _in_scope(window, selection):
        return Trial()
    hits = _snapshot((lexical, vector, final), selection)
    if not hits:
        return Trial()
    rows = await _read(session, window, selection, set(hits))
    if not _in_scope(window, selection) or hits != _snapshot(
        (lexical, vector, final), selection
    ):
        return Trial()
    return _project(window, selection, hits, rows)


def _authorized(
    selection: Selection, proof: Dispatch, final: list[RetrievalHit]
) -> bool:
    if (
        type(proof) is not Dispatch
        or type(selection.filters) is not dict
        or type(selection.owners) is not frozenset
        or type(selection.notices) is not frozenset
    ):
        return False
    expected = {
        **selection.filters,
        "_publication_ids": selection.owners | selection.notices,
    }
    for actual in (proof.lexical_filters, proof.vector_filters):
        if (
            type(actual) is not dict
            or type(actual.get("_publication_ids")) is not frozenset
        ):
            return False
        if actual != expected:
            return False
    if type(proof.citable) is not frozenset or proof.citable != selection.owners:
        return False
    if (
        type(proof.supported) is not tuple
        or not 1 <= len(proof.supported) == len(final) <= 120
    ):
        return False
    if not all(type(value) is str for value in proof.supported):
        return False
    return set(proof.supported) == {hit.chunk_id for hit in final}


async def observe_dispatch(
    session: AsyncSession,
    query: str,
    selection: Selection,
    proof: Dispatch,
    *,
    lexical: list[RetrievalHit],
    vector: list[RetrievalHit],
    final: list[RetrievalHit],
) -> Trial:
    """Verify actual branch filters and the gate's chunk-level support."""
    if not _authorized(selection, proof, final):
        return Trial()
    result = await observe(
        session, query, selection, lexical=lexical, vector=vector, final=final
    )
    return result if _authorized(selection, proof, final) else Trial()
