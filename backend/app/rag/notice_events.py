"""Extract typed timing events in source order, then evaluate the complete document."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from itertools import groupby

from app.policy_intelligence.extraction import parse_calendar_date
from app.policy_intelligence.identity import document_number_mentions
from app.rag.notice_denial import complete_denial
from app.rag.notice_relations import Event, EventKind, EventOwner, Relation, conflict
from app.rag.notice_scope import Participant, _NoticeScope, _subjectless_date
from app.rag.policy_names import NoticeNames, Role, mentions
from app.rag.policy_terms import (
    CONTACT_FIELDS,
    MONEY_EVIDENCE,
    MONEY_FIELDS,
    PERCENT_EVIDENCE,
    PERCENT_FIELDS,
)
from app.rag.timing_syntax import (
    _BACKGROUND,
    _CALENDAR,
    _CESSATION,
    _CHANGE,
    _CONDITION,
    _EVENT,
    _EVENT_FIELD,
    _INCIDENTAL,
    _NAMED,
    _OTHER_DATE,
    _RELATED_TITLE,
    _SELF,
    _WHEN,
    Timing,
    _changes_event,
    _notice_dependency,
    _parts,
)
from app.retrieval import RetrievalHit


def _notice_group(hit: RetrievalHit) -> tuple[object, ...]:
    return (
        hit.document_id,
        hit.title,
        hit.metadata.get("document_version"),
        hit.metadata.get("attachment_id"),
    )


def _position(hit: RetrievalHit) -> int | None:
    index = hit.metadata.get("chunk_index")
    return index if type(index) is int and index >= 0 else None


@dataclass(frozen=True)
class _Clause:
    text: str = ""
    owner: EventOwner | None = None
    keys: tuple[str, ...] = ()

    def supplies_field(self, part: str) -> bool:
        """Carry the field, never a date or a different clause's explicit subject."""
        body = _NAMED.sub("", part)
        return bool(
            _EVENT_FIELD.search(_NAMED.sub("", self.text))
            and _CHANGE.search(body)
            and not _EVENT.search(body)
            and not _INCIDENTAL.search(body)
            and not _OTHER_DATE.search(body)
        )

    def implicit_owner(
        self, part: str, scope: _NoticeScope, topic: EventOwner | None, inherited: bool
    ) -> EventOwner | None:
        if _SELF.match(part) and not part.startswith("本办法"):
            return None
        if inherited:
            return self.owner or EventOwner.UNCERTAIN
        if not _ellipsis(part, self.text):
            return None
        # The immediately preceding subject can still veto an older section
        # even when it introduced an ancillary field rather than a new topic.
        if self.owner is not None and self.owner.blocks_old_date and _subjectless_date(part):
            return EventOwner.UNCERTAIN
        if topic is not None:
            return topic
        if self.text:
            return scope.antecedent(self.text, part)
        return EventOwner.UNCERTAIN if scope.weak_link else None


_NEGATED_CHANGE = re.compile(rf"不(?:作|予)?(?:{_CHANGE.pattern})$")
_UNCHANGED = re.compile(rf"(?:不变|继续(?:{_EVENT.pattern}))$")
_OTHER_FIELDS = MONEY_FIELDS + PERCENT_FIELDS + CONTACT_FIELDS


def _other_field(body: str) -> bool:
    """A distinct field or affirmative preservation ends implicit date sharing."""
    if _EVENT.search(body):
        return False
    return bool(
        _INCIDENTAL.search(body)
        or _OTHER_DATE.fullmatch(body.lstrip("与及和、已"))
        or (_OTHER_DATE.search(body) and (_WHEN.search(body) or _CALENDAR.search(body)))
        or MONEY_EVIDENCE.search(body)
        or PERCENT_EVIDENCE.search(body)
        or any(term in body for term in _OTHER_FIELDS)
    )


def _ellipsis(part: str, previous: str) -> bool:
    if _EVENT.search(part):
        return True
    if not _CESSATION.search(part):
        return False
    return any(mentions(part)) or not _INCIDENTAL.search(previous)


def _links(part: str, nodes: tuple[Participant, ...]) -> tuple[Relation, ...]:
    """A field complement or time anchor supplies the date to the subject.
    A coordinated subject with a shared commencement predicate is symmetric.
    """
    if len(nodes) < 2 or _BACKGROUND.search(part) or _CALENDAR.search(part):
        return ()
    first, second = nodes[:2]
    between = part[first.end : second.start]
    tail = _NAMED.sub("", part[second.end :])
    if _EVENT_FIELD.search(between) or len(_EVENT.findall(tail)) > 1:
        return tuple(Relation(n.key, first.key) for n in nodes[1:])
    if _EVENT.search(tail) and second.role is not Role.BASIS:
        return tuple(Relation(first.key, n.key, symmetric=True) for n in nodes[1:])
    return ()


