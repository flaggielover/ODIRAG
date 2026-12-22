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
from app.policy_intelligence.identity import NumberMention, document_number_mentions
from app.rag.policy_names import (
    Identity,
    Mention,
    NoticeNames,
    Role,
    distinct_titled_document,
    is_generic_kind,
    is_provision,
    matches,
    mentions,
    outside_instruments,
    possible_alias,
    pronoun_object,
    subject_position,
)
from app.rag.policy_terms import (
    CONTACT_FIELDS,
    MONEY_EVIDENCE,
    MONEY_FIELDS,
    PERCENT_EVIDENCE,
    PERCENT_FIELDS,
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


def _changes_event(part: str, timing: Timing, *, inherited_field: bool = False) -> bool:
    if _INCIDENTAL.search(outside_instruments(part)) and not re.search(r"施行|生效", part):
        return False
    if _CESSATION.search(part):
        return True
    if not inherited_field and not _EVENT.search(part):
        return False
    if _STOP.search(part) or _CONDITION.search(part) or _CHANGE.search(part):
        return True
    days = [parse_calendar_date(m[0]) for m in _CALENDAR.finditer(part)]
    return any(d and d.isoformat() not in timing.values for d in days)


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
    if (
        _EVENT.search(part)
        or _CESSATION.search(part)
        or _CHANGE.search(part)
        or list(mentions(part))
    ):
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
class Exclusion:
    """Event text (or linked chunk) and every identity with its evidence source."""

    event: str
    identities: tuple[tuple[str, str], ...]


def _number(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    number = document_number_mentions(value.strip())
    if len(number) == 1 and number[0].raw == value.strip():
        return number[0].key
    return None


def _version(value: object) -> str | None:
    if type(value) in (int, str) and str(value).isascii() and str(value).isdecimal():
        return str(value).lstrip("0") or None
    return None


@dataclass
class _NoticeScope:
    target: RetrievalHit
    names: NoticeNames
    exclusions: list[Exclusion] = field(default_factory=list)
    weak_link: bool = False

    def clauses(self, sentence: str) -> Iterator[tuple[str, EventOwner | None, bool]]:
        """None carries no new claim (e.g. ellipsis), distinct from a plausible link."""
        for part in _event_clauses(sentence):
            refs = _event_mentions(part, self.names.titles)
            if _anchor_only(part, refs) and not _notice_dependency(part):
                yield part, None, False
                continue
            owner = self._owner(part, refs)
            if owner is None and (
                _unparsed_change(part, refs) or _row_subject(sentence, part, refs)
            ):
                owner = EventOwner.UNCERTAIN
            # A weak link can carry a veto across a colon or a chunk break,
            # never evidence for switching to an unrelated section.
            opens = owner is not None and _introduces(sentence, part, refs, owner)
            if owner is not None and owner.blocks_old_date:
                self.weak_link = True
            yield part, owner, opens

    def local_target(self, part: str, owner: EventOwner | None) -> bool:
        """Distinguish a local subject from a basis or an introductory comparison."""
        if owner is None or not owner.blocks_old_date:
            return False
        for ref in mentions(part, self.names.titles):
            if not self._refers_to_target(ref):
                continue
            before = part.partition(ref.name)[0]
            if not _BACKGROUND.search(_NAMED.sub("", before)):
                return True
        return False

    def antecedent(self, previous: str, part: str) -> EventOwner:
        """Resolve a local reference only when a single title governs both clauses."""
        if self.weak_link or not _subjectless_date(part):
            return EventOwner.UNCERTAIN
        named = _NAMED.search(previous)
        if not named or not subject_position(previous[: named.start()]):
            return EventOwner.UNCERTAIN
        if _BACKGROUND.search(previous) or _EVENT.search(_NAMED.sub("", previous)):
            return EventOwner.UNCERTAIN
        refs = list(mentions(previous, self.names.titles))
        if _NAMED.search(previous, named.end()) or not _unique_mention(refs, named[1]):
            return EventOwner.UNCERTAIN
        # Use the same proof boundary and retain the actual predicate in the audit.
        return (
            self._owner(previous + "，" + part, _dependent_subjects(previous, refs))
            or EventOwner.UNCERTAIN
        )

    def title_owner(self, title: str) -> EventOwner | None:
        refs = list(mentions(title, self.names.titles))
        # A notice's own title is not a policy subject in its body.
        return self._owner(
            _NAMED.sub(r"“\1”", title),
            [r for r in refs if r.name != title and not is_generic_kind(_CHANGE.sub("", r.name))],
        )

    def compatible(self, hit: RetrievalHit) -> bool:
        """Apply the same proof requirement to a whole-chunk target link."""
        return self._owner(hit.chunk_id, [], hit) is not EventOwner.OTHER

    def _owner(
        self, part: str, refs: list[Mention], hit: RetrievalHit | None = None
    ) -> EventOwner | None:
        """Sole exclusion boundary for text, headings and target metadata.
        No lexical decision can yield OTHER. Record the verified identities
        and claim together before permitting the caller to ignore an event.
        """
        result = self._metadata_proof(hit) if hit is not None else self._claim(part, refs)
        if not isinstance(result, Exclusion):
            return result
        if not result.identities or not result.event:
            return EventOwner.UNCERTAIN
        self.exclusions.append(result)
        return EventOwner.OTHER

    def _claim(self, part: str, refs: list[Mention]) -> EventOwner | Exclusion | None:
        subjects = [r for r in refs if r.role not in (Role.BASIS, Role.MENTION)]
        numbers = document_number_mentions(part)
        key = _number(self.target.metadata.get("document_number"))
        if key and any(n.key == key for n in numbers):
            return EventOwner.TARGET
        proof = self._number_proof(part, refs, numbers, key)
        if proof:
            return proof
        if linked := self._target_link(part, refs, subjects):
            return linked
        if not subjects:
            return EventOwner.UNCERTAIN if numbers and _EVENT.search(part) else None
        return self._resolve_subjects(part, refs, subjects)

    def _resolve_subjects(
        self, part: str, refs: list[Mention], subjects: list[Mention]
    ) -> EventOwner | Exclusion | None:
        if proof := self._title_proof(part, subjects):
            if any(r.role is Role.MENTION and f"《{r.name}》" in part for r in refs):
                return EventOwner.UNCERTAIN
            return proof
        # Only an anaphor can inherit the topic. A new, unverified
        # subject vetoes even the first event in a notice.
        if any(_unresolved_subject(r, part) for r in subjects):
            return EventOwner.UNCERTAIN
        return None

    def _target_link(
        self, part: str, refs: list[Mention], subjects: list[Mention]
    ) -> EventOwner | None:
        if any(r.name == self.target.title for r in subjects):
            return EventOwner.TARGET
        if any(self._refers_to_target(r) for r in subjects):
            return EventOwner.UNCERTAIN
        if not _BACKGROUND.search(part) and any(self._refers_to_target(r) for r in refs):
            return EventOwner.UNCERTAIN
        if self.target.title in _NAMED.sub("", part) and not subjects:
            return EventOwner.UNCERTAIN
        return None

    def _refers_to_target(self, ref: Mention) -> bool:
        return ref.role is not Role.BASIS and (
            matches(ref.name, self.target.title) or self._possible_target(ref.name)
        )

    def _possible_target(self, name: str) -> bool:
        if any(matches(s, self.target.title) for s in self.names.uncertain.get(name, ())):
            return True
        if name in self.names.titles or name in self.names.declarations:
            return False
        if any(
            alias in name and source == self.target.title and not is_generic_kind(alias)
            for alias, source in self.names.aliases.items()
        ):
            return True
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

    def _title_proof(self, part: str, subjects: Sequence[Mention]) -> Exclusion | None:
        owners: dict[str, str] = {}
        for ref in subjects:
            name = ref.name
            if ref.role in {Role.MENTION, Role.BASIS} or name in self.names.uncertain:
                return None
            if name in self.names.titles:
                if not _complete_subject(name, part):
                    return None
                owners[name] = "retrieved_title"
            elif name in self.names.declarations:
                owners[name] = "declaration"
            elif (
                len(subjects) == 1
                and f"《{name}》" in part
                and distinct_titled_document(name, self.target.title)
            ):
                owners[name] = "notice_title"
        if not owners or not _single_event(part, subjects, owners):
            return None
        return Exclusion(part, tuple(owners.items()))

    def _number_proof(
        self, part: str, refs: list[Mention], numbers: list[NumberMention], key: str | None
    ) -> Exclusion | None:
        # A number in a basis, a list, or another assertion cannot take
        # precedence over the actual event subject.
        if not key or len(numbers) != 1 or len(refs) != 1:
            return None
        number = numbers[0]
        ref = refs[0]
        if not number.key or number.key == key or ref.name in self.names.uncertain:
            return None
        if ref.role not in {Role.SUBJECT, Role.REVISION_TARGET}:
            return None
        before = part[: number.start]
        if before.endswith((f"《{ref.name}》（", f"《{ref.name}》(")) and part[
            number.end :
        ].startswith(("）", ")")):
            return Exclusion(part, ((number.key, "subject_number"),))
        return None

    def _single_target(self, hit: RetrievalHit, number: str | None) -> bool:
        # A link on the whole notice must not hide a second policy's event.
        if number and any(m.key == number for m in document_number_mentions(hit.content)):
            return False
        names = {r.name for r in mentions(hit.content) if r.identity is Identity.ENTITY}
        return names == {self.target.title}

    def _metadata_proof(self, hit: RetrievalHit) -> Exclusion | None:
        target = self.target.metadata
        notice = hit.metadata
        number = _number(target.get("document_number"))
        linked = _number(notice.get("target_document_number"))
        version = _version(target.get("document_version"))
        other = _version(notice.get("target_document_version"))
        # Only explicit target links are relevant. A notice's own version,
        # number or jurisdiction says nothing about its subject.
        if "target_document_number" not in notice and "target_document_version" not in notice:
            return None
        if not self._single_target(hit, number):
            return None
        if number and linked:
            if linked == number or (version and version == other):
                return None
            return Exclusion(hit.chunk_id, ((linked, "target_document_number"),))
        elif version and other and version != other:
            return Exclusion(hit.chunk_id, ((other, "target_document_version"),))
        return None


def _complete_subject(name: str, part: str) -> bool:
    if f"《{name}》" in part:
        return True
    # The candidate matcher can stop inside a longer unquoted object.
    # A partial match is not an exact retrieved title.
    tail = part.partition(name)[2]
    field = _EVENT_FIELD.search(tail)
    return field is None or tail[: field.start()] in ("", "的")


def _subjectless_date(part: str) -> bool:
    field = _EVENT_FIELD.search(part)
    if field and pronoun_object(part[: field.start()]):
        return not list(mentions(part[field.start() :]))
    day = _CALENDAR.match(part.removeprefix("自"))
    return bool(day and _EVENT.search(part) and not list(mentions(part)))


def _unique_mention(refs: list[Mention], title: str) -> bool:
    candidates = [
        r for r in refs if r.identity is not Identity.GENERIC or not r.name.endswith("本通知")
    ]
    return (
        len(candidates) == 1 and candidates[0].role is Role.MENTION and candidates[0].name == title
    )


def _dependent_subjects(part: str, refs: list[Mention]) -> list[Mention]:
    # The notice can set the date for a named policy in either order.
    # A policy providing a time anchor for the notice is not amended.
    return [
        (
            Mention(r.name, r.identity, Role.SUBJECT)
            if r.role is not Role.BASIS or f"与《{r.name}》" in part
            else r
        )
        for r in refs
        if not r.name.endswith("本通知") or f"《{r.name}》" in part
    ]


def _event_mentions(part: str, titles: frozenset[str]) -> list[Mention]:
    refs = list(mentions(part, titles))
    if _subjectless_date(part):
        # A disposition frame may itself end in a document kind (决定).
        return []
    # A date field followed by a postponement has the same subject as
    # a revision, even with a scope or article between subject and field.
    if _notice_dependency(part):
        return _dependent_subjects(part, refs)
    if not _CESSATION.search(part) or not (field := _EVENT_FIELD.search(part)):
        return refs
    if _BACKGROUND.search(part):
        return refs
    return [
        (
            Mention(r.name, r.identity, Role.SUBJECT)
            if r.role is Role.MENTION and f"《{r.name}》" in part[: field.start()]
            else r
        )
        for r in refs
    ]


def _unresolved_subject(ref: Mention, part: str) -> bool:
    if ref.identity is Identity.GENERIC:
        return False
    # A demonstrative with a classifier and a class noun is anaphoric.
    # It supplies no identity and cannot override a title or declaration.
    classifier = re.match(r"^[这那]一?项", ref.name)
    if (
        classifier
        and ref.identity is Identity.UNCERTAIN
        and is_generic_kind(ref.name[classifier.end() :])
    ):
        return False
    if ref.identity is not Identity.UNCERTAIN:
        return True
    # A plain noun in incidental prose does not establish a heading.
    return ref.role is not Role.HEADING or part != ref.name


def _row_subject(sentence: str, part: str, refs: Sequence[Mention]) -> bool:
    return any(r.role is Role.HEADING for r in refs) and sentence.endswith(
        ("：" + part, ":" + part)
    )


def _unparsed_change(part: str, refs: Sequence[Mention]) -> bool:
    # No recognised title is needed to discover an event object. A
    # fragment beginning with the date field itself has no new subject.
    part = _ITEM.sub("", _NAMED.sub("", part))
    field = _EVENT_FIELD.search(part)
    if not field or not field.start() or not (_CHANGE.search(part) or _CESSATION.search(part)):
        return False
    # In a date-valued table cell the change predicate can qualify
    # the field itself. Only a complete field with no object inherits
    # the row subject. An extra name before the field still vetoes.
    if _FIELD.fullmatch(part, field.start()) and _CHANGE.fullmatch(
        part[: field.start()].removesuffix("后")
    ):
        return False
    if pronoun_object(part[: field.start()]):
        return False
    if all(r.role is Role.MENTION for r in refs):
        return True
    return any(r.identity is Identity.GENERIC and is_generic_kind(r.name) for r in refs)


def _introduces(sentence: str, part: str, refs: Sequence[Mention], owner: EventOwner) -> bool:
    if any(r.role in {Role.HEADING, Role.REVISION_TARGET} for r in refs):
        return True
    # A revision can name its object before a comma and the verb after it.
    field = _EVENT_FIELD.search(part)
    if field and not _BACKGROUND.search(part):
        tail = sentence.partition(part)[2]
        if field.end() == len(part) and _CHANGE.search(tail):
            return True
        if tail.startswith(("：", ":")) and _CHANGE.search(part, field.end()):
            return True
    return owner.blocks_old_date and _opens_topic(sentence, part, refs)


def _opens_topic(sentence: str, part: str, refs: Sequence[Mention]) -> bool:
    # A restatement of the original date or a background mention is not
    # a revision heading for an unrelated sentence that follows.
    if _BACKGROUND.search(part):
        return False
    if _EVENT_FIELD.search(part) or _CHANGE.search(part) or _CESSATION.search(part):
        return True
    # A commencement subject introducing the next item need not contain
    # a revision verb. Keep its scope across colons, paragraphs and cuts.
    if _CALENDAR.search(part):
        return False
    return any(r.role is Role.SUBJECT for r in refs) and not _background_clause(sentence, part)


def _background_clause(sentence: str, part: str) -> bool:
    """A leading time reference introducing prose, not another event."""
    _, _, rest = sentence.partition(part)
    if len(rest) < 2 or rest[0] not in "，,":
        return False
    return bool(_EVENT.search(part) and not (_EVENT.search(rest) or _CESSATION.search(rest)))


def _provision_of(ref: Mention, part: str, owners: dict[str, str]) -> bool:
    # Never absorb an arbitrary second title into a verified first title.
    if not any(f"《{name}》{ref.name}" in part for name in owners):
        return False
    return bool(
        _ARTICLE.match(ref.name)
        or is_provision(ref.name)
        or ref.identity is Identity.GENERIC
        or (ref.name.endswith("规定") and _EVENT.fullmatch(ref.name.removesuffix("规定")))
    )


def _leads_disposition(ref: Mention, part: str, owners: dict[str, str]) -> bool:
    # The predicate introducing a verified object is not a second title.
    if ref.identity is not Identity.UNCERTAIN or not part.startswith(ref.name):
        return False
    rest = part[len(ref.name) :]
    verb = _CESSATION.match(rest)
    return bool(verb and any(rest[verb.end() :].startswith(f"《{n}》") for n in owners))


def _single_event(part: str, subjects: Sequence[Mention], owners: dict[str, str]) -> bool:
    """All claim subjects must be proved. A provision of a resolved
    document cannot introduce a second assertion."""
    for ref in subjects:
        if ref.name in owners:
            continue
        if _leads_disposition(ref, part, owners):
            continue
        if f"《{ref.name}》" in part or not _provision_of(ref, part, owners):
            return False
        if _EVENT.fullmatch(ref.name.removesuffix("规定")) and ref.name.endswith("规定"):
            part = part.replace("》" + ref.name, "》")
    predicates = _NAMED.sub("", part)
    for name in owners:
        predicates = predicates.replace(name, "", 1)
    if _notice_dependency(part):
        # The field and its referenced anchor describe one commencement.
        predicates = re.sub(rf"本通知(?:{_EVENT.pattern})之日", "", predicates)
        predicates = _EVENT_FIELD.sub("", predicates)
    return len(_EVENT.findall(predicates)) <= 1 or all(
        r.role is Role.REVISION_TARGET for r in subjects
    )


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
        if not scope.compatible(other):
            continue
        yield pos if pos is not None else -1, other


def _notice_context(
    notice: RetrievalHit, scope: _NoticeScope, context: Sequence[RetrievalHit], timing: Timing
) -> _NoticeEvents:
    """Carry definitions only across strictly ordered chunks of the same source."""
    index = _position(notice)
    events = _NoticeEvents()
    topics: list[tuple[int, EventOwner]] = []
    if notice.metadata.get("attachment_id") is None:
        scope.names.expand(notice.title)
    last_pos = None
    prior = sorted(_prior_chunks(notice, scope, context), key=lambda item: item[0])
    for pos, group in groupby(prior, key=lambda item: item[0]):
        chunks = list(group)
        ordered = index is not None and pos >= 0 and len(chunks) == 1
        for _, hit in chunks:
            local = (
                scope if ordered else _NoticeScope(scope.target, NoticeNames(scope.names.titles))
            )
            prefix = events if ordered else _NoticeEvents()
            prefix.resume(last_pos, pos)
            for content in local.names.segments(hit.content, pos if ordered else None):
                prefix.read(content, local, timing)
            if prefix.topic is not None:
                topics.append((pos, prefix.topic))
            # A recalled change can only veto a later date. Positive
            # antecedent evidence requires unambiguous, adjacent chunks.
            events.changed |= prefix.changed
        last_pos = pos if ordered else None
    events.resume(last_pos, index)
    events.topic = _latest_topic(topics, index)
    return events


def _latest_topic(topics: list[tuple[int, EventOwner]], index: int | None) -> EventOwner | None:
    if not topics:
        return None
    if index is not None and all(pos >= 0 for pos, _ in topics):
        latest = max(pos for pos, _ in topics)
        topics = [(pos, owner) for pos, owner in topics if pos == latest]
    owners = {owner for _, owner in topics}
    return owners.pop() if len(owners) == 1 else EventOwner.UNCERTAIN


@dataclass(frozen=True)
class _Clause:
    text: str = ""
    owner: EventOwner | None = None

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


def _separate_disposition(body: str, timing: Timing) -> bool:
    """A distinct field or affirmative preservation ends implicit date sharing."""
    if _UNCHANGED.search(body) or _NEGATED_CHANGE.search(body):
        return True
    if _EVENT_FIELD.search(body):
        return bool(_CALENDAR.search(body)) and not _changes_event(body, timing)
    return bool(
        _INCIDENTAL.search(body)
        or _OTHER_DATE.fullmatch(body.removeprefix("已"))
        or (_OTHER_DATE.search(body) and (_WHEN.search(body) or _CALENDAR.search(body)))
        or MONEY_EVIDENCE.search(body)
        or PERCENT_EVIDENCE.search(body)
        or any(term in body for term in _OTHER_FIELDS)
    )


@dataclass
class _NoticeEvents:
    """State within a notice, version and attachment, in source order.

    A sentence boundary ends local ellipsis, not the possibility that a
    later policy shares the change. No new date or evidence is inherited.
    """

    topic: EventOwner | None = None
    previous: _Clause = _Clause()
    changed: bool = False

    def resume(self, last: int | None, index: int | None) -> None:
        if last is None or index != last + 1:
            self.previous = _Clause()

    def read(self, content: str, scope: _NoticeScope, timing: Timing) -> bool:
        conflict = False
        for i, sentence in enumerate(_parts(content)):
            if i:
                self.previous = _Clause()
            for part, owner, opens in scope.clauses(sentence):
                conflict |= self._observe(part, owner, opens, scope, timing)
        if not content.endswith(("，", ",")):
            self.previous = _Clause()
        return conflict

    def _observe(
        self, part: str, owner: EventOwner | None, opens: bool, scope: _NoticeScope, timing: Timing
    ) -> bool:
        body = _NAMED.sub("", part).replace(scope.target.title, "")
        local = scope.local_target(part, owner)
        separate = _separate_disposition(body, timing)
        if opens or (local and not separate):
            self.topic = owner
        inherited = self.previous.supplies_field(part) and not separate
        bound = owner or self.previous.implicit_owner(part, scope, self.topic, inherited)
        self.previous = _Clause(part, bound)
        # A later subject need not repeat either the field or the verb.
        # Treat a plausible link as a veto, never as a positive assignment.
        linked = self.changed and local and not separate
        # Remove only a terminal preservation predicate. Earlier changes
        # and conflicting explicit dates in the same clause still count.
        changed = _changes_event(
            _NEGATED_CHANGE.sub("", body), timing, inherited_field=inherited
        ) or _notice_dependency(part)
        if changed and bound is not None and (inherited or _EVENT.search(body)):
            self.changed = True
        return linked or (changed and _bound_change(bound, part))


def _ellipsis(part: str, previous: str) -> bool:
    if _EVENT.search(part):
        return True
    if not _CESSATION.search(part):
        return False
    return any(mentions(part)) or not _INCIDENTAL.search(previous)


def _bound_change(bound: EventOwner | None, part: str) -> bool:
    if _INCIDENTAL.search(part) and not _EVENT.search(part):
        return False
    return bound is not None and bound.blocks_old_date


def _notice_dependency(part: str) -> bool:
    """The bound policy's commencement depends on the notice itself."""
    text = _NAMED.sub("", part)
    return "本通知" in text and bool(_EVENT.search(text)) and not _CALENDAR.search(text)


def _notice_conflicts(
    notice: RetrievalHit, target: RetrievalHit, timing: Timing, context: Sequence[RetrievalHit]
) -> bool:
    """Related evidence may veto an answer but cannot supply a replacement date."""
    title = notice.title
    titles = frozenset(
        h.title for h in context if h.document_id != notice.document_id and h.title != notice.title
    )
    scope = _NoticeScope(target, NoticeNames(titles))
    if not scope.compatible(notice):
        return False
    named = scope.title_owner(title) if _RELATED_TITLE.search(title) else None
    if (
        named is not None
        and named.blocks_old_date
        and _changes_event(title.replace(target.title, ""), timing)
    ):
        return True
    events = _notice_context(notice, scope, context, timing)
    events.topic = events.topic or named
    return any(
        events.read(segment, scope, timing)
        for segment in scope.names.segments(notice.content, _position(notice))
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
