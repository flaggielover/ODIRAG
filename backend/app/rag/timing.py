"""Narrow policy commencement evidence for chat, without inferring current legal status."""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from itertools import groupby

from app.policy_intelligence.extraction import (
    PolicyFactExtractor,
    date_pattern,
    parse_calendar_date,
)
from app.policy_intelligence.identity import document_number_key, document_number_mentions
from app.rag.policy_names import (
    Mention,
    NoticeNames,
    Role,
    competing_designation,
    independent_topic,
    matches,
    mentions,
    outside_instruments,
    possible_alias,
)
from app.retrieval import RetrievalHit


class TimingKind(StrEnum):
    ABSOLUTE = "absolute"
    RELATIVE = "relative"
    INTERVAL = "interval"
    CONDITIONAL = "conditional"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Timing:
    kind: TimingKind
    quote: str = ""
    values: tuple[str, ...] = ()

    @property
    def supported(self) -> bool:
        return self.kind in {TimingKind.ABSOLUTE, TimingKind.RELATIVE, TimingKind.INTERVAL}


_UNKNOWN = Timing(TimingKind.UNKNOWN)
_EVENT = re.compile(r"施行|生效|实行|执行|实施")
_EVENT_FIELD = re.compile(r"(?:施行|实施|生效|执行|实行)(?:日期|时间|期限)")
_WHEN = re.compile(r"什么时候|何时|日期|时间|哪天|哪日|期限|从何时")
_STOP = re.compile(
    r"不(?:再|予)?(?:施行|实施|执行|生效)|停止|中止|暂缓|暂不|尚不|暂停|延期|推迟|延后|并非|不自|不是自|不再|不予|原定|废止|失效|撤销|作废|尚未|待定|草案|征求意见|拟自"
)
_CONDITION = re.compile(
    r"须经|经.{0,16}(?:批准|同意)|批准后|通过后|同意后|备案后|满足|条件下|前提下|待.+后|如若|若|方可|视.+而定"
)
_OTHER = re.compile(
    r"旧|历史|上版|上一版|原(?:有|来)?(?:办法|规定|政策|文件|条例)|此前|曾于|项目|活动|申报|工程|试点|事项|附件"
)
_SELF = re.compile(
    r"本(?:实施)?(?:办法|规定|细则|通知|方案|标准|意见|条例|决定|公告|指南|措施|规范|制度|政策|文件|规则)"
)
_RELATIVE = re.compile(
    r"自(?:印发|发布|公布)(?:或(?:印发|发布|公布))?之日起(?:[0-9一二三四五六七八九十百]+日后)?(?:正式)?(?:施行|实施|执行|实行|生效)"
)
_RANGE = re.compile(
    rf"(?:施行期限|施行期|执行期限|实施期限)(?:为|是|[:：])?自?"
    rf"(?P<start>{date_pattern('start',iso=True)})起?至(?P<end>{date_pattern('end',iso=True)})止?"
)
_FIELD = re.compile(
    rf"(?:施行|实施|执行|实行|生效)(?:日期|时间)(?:为|是|[:：])?(?P<day>{date_pattern(iso=True)})"
)
_CALENDAR = re.compile(date_pattern(iso=True))


def asks_effective_date(question: str) -> bool:
    subject_free = re.sub(r"实施(?:细则|方案|办法|意见|条例)", "", question)
    return bool(_WHEN.search(subject_free) and _EVENT.search(subject_free))


def _subject_clause(sentence: str, title: str) -> str | None:
    """An omitted subject is allowed for a bare provision, not after a foreign topic."""
    clause = sentence
    explicit = f"《{title}》"
    if re.search(r"原《|旧《", clause):
        return None
    if clause.startswith(explicit):
        clause = clause[len(explicit) :]
    if _OTHER.search(clause) or "《" in clause:
        return None
    return clause


_ARTICLE = re.compile(r"^第[一二三四五六七八九十百零〇0-9]+条")
_NAMED = re.compile(r"《([^》]+)》")
_CESSATION = re.compile(r"废止|失效|作废|撤销|暂缓|延期|延后|推迟|暂停|中止|延至|顺延")
_INCIDENTAL = re.compile(
    r"截止|截至|申请期限|受理|补贴资格|申请资格|申报|项目|活动|处罚|期限届满|期满"
)
_CHANGE = re.compile(r"改为|调整|变更|修改|修订|顺延|改至|更正")
_RELATED_TITLE = re.compile(r"关于|通知|解释|修订|延期|废止|决定|解读")