def _excludes(body: str) -> bool:
    """Only a negative scope predicate can exempt an implicit reference."""
    # C6 is a closed set. Negating another predicate cannot establish
    # that the event leaves the policy in force.
    if _NEGATED_CHANGE.search(body) or _UNCHANGED.search(body):
        return True
    if _EVENT.search(body) or _CESSATION.search(body) or _CONDITION.search(body):
        return False
    # Scope polarity is independent of whether the policy is the
    # grammatical subject or object. Do not absorb another predicate.
    prefix, negative, predicate = body.partition("不")
    return bool(negative and predicate in {"涉及", "受影响"} and not _CALENDAR.search(prefix))


def _reaffirmed(body: str, timing: Timing) -> bool:
    if not _EVENT.search(body):
        return False
    days = [parse_calendar_date(m[0]) for m in _CALENDAR.finditer(body)]
    if days:
        return all(d and d.isoformat() in timing.values for d in days)
    return False


def _context_only(part: str, nodes: tuple[Participant, ...]) -> bool:
    """Separate a heading and subordinate context from a claim about the date."""
    if not nodes:
        return False
    first = nodes[0]
    prefix = part[: first.start].removesuffix("《")
    tail = part[first.end :].removeprefix("》")
    if part == f"《{first.key}》":
        return True
    if first.role is Role.REVISION_TARGET and prefix and "如下" in tail:
        return True
    if first.role is Role.MENTION and prefix.startswith("为") and not _EVENT.search(tail):
        return True
    return bool(_EVENT.match(tail) and tail.endswith("以来"))


@dataclass(frozen=True)
class _Disposition:
    body: str
    inherited: bool
    links: tuple[Relation, ...]
    nodes: tuple[Participant, ...]

    def classify(self, part: str, timing: Timing, local: bool) -> EventKind:
        body = _NEGATED_CHANGE.sub("", self.body)
        if _notice_dependency(part) or _changes_event(body, timing, inherited_field=self.inherited):
            return EventKind.CONDITION if _CONDITION.search(body) else EventKind.CHANGE
        if _excludes(self.body):
            return EventKind.EXCLUDED
        if _reaffirmed(body, timing):
            return EventKind.REAFFIRMED
        if self.links:
            return EventKind.LINK
        if _other_field(body):
            return EventKind.OTHER_FIELD
        if _context_only(part, self.nodes):
            return EventKind.MENTION
        if local and re.search(r"前[一二三四五六七八九十]?[项条款]", body):
            return EventKind.BACK_REFERENCE
        if local or _EVENT_FIELD.search(body):
            return EventKind.REFERENCE
        if any(r.role is Role.BASIS for r in mentions(part)):
            return EventKind.BASIS
        return EventKind.MENTION


@dataclass
class _Extractor:
    """One pass over source order resolves local identity, never graph reachability."""

    scope: _NoticeScope
    timing: Timing
    topic: _Clause = _Clause()
    previous: _Clause = _Clause()
    antecedent: str = ""
    records: list[Event] = field(default_factory=list)
    unordered_target: bool = False

    def read(self, hit: RetrievalHit, index: int | None) -> None:
        for content in self.scope.names.segments(hit.content, index):
            for i, sentence in enumerate(_parts(content)):
                if i:
                    self.previous = _Clause()
                for part, owner, opens in self.scope.clauses(sentence):
                    self._record(hit.chunk_id, part, owner, opens)
            if not content.endswith(("，", ",")):
                self.previous = _Clause()

    def _implicit(self, part: str, inherited: bool) -> EventOwner | None:
        if self.antecedent and _subjectless_date(part) and self.topic.owner is None:
            return self.scope.antecedent(self.antecedent, part)
        return self.previous.implicit_owner(part, self.scope, self.topic.owner, inherited)

    def _record(self, chunk_id: str, part: str, owner: EventOwner | None, opens: bool) -> None:
        nodes = self.scope.participants(part)
        keys = self.scope.subject_keys(nodes, owner)
        body = _NAMED.sub("", part).replace(self.scope.target.title, "")
        local = self.scope.local_target(part, owner)
        inherited = self.previous.supplies_field(part) and not _other_field(body)
        disposition = _Disposition(body, inherited, _links(part, nodes), nodes)
        kind = disposition.classify(part, self.timing, local)
        bound = owner or self._implicit(part, inherited)
        if bound is None and keys and kind in (EventKind.CHANGE, EventKind.CONDITION):
            bound = EventOwner.UNCERTAIN
        if _INCIDENTAL.search(body) and not _EVENT.search(body):
            bound = None
        subjects = keys or self._implicit_keys(bound)
        temporal = inherited or bool(_EVENT.search(body))
        self.records.append(
            Event(
                chunk_id,
                part,
                kind,
                bound,
                subjects,
                disposition.links,
                temporal,
                owner is None and not _SELF.match(part) and _ellipsis(part, self.previous.text),
            )
        )
        self._advance(_Clause(part, bound, subjects), kind, opens, local, keys)

    def _implicit_keys(self, bound: EventOwner | None) -> tuple[str, ...]:
        if self.topic.keys and self.topic.owner == bound:
            return self.topic.keys
        if bound is EventOwner.OTHER:
            return self.scope.subject_keys((), bound)
        return self.previous.keys

    def _advance(
        self, clause: _Clause, kind: EventKind, opens: bool, local: bool, keys: tuple[str, ...]
    ) -> None:
        self.previous = clause
        if keys or document_number_mentions(clause.text):
            self.antecedent = clause.text if len(keys) == 1 else ""
        if kind in (EventKind.EXCLUDED, EventKind.REAFFIRMED, EventKind.LINK, EventKind.BASIS):
            return
        # A non-date fact does not consume the subject of a later date.
        if opens or local:
            self.topic = clause


