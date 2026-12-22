"""Policy identities and evidence for ownership within one notice scope."""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field

from app.policy_intelligence.identity import NumberMention, document_number_mentions
from app.rag.notice_relations import EventOwner
from app.rag.policy_names import (
    Identity,
    Mention,
    NoticeNames,
    Role,
    distinct_titled_document,
    is_anaphor,
    is_generic_kind,
    is_provision,
    matches,
    mentions,
    omitted_title,
    possible_alias,
    pronoun_object,
    subject_position,
)
from app.rag.timing_syntax import (
    _ARTICLE,
    _BACKGROUND,
    _CALENDAR,
    _CESSATION,
    _CHANGE,
    _EVENT,
    _EVENT_FIELD,
    _FIELD,
    _ITEM,
    _NAMED,
    _SELF,
    _event_clauses,
    _notice_dependency,
)
from app.retrieval import RetrievalHit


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


@dataclass(frozen=True)
class Participant:
    """Keep the surface span separate from the identity used by the graph."""

    key: str
    start: int
    end: int
    role: Role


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

    def participants(self, part: str) -> tuple[Participant, ...]:
        """A timing anchor is a graph node even when it is not the subject."""
        nodes = []
        cursor = 0
        for ref in _event_mentions(part, self.names.titles):
            start = part.find(ref.name, cursor)
            if start < 0 or ref.identity is Identity.GENERIC:
                continue
            cursor = start + len(ref.name)
            key = ref.name
            if matches(key, self.target.title) or self._possible_target(key):
                key = self.target.title
            nodes.append(Participant(key, start, cursor, ref.role))
        return tuple(nodes)

    def subject_keys(
        self, nodes: tuple[Participant, ...], owner: EventOwner | None
    ) -> tuple[str, ...]:
        """A verified document number disambiguates two editions with the same title."""
        if owner is EventOwner.OTHER:
            return tuple(key for key, _ in self.exclusions[-1].identities)
        return tuple(dict.fromkeys(n.key for n in nodes if n.role is not Role.BASIS))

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
        if omitted_title(name, self.target.title):
            return True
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
        return (
            matches(suffix, title) or possible_alias(suffix, title) or omitted_title(suffix, title)
        )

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


def _unnamed_group(part: str, refs: Sequence[Mention]) -> bool:
    return bool(
        (_CESSATION.search(part) or _CALENDAR.search(part))
        and _EVENT.search(part)
        and not _SELF.match(part)
        and any(
            r.identity is Identity.GENERIC and r.role is Role.MENTION and not is_anaphor(r.name)
            for r in refs
        )
    )


def _unparsed_change(part: str, refs: Sequence[Mention]) -> bool:
    # No recognised title is needed to discover an event object. A
    # fragment beginning with the date field itself has no new subject.
    if _unnamed_group(part, refs):
        return True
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