def introductory_subject(hit: RetrievalHit) -> str | None:
    """Only expand a self-reference when its document type matches the cited title."""
    match = _SELF.match(hit.content.lstrip())
    return match[0] if match and hit.title.strip().endswith(match[0][1:]) else None


def _foreign(part: str, title: str) -> bool:
    body = part.replace(f"《{title}》", "")
    return bool(_NAMED.search(body) or _OTHER.search(body) or _INCIDENTAL.search(body))


def _local_clauses(sentence: str, title: str) -> list[str]:
    """Carry a policy subject across commas only until another topic takes over."""
    result = []
    inherit = False
    for i, raw in enumerate(re.split(r"[，,]", sentence)):
        part = _ARTICLE.sub("", raw)
        if _foreign(part, title) and not part.startswith(("待", "经", "须经")):
            inherit = False
            continue
        explicit = bool(_SELF.match(part) or part.startswith(f"《{title}》"))
        if not i or explicit or inherit or _CONDITION.search(part):
            result.append(part)
        inherit = explicit or bool(_EVENT.search(part))
    return result


def _restricted(parts: list[str]) -> bool:
    """A dependent condition can precede or follow the effective clause."""
    event = any(_EVENT.search(part) for part in parts)
    for part in parts:
        if _CESSATION.search(part) or (_STOP.search(part) and _EVENT.search(part)):
            return True
        if event and (
            _CONDITION.search(part) or (_EVENT_FIELD.search(part) and _CHANGE.search(part))
        ):
            return True
    return False


def timing_blocked(hit: RetrievalHit) -> bool:
    return bool(
        _STOP.search(hit.title)
        or hit.metadata.get("policy_status")
        in {"repealed", "expired", "suspended", "废止", "失效", "已废止"}
    )


def policy_timing(hit: RetrievalHit) -> Timing:
    """Extract one unambiguous event, retaining an explicit veto for other chunks."""
    if timing_blocked(hit):
        return Timing(TimingKind.CONDITIONAL)
    found: list[Timing] = []
    for sentence in re.split(r"[。；;！？\n]", hit.content):
        parts = _local_clauses(re.sub(r"\s+", "", sentence), hit.title)
        if _restricted(parts):
            return Timing(TimingKind.CONDITIONAL)
        for part in parts:
            if timing := _provision(part, hit):
                found.append(timing)
    if not found:
        return _UNKNOWN
    if len({t.values for t in found}) != 1:
        return Timing(TimingKind.CONDITIONAL)
    return found[0]


def _changes_event(part: str, timing: Timing) -> bool:
    if _INCIDENTAL.search(outside_instruments(part)) and not re.search(r"施行|生效", part):
        return False
    if _CESSATION.search(part):
        return True
    if not _EVENT.search(part):
        return False
    if _STOP.search(part) or _CONDITION.search(part) or _CHANGE.search(part):
        return True
    days = [parse_calendar_date(m[0]) for m in _CALENDAR.finditer(part)]
    return any(d and d.isoformat() not in timing.values for d in days)


def _compatible_target(notice: RetrievalHit, target: RetrievalHit) -> bool:
    """Only target-specific metadata can disambiguate a notice from another version."""
    number = document_number_key(target.metadata.get("document_number"))
    referenced = document_number_key(notice.metadata.get("target_document_number"))
    if number and referenced and number != referenced:
        return False
    for key in ("jurisdiction", "document_version"):
        target_value = target.metadata.get(key)
        notice_value = notice.metadata.get("target_" + key)
        if target_value and notice_value and str(target_value) != str(notice_value):
            return False
    return True


_ITEM = re.compile(
    r"^(?:第?[一二三四五六七八九十\d]+[、.项条]|[（(][一二三四五六七八九十\d]+[）)])"
)
# A temporal subordinate clause can end without punctuation. Its subject
# cannot claim the predicate that follows, even if the latter has no name.
_TEMPORAL_END = re.compile(
    r"((?:施行|实施|生效|执行|实行|废止|失效)(?:之日|之|以)?[前后])(?=[^，,])"
)
_BACKGROUND = re.compile(r"请|对照|不同|区别|参阅|参见|详见|配合|衔接|复印件|附件|供参考")
_OTHER_DATE = re.compile(r"申请|报名|报送|提交|材料|发布|印发|公布|到期|届满|有效期|审核|办理")