def _confirm_original_schedule(reader: _Extractor, target: str) -> None:
    """C6 applies only to a complete affirmation with no competing clause.

    Keep the original parsing of pronouns, conditions and subsequent changes.
    A neutral heading can bind the single statement to the target.
    """
    if len(reader.records) not in (1, 2):
        return
    event = reader.records[-1]
    if event.kind is not EventKind.CHANGE or event.subjects != (target,):
        return
    subjects = {target, f"《{target}》"}
    if len(reader.records) == 2:
        heading = reader.records[0]
        if (
            heading.kind is not EventKind.MENTION
            or heading.owner is not EventOwner.TARGET
            or heading.subjects != (target,)
            or not re.fullmatch(
                rf"(?:现)?对《{re.escape(target)}》作(?:如下|以下)(?:调整|说明)", heading.clause
            )
        ):
            return
        if event.owner is EventOwner.TARGET:
            subjects.add("该办法")
    if event.clause in {f"{subject}仍按原定日期施行" for subject in subjects}:
        reader.records[-1] = replace(event, kind=EventKind.REAFFIRMED)


def _document_conflict(
    hits: list[RetrievalHit], target: RetrievalHit, timing: Timing, titles: frozenset[str]
) -> bool:
    scope = _NoticeScope(target, NoticeNames(titles))
    compatible = [hit for hit in hits if scope.compatible(hit)]
    if not compatible:
        return False
    title = compatible[0].title
    if compatible[0].metadata.get("attachment_id") is None:
        scope.names.expand(title)
    named = scope.title_owner(title) if _RELATED_TITLE.search(title) else None
    if named and named.blocks_old_date and _changes_event(title.replace(target.title, ""), timing):
        return True
    if len(hits) == 1 and complete_denial(hits[0], target.title):
        return False
    reader = _Extractor(scope, timing, _Clause(title, named, scope.subject_keys((), named)))
    _read_chunks(reader, compatible)
    # Inspect the original text before sentence splitting erases question marks.
    if len(hits) == 1 and not re.search(
        r"[?？]|征求意见|草案|拟稿", title + "\n" + hits[0].content
    ):
        _confirm_original_schedule(reader, target.title)
    return conflict(reader.records, target.title, unordered_target=reader.unordered_target)


def _read_chunks(reader: _Extractor, hits: list[RetrievalHit]) -> None:
    def position(hit: RetrievalHit) -> int:
        index = _position(hit)
        return -1 if index is None else index

    pending: RetrievalHit | None = None
    last = None
    for pos, group in groupby(sorted(hits, key=position), key=position):
        chunks = list(group)
        ordered = len(chunks) == 1 and pos >= 0
        adjacent = last is not None and last + 1 == pos and ordered
        if pending is not None:
            # Restore an unfinished clause only across unambiguous adjacent
            # cuts. Its predicate and any declaration belong to the closing hit.
            if adjacent and pending.content.rstrip()[-1:] not in "。；;！？：:，,":
                chunks[0] = replace(chunks[0], content=pending.content + chunks[0].content)
            else:
                reader.read(pending, last)
        if not adjacent:
            reader.previous = _Clause()
            reader.antecedent = ""
        pending = chunks[0] if ordered else None
        last = pos if ordered else None
        if not ordered:
            _unordered(reader, chunks)
    if pending is not None:
        reader.read(pending, last)


def _unordered(reader: _Extractor, chunks: list[RetrievalHit]) -> None:
    """No cross-chunk declaration, pronoun or positive assignment without order."""
    for hit in chunks:
        local = _NoticeScope(reader.scope.target, NoticeNames(reader.scope.names.titles))
        if hit.metadata.get("attachment_id") is None:
            local.names.expand(hit.title)
        isolated = _Extractor(local, reader.timing, reader.topic)
        isolated.read(hit, None)
        reader.records.extend(isolated.records)
        if isolated.topic.owner and isolated.topic.owner.blocks_old_date:
            reader.unordered_target = True


def notice_conflict(target: RetrievalHit, timing: Timing, context: Sequence[RetrievalHit]) -> bool:
    groups: dict[tuple[object, ...], list[RetrievalHit]] = {}
    for hit in context:
        if hit.document_id != target.document_id:
            groups.setdefault(_notice_group(hit), []).append(hit)
    for hits in groups.values():
        titles = frozenset(
            h.title
            for h in context
            if h.document_id != hits[0].document_id and h.title != hits[0].title
        )
        if _document_conflict(hits, target, timing, titles):
            return True
    return False
