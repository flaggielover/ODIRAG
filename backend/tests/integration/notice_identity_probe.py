"""Offline event diagnostic. No application imports this module; no answer is produced."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from app.policy_intelligence.identity import document_number_mentions
from app.rag.notice_events import _Clause, _Extractor
from app.rag.notice_relations import EventKind, EventOwner, conflict
from app.rag.notice_scope import Exclusion, _NoticeScope
from app.rag.policy_names import NoticeNames
from app.rag.revision_conflict import _display_name
from app.rag.timing import policy_timing
from app.rag.timing_syntax import _CALENDAR, _EVENT, _STOP
from app.retrieval import RetrievalHit


@dataclass(frozen=True)
class Issuer:
    authority: str
    abbreviation: str
    host: str


@dataclass(frozen=True)
class Record:
    """Pinned source text, not a retrieval payload."""

    doc_id: str
    version: int
    title: str
    number: str | None
    issuer: Issuer
    published: date
    body: str

    @property
    def url(self):
        return f"https://{self.issuer.host}/{self.doc_id}"


@dataclass(frozen=True)
class Docket:
    """Synthetic external review of one specific notice targeting one specific instrument."""

    asked: Record
    notice: Record
    amended: Record
    event_day: date


@dataclass(frozen=True)
class Observed:
    record: Record
    source_id: int
    chunk_id: str


@dataclass(frozen=True)
class Register:
    """Independently pinned synthetic issuer records and reviewed directed links.

    Matching only by the number across a corpus is never enough. The source ID,
    issuer, exact revision and text must match the records named in this case.
    """

    instruments: tuple[Record, ...]
    links: tuple[tuple[Record, Record], ...]

    def binds(self, docket: Docket) -> bool:
        for expected in (docket.asked, docket.amended):
            records = [r for r in self.instruments if r.doc_id == expected.doc_id]
            if records != [expected] or type(expected.version) is not int or expected.version < 1:
                return False
        links = [p for p in self.links if p[0].doc_id == docket.notice.doc_id]
        return links == [(docket.notice, docket.amended)]


def _bare_notice(title: str, target: RetrievalHit) -> bool:
    # A reviewed body cannot settle a contradictory or provisional heading.
    return bool(
        title
        and _display_name(target) not in "".join(title.split())
        and "号" not in title
        and not document_number_mentions(title)
        and "《" not in title
        and not any(p.search(title) for p in (_CALENDAR, _EVENT, _STOP))
        and not any(t in title for t in ("征求意见", "附件", "?", "？"))
    )


def _exact_number(doc: Record) -> bool:
    displayed = document_number_mentions(doc.title)
    if "号" in doc.title and (len(displayed) != 1 or displayed[0].key != doc.number):
        return False
    refs = document_number_mentions(doc.number or "")
    return bool(
        len(refs) == 1
        and refs[0].issuer == doc.issuer.abbreviation
        and refs[0].raw == refs[0].key == doc.number
    )


def _separate(docket: Docket) -> bool:
    owner, other, notice = docket.asked, docket.amended, docket.notice
    ids = {owner.doc_id, other.doc_id, notice.doc_id}
    return (
        len(ids) == 3
        and _exact_number(owner)
        and _exact_number(other)
        and owner.number != other.number
        and owner.issuer.authority != other.issuer.authority
        and owner.issuer.host != other.issuer.host
        and owner.issuer.abbreviation != other.issuer.abbreviation
        and notice.issuer == other.issuer
        and other.published < notice.published
    )


def _matches(hit: RetrievalHit, row: Observed) -> bool:
    record = row.record
    metadata = hit.metadata
    return bool(
        hit.document_id == record.doc_id
        and hit.chunk_id == row.chunk_id
        and hit.title == record.title
        and hit.content == record.body
        and hit.source_url == record.url
        and type(metadata.get("document_version")) is int
        and metadata["document_version"] == record.version
        and type(metadata.get("source_id")) is int
        and metadata["source_id"] == row.source_id
        and metadata.get("issuing_authority") == record.issuer.authority
        and metadata.get("document_number") == record.number
        and metadata.get("publish_date") == record.published.isoformat()
        and metadata.get("official_status") == "official"
        and type(metadata.get("chunk_index")) is int
        and metadata["chunk_index"] == 0
        and metadata.get("attachment_id") is None
        and metadata.get("page_number") is None
        and not any(k.startswith("target_") for k in metadata)
    )


def _pair(docket: Docket, inventory: Sequence[Observed], hits: Sequence[RetrievalHit]):
    # Require the entire independent two-record fixture, not two top-k results.
    if len(inventory) != 2 or len(hits) != 2:
        return
    rows = {r.record.doc_id: r for r in inventory}
    pool = {h.document_id: h for h in hits}
    if len(rows) != 2 or rows.keys() != pool.keys():
        return
    if len({h.chunk_id for h in hits}) != 2 or len({r.source_id for r in inventory}) != 2:
        return
    for expected in (docket.asked, docket.notice):
        row = rows.get(expected.doc_id)
        if row is None or row.record != expected or not _matches(pool[expected.doc_id], row):
            return
    return pool[docket.asked.doc_id], pool[docket.notice.doc_id]


def _event(target, notice):
    scope = _NoticeScope(target, NoticeNames(frozenset({target.title})))
    scope.names.expand(notice.title)
    owner = scope.title_owner(notice.title)
    reader = _Extractor(
        scope, policy_timing(target), _Clause(notice.title, owner, scope.subject_keys((), owner))
    )
    reader.read(notice, 0)
    if len(reader.records) == 1:
        return reader.records[0]
    return None


def audit(
    register: Register,
    docket: Docket | None,
    inventory: Sequence[Observed],
    hits: Sequence[RetrievalHit],
) -> Exclusion | None:
    """Return a proposed exclusion for this event only, never modify actual evidence."""
    if docket is None or not register.binds(docket) or not _separate(docket):
        return None
    pair = _pair(docket, inventory, hits)
    if not pair:
        return None
    target, notice = pair
    date_ = docket.event_day
    expected = f"{docket.amended.number}施行日期推迟至{date_.year}年{date_.month}月{date_.day}日"
    if not _bare_notice(notice.title, target) or notice.content != expected + "。":
        return None
    event = _event(target, notice)
    if not event or event.clause != expected or event.kind is not EventKind.CHANGE:
        return None
    if (
        event.owner is not EventOwner.UNCERTAIN
        or event.subjects
        or event.relations
        or event.implicit
    ):
        return None
    if not event.commencement or not conflict([event], target.title):
        return None
    other = docket.amended
    return Exclusion(
        event.clause, ((other.doc_id, other.url), (other.number, other.issuer.authority))
    )