def _date_gloss(part: str) -> bool:
    """An appositive calendar date has no independent subject or deadline."""
    day = _CALENDAR.search(part)
    if not day or _INCIDENTAL.search(part) or _OTHER_DATE.search(part):
        return False
    if _EVENT.search(part) or list(mentions(part)):
        return False
    return part[day.end() :] in {"", "起", "起算", "开始"}


def _event_clauses(sentence: str) -> Iterator[str]:
    """Keep a trailing date with its predicate, before any owner is resolved."""
    sentence = _TEMPORAL_END.sub(r"\1，", sentence)
    pending = ""
    for part in re.split(r"[，,]|[：:](?![0-9〇○零一二三四五六七八九]{4})", sentence):
        if not part:
            continue
        if _EVENT.search(pending) and _date_gloss(part):
            pending += "，" + part
            continue
        if pending:
            yield pending
        pending = part
    if pending:
        yield pending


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


def _parts(content: str) -> Iterator[str]:
    for raw in re.split(r"[。；;！？\n]", re.sub(r"[ \t\r]+", "", content)):
        if raw:
            yield _ITEM.sub("", raw)


class EventOwner(StrEnum):
    """One-way veto only. This type never supplies a fact, date or citation."""

    TARGET = "target"
    OTHER = "other"
    UNCERTAIN = "uncertain"

    @property
    def blocks_old_date(self) -> bool:
        return self is not EventOwner.OTHER


def _anchor_only(part: str, refs: list[Mention]) -> bool:
    return bool(
        refs
        and all(r.role is Role.BASIS for r in refs)
        and not _EVENT_FIELD.search(part)
        and len(_EVENT.findall(part)) <= 1
    )


@dataclass(frozen=True)
class _NoticeScope:
    target: RetrievalHit
    names: NoticeNames
    revision_titles: set[str] = field(default_factory=set)

    def clauses(self, sentence: str) -> Iterator[tuple[str, EventOwner | None, bool]]:
        """None carries no new claim (e.g. ellipsis), distinct from a plausible link."""
        for part in _event_clauses(sentence):
            refs = list(mentions(part, self.names.titles))
            if _anchor_only(part, refs):
                continue
            headings = [r for r in refs if r.role in {Role.HEADING, Role.REVISION_TARGET}]
            subjects = headings or [r for r in refs if r.role is Role.SUBJECT]
            owner = self._clause_owner(part, refs, subjects)
            self.revision_titles.update(
                r.name
                for r in headings
                if r.role is Role.REVISION_TARGET and f"《{r.name}》" in part
            )
            # A weak link can carry a veto across a colon or a chunk break,
            # never evidence for switching to an unrelated section.
            opens = owner is not None and (
                bool(headings) or (owner.blocks_old_date and not _BACKGROUND.search(part))
            )
            yield part, owner, opens

    def _clause_owner(
        self, part: str, refs: list[Mention], subjects: list[Mention]
    ) -> EventOwner | None:
        if numbered := self._by_number(part):
            return numbered
        owner = self._by_title(part, subjects, any(r.role is Role.BASIS for r in refs))
        if owner is EventOwner.TARGET:
            return owner
        if not _BACKGROUND.search(part) and any(self._refers_to_target(r) for r in refs):
            return EventOwner.UNCERTAIN
        return owner

    def _refers_to_target(self, ref: Mention) -> bool:
        return ref.role is not Role.BASIS and (
            matches(ref.name, self.target.title) or self._possible_target(ref.name)
        )

    def title_owner(self, title: str) -> EventOwner | None:
        refs = list(mentions(title, self.names.titles))
        names = [r for r in refs if r.role is not Role.BASIS]
        return self._by_number(title) or self._by_title(title, names, len(names) != len(refs))

    def _by_number(self, part: str) -> EventOwner | None:
        number = document_number_key(self.target.metadata.get("document_number"))
        keys = {m.key for m in document_number_mentions(part) if m.key}
        if number and keys:
            return EventOwner.TARGET if number in keys else EventOwner.OTHER
        return None

    def _possible_target(self, name: str) -> bool:
        if any(matches(s, self.target.title) for s in self.names.uncertain.get(name, ())):
            return True
        if name in self.names.titles or name in self.names.independent:
            return False
        # Plain names may be glued to the preceding predicate. Recover only
        # evidence-anchored suffixes, without widening generated-answer aliases.
        title = self.target.title
        # A bare qualified suffix (补贴办法) can denote this policy even
        # without a local definition. Veto the old date only. Never import
        # a definition from another document, version or attachment.
        if len(name) >= 4 and title.endswith(name):
            return True
        start = name.rfind(title[:2])
        if start < 0:
            return False
        suffix = name[start:]
        return matches(suffix, title) or possible_alias(suffix, title)

    def _by_title(self, part: str, subjects: Sequence[Mention], basis: bool) -> EventOwner | None:
        title = self.target.title
        if any(r.name == title for r in subjects):
            return EventOwner.TARGET
        if any(self._refers_to_target(r) for r in subjects):
            return EventOwner.UNCERTAIN
        if not basis and title in _NAMED.sub("", part) and not subjects:
            return EventOwner.UNCERTAIN
        if subjects and self._other_subjects(part, subjects):
            return EventOwner.OTHER
        return None

    def _other_subjects(self, part: str, subjects: Sequence[Mention]) -> bool:
        # A provision immediately following a resolved instrument belongs to
        # it. Neither its generic noun nor a predicate inside that noun can
        # introduce an independent event. Target links were checked first.
        owners = [r for r in subjects if self._exclusive(r, part)]
        for ref in subjects:
            if ref in owners:
                continue
            if not any(f"《{head.name}》{ref.name}" in part for head in owners):
                return False
            # Only collapse an entire nominal provision. A verb followed
            # by an anaphor may start a second assertion without punctuation.
            if _EVENT.fullmatch(ref.name.removesuffix("规定")) and ref.name.endswith("规定"):
                part = part.replace("》" + ref.name, "》")
        # A predicate inside a verified name counts equally with or without
        # quotes. Only a second assertion outside it can change the owner.
        predicates = _NAMED.sub("", part)
        for head in owners:
            predicates = predicates.replace(head.name, "", 1)
        return len(_EVENT.findall(predicates)) <= 1 or any(
            r.role is Role.REVISION_TARGET for r in owners
        )

    def _exclusive(self, ref: Mention, part: str) -> bool:
        name = ref.name
        parallel = (
            ref.role is Role.REVISION_TARGET
            and self.target.title in self.revision_titles
            and f"《{name}》" in part
        )
        return (
            name in self.names.titles
            or name in self.names.independent
            or competing_designation(name, self.target.title, parallel_revision=parallel)
            or independent_topic(name, self.target.title)
        )


def _last_intro(content: str, scope: _NoticeScope) -> EventOwner | None:
    last = None
    for sentence in _parts(content):
        for _, owner, opens_section in scope.clauses(sentence):
            if opens_section:
                last = owner
    return last


def _prior_chunks(
    notice: RetrievalHit, scope: _NoticeScope, context: Sequence[RetrievalHit]
) -> Iterator[tuple[int, RetrievalHit]]:
    """Read the most recent introduction in source order, independent of retrieval rank.

    Legacy snapshots may lack offsets. A possible association can only veto
    a date. No inferred link can establish a replacement date.
    """
    index = _position(notice)
    for other in context:
        if other.chunk_id == notice.chunk_id or _notice_group(other) != _notice_group(notice):
            continue
        pos = _position(other)
        if index is not None and pos is not None and pos >= index:
            continue
        if not _compatible_target(other, scope.target):
            continue
        yield pos if pos is not None else -1, other


def _notice_context(
    notice: RetrievalHit, scope: _NoticeScope, context: Sequence[RetrievalHit]
) -> tuple[EventOwner | None, str]:
    """Carry definitions only across strictly ordered chunks of the same source."""
    index = _position(notice)
    topics: list[tuple[int, EventOwner]] = []
    if notice.metadata.get("attachment_id") is None:
        scope.names.expand(notice.title)
    prior = sorted(_prior_chunks(notice, scope, context), key=lambda item: item[0])
    for pos, group in groupby(prior, key=lambda item: item[0]):
        chunks = list(group)
        ordered = index is not None and pos >= 0 and len(chunks) == 1
        for _, hit in chunks:
            local = (
                scope if ordered else _NoticeScope(scope.target, NoticeNames(scope.names.titles))
            )
            content = local.names.expand(hit.content, pos if ordered else None)
            if (owner := _last_intro(content, local)) is not None:
                topics.append((pos, owner))
    return _latest_topic(topics, index), scope.names.expand(notice.content, index)


def _latest_topic(topics: list[tuple[int, EventOwner]], index: int | None) -> EventOwner | None:
    if not topics:
        return None
    if index is not None and all(pos >= 0 for pos, _ in topics):
        latest = max(pos for pos, _ in topics)
        topics = [(pos, owner) for pos, owner in topics if pos == latest]
    owners = {owner for _, owner in topics}
    return owners.pop() if len(owners) == 1 else EventOwner.UNCERTAIN


def _notice_parts(
    content: str, scope: _NoticeScope, named: EventOwner | None, topic: EventOwner | None
) -> Iterator[str]:
    """Resolve ellipsis from the local topic before applying the three-way veto."""
    for sentence in _parts(content):
        bound = named
        for part, owner, opens_section in scope.clauses(sentence):
            if opens_section:
                topic = owner
                named = None
            if owner is not None:
                bound = owner
            elif _SELF.match(part) and not part.startswith("本办法"):
                bound = None
            elif _EVENT.search(part) or (_CESSATION.search(part) and any(mentions(part))):
                bound = topic
            if _INCIDENTAL.search(part) and not _EVENT.search(part):
                bound = None
            if bound is not None and bound.blocks_old_date:
                yield part


def _notice_conflicts(
    notice: RetrievalHit, target: RetrievalHit, timing: Timing, context: Sequence[RetrievalHit]
) -> bool:
    """Related evidence may veto an answer but cannot supply a replacement date."""
    if not _compatible_target(notice, target):
        return False
    title = notice.title
    scope = _NoticeScope(target, NoticeNames(frozenset(h.title for h in context)))
    named = scope.title_owner(title) if _RELATED_TITLE.search(title) else None
    if (
        named is not None
        and named.blocks_old_date
        and _changes_event(title.replace(target.title, ""), timing)
    ):
        return True
    prior, content = _notice_context(notice, scope, context)
    topic = named if prior is None else prior
    return any(
        _changes_event(part.replace(target.title, ""), timing)
        for part in _notice_parts(content, scope, named if prior is None else None, topic)
    )


def timing_conflict(pool: Sequence[RetrievalHit], context: Sequence[RetrievalHit]) -> bool:
    """Check the complete retrieved context before restricting support to direct facts."""
    facts = [(h, policy_timing(h)) for h in pool]
    if any(t.kind == TimingKind.CONDITIONAL for _, t in facts):
        return True
    direct = [(h, t) for h, t in facts if t.supported]
    if len({t.values for _, t in direct}) > 1:
        return True
    return any(
        _notice_conflicts(other, h, t, context)
        for h, t in direct
        for other in context
        if other.document_id != h.document_id
    )


def _provision(sentence: str, hit: RetrievalHit) -> Timing | None:
    if not _EVENT.search(sentence):
        return None
    clause = _subject_clause(sentence, hit.title)
    if not clause:
        return None
    # Relative and labelled forms are accepted only for the policy itself
    # or an otherwise unqualified commencement provision.
    bare = _SELF.sub("", clause, count=1).lstrip("#：:")
    if field := _FIELD.fullmatch(bare):
        if day := parse_calendar_date(field["day"]):
            return Timing(TimingKind.ABSOLUTE, field[0], (day.isoformat(),))
        return None
    if interval := _RANGE.fullmatch(bare):
        start, end = (parse_calendar_date(interval[key]) for key in ("start", "end"))
        if start and end and start <= end:
            return Timing(TimingKind.INTERVAL, interval[0], (start.isoformat(), end.isoformat()))
        return None
    if relative := _RELATIVE.fullmatch(bare):
        return Timing(TimingKind.RELATIVE, relative[0], (relative[0],))
    # Same-width synonym keeps source offsets aligned. Reuse the policy
    # extractor for Chinese numerals, date validity, modality and subject.
    record = PolicyFactExtractor().extract(
        hit.document_id, clause.replace("实行", "施行"), title=hit.title
    )
    fact = record.get("effective_on")
    if fact is not None and len(fact.evidence) == 1:
        span = fact.evidence[0]
        return Timing(TimingKind.ABSOLUTE, clause[span.start : span.end], (fact.value.isoformat(),))
    elif record.get("conditional_effective_on"):
        return Timing(TimingKind.CONDITIONAL)
    return None


def timing_in_answer(answer: str, timing: Timing) -> bool:
    compact = re.sub(r"\s+", "", answer)
    if _STOP.search(compact) or _CONDITION.search(compact) or _OTHER.search(compact):
        return False
    if not _EVENT.search(compact) and re.search(r"截止|签署|印发|发布|公布", compact):
        return False
    dates = tuple(
        d.isoformat()
        for match in _CALENDAR.finditer(compact)
        if (d := parse_calendar_date(match[0]))
    )
    if timing.kind == TimingKind.RELATIVE:
        return timing.quote in compact and not re.search(r"年|月|\d{4}[-/]|暂缓|并非|延期", compact)
    return timing.supported and dates == timing.values
