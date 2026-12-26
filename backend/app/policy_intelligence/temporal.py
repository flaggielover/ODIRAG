"""Temporal status, as-of filtering and comparison over extracted policy records.

The knowledge base never claims more than the corpus states:

* a policy is ``repealed_per_statement`` only when another document is the
  repealing act (definite wording, the whole document, not a report of it),
  the target is the same policy (文号 and jurisdiction do not disagree) and the
  repeal date is known and not after the as-of date;
* a repeal that is reported (解读, "已于…废止"), conditional ("待…后") or
  undated gives ``repeal_unresolved``, never ``repealed``; a proposed one
  (草案, "拟") is only a note; a partial repeal ("第五条同时废止") never changes
  the status of the whole document; transition clauses are carried as notes;
* a newer version, a policy "based on" an older one, or a later date never
  implies repeal - they produce an uncertainty note instead;
* an end date derived from 有效期N年 is a nominal end under one counting
  convention: dates within ``VALIDITY_MARGIN_DAYS`` of it are ``unknown``;
* documents of one policy that disagree on a date or period, and a period that
  contradicts the stated expiry, are not resolved: days on which the readings
  differ are ``unknown`` (see ``merge``); the same holds for a date stated
  without an exact day ("有效期至2022年12月");
* same-titled policies of different issuers or regions are different policies
  (see ``identity``); an ambiguous title gives ``unknown`` instead of a merge;
* "in effect" is reported as ``effective_no_end_stated`` or
  ``within_stated_validity`` with the caveat that the corpus is not complete.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from enum import StrEnum
from typing import Any

from app.policy_intelligence.commencement.network import (
    FACTS as _COMMENCEMENT_FACTS,
)
from app.policy_intelligence.commencement.network import (
    INCOMPLETE as _MAY_HAVE_CHANGED,
)
from app.policy_intelligence.commencement.network import (
    Commencement,
    Library,
    Policy,
    is_notice,
    number_of,
    only_commencement,
    region_of,
    speaks_of_itself,
)
from app.policy_intelligence.commencement.tokens import title_key
from app.policy_intelligence.commencement.wording import ARTICLE
from app.policy_intelligence.extraction import DOCUMENT_NUMBER, jurisdiction, normalize_title
from app.policy_intelligence.fact_extraction.rules.validity import (
    TERM_NOT_UNDERSTOOD,
    derived_validity,
)
from app.policy_intelligence.fact_extraction.values import (
    VALIDITY_MARGIN_DAYS,
    add_period_minus_one_day,
)
from app.policy_intelligence.identity import (
    NATIONAL,
    Identity,
    cluster,
    document_number_key,
    document_number_mentions,
    same_document_number,
)
from app.policy_intelligence.merge import canonical_order, merge_records
from app.policy_intelligence.models import (
    EffectModality,
    Evidence,
    FactStatus,
    PolicyFact,
    PolicyRecord,
    PolicyRelation,
    RelationKind,
    RepealScope,
    TargetIdentity,
)

_INCOMPLETE = "语料并不完整，不能据此断定该文件现行有效"
CORPUS_CAVEAT = f"本库未见废止或修改声明；{_INCOMPLETE}"
# PI-2 (S6): the corpus does hold such statements; the notes before this one name them
UNRESOLVED_CAVEAT = f"另有未能认定的废止声明，见上；{_INCOMPLETE}"
DECLARED_CAVEAT = f"另有涉及本文件的废止或修改声明，见上；{_INCOMPLETE}"
_WHOSE_TERM_NOTE = "文中载有一项期限，但无法确定属于本文件还是其他事物，未据此判断"
_UNREAD_TERM_NOTE = "文中载有本文件的期限，但无法确认具体时长，未据此判断"
_STILL_IN_FORCE = {"within_stated_validity", "effective_no_end_stated", "unknown"}


class TemporalStatus(StrEnum):
    NOT_YET_EFFECTIVE = "not_yet_effective"
    WITHIN_STATED_VALIDITY = "within_stated_validity"
    EFFECTIVE_NO_END_STATED = "effective_no_end_stated"
    EXPIRED_PER_VALIDITY = "expired_per_validity"
    REPEALED_PER_STATEMENT = "repealed_per_statement"
    REPEAL_UNRESOLVED = "repeal_unresolved"  # reported / conditional / undated repeal
    UNKNOWN = "unknown"


def _unique(evidence: tuple[Evidence, ...]) -> tuple[Evidence, ...]:
    return tuple(dict.fromkeys(evidence))


@dataclass(frozen=True)
class LinkMatch:
    """A subject a question links to, the score, and what the score rests on."""

    title: str
    score: float
    source: str  # "document_number", "title" or "fuzzy"


@dataclass(frozen=True, slots=True)
class StatusAssessment:
    subject: str
    as_of: date
    status: TemporalStatus
    basis: FactStatus  # stated / derived / unknown - the weakest premise used
    evidence: tuple[Evidence, ...]
    notes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "evidence", _unique(self.evidence))

    def as_dict(self) -> dict[str, Any]:
        return {
            "subject": self.subject,
            "as_of": self.as_of.isoformat(),
            "status": self.status.value,
            "basis": self.basis.value,
            "evidence": [item.as_dict() for item in self.evidence],
            "notes": list(self.notes),
        }


@dataclass(frozen=True, slots=True)
class ComparisonRow:
    subject: str
    field: str
    fact: PolicyFact | None
    conflict: PolicyFact | None = None  # why there is no usable value, when something is stated

    def as_dict(self) -> dict[str, Any]:
        conflict = {} if self.conflict is None else {"conflict": self.conflict.as_dict()}
        return {
            "subject": self.subject,
            "field": self.field,
            "fact": None if self.fact is None else self.fact.as_dict(),
            **conflict,
        }


@dataclass(frozen=True, slots=True)
class Comparison:
    field: str
    rows: tuple[ComparisonRow, ...]
    order: tuple[str, ...] | None  # subjects by ascending value, None if any value unknown
    notes: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "field": self.field,
            "rows": [row.as_dict() for row in self.rows],
            "order": None if self.order is None else list(self.order),
            "notes": list(self.notes),
        }


def _weakest(*statuses: FactStatus) -> FactStatus:
    if FactStatus.UNKNOWN in statuses:
        return FactStatus.UNKNOWN
    if FactStatus.DERIVED in statuses:
        return FactStatus.DERIVED
    return FactStatus.STATED


@dataclass
class PolicyKnowledgeBase:
    records: list[PolicyRecord] = field(default_factory=list)
    _library: tuple[tuple[int, ...], Library] | None = field(
        default=None, init=False, repr=False, compare=False
    )

    def add(self, record: PolicyRecord) -> None:
        self.records.append(record)

    # -------------------------------------------------------------- lookup
    def find(self, title: str) -> list[PolicyRecord]:
        """Records whose subject has this title or whose 文号 equals ``title``."""

        key = normalize_title(title)
        return [
            record
            for record in self.records
            if normalize_title(record.subject) == key
            or same_document_number(record.value("document_number"), title)
        ]

    def identities(self, title: str) -> tuple[list[Identity], list[PolicyRecord]]:
        """Distinct policies behind ``title`` and the records that fit more than one.

        POL-2: a notice about the commencement of a policy is not one of its texts, so its
        文号 and dates are not those of the policy.
        """

        return cluster(canonical_order(r for r in self.find(title) if not is_notice(r)))

    def link(self, question: str, *, top: int = 3) -> list[tuple[str, float]]:
        """Rank subjects for a free-text question: ``(title, score)`` pairs.

        See :meth:`link_matches`, which also says where each score came from.
        """

        return [(match.title, match.score) for match in self.link_matches(question, top=top)]

    def link_matches(self, question: str, *, top: int = 3) -> list[LinkMatch]:
        """Rank subjects for a free-text question, with the source of each score.

        * ``document_number`` (1.0): a 文号 delimited in the question
          (:func:`document_number_mentions`) whose normalised key equals the
          subject's. An ``ambiguous`` mention never scores here.
        * ``title`` (1.0): the full 《title》 occurs in the question.
        * ``fuzzy``: character-bigram overlap between question and subject, capped at 0.99.

        A score is returned so callers can abstain on weak links.
        """

        def bigrams(text: str) -> set[str]:
            text = re.sub(r"[^0-9A-Za-z一-鿿]", "", text)
            return {text[i : i + 2] for i in range(len(text) - 1)}

        asked = bigrams(question)
        asked_keys = {
            mention.key
            for mention in document_number_mentions(question)
            if mention.status == "exact" and mention.key
        }
        # subjects of the corpus and policies only mentioned in relations
        named: list[tuple[str, str | None]] = [
            (record.subject, record.value("document_number")) for record in self.records
        ]
        named.extend(
            (relation.target_title, relation.target_number)
            for record in self.records
            for relation in record.relations
        )
        best: dict[str, LinkMatch] = {}
        rank = {"document_number": 2, "title": 1, "fuzzy": 0}
        for subject_title, number in named:
            if document_number_key(number) in asked_keys:
                match = LinkMatch(subject_title, 1.0, "document_number")
            elif f"《{subject_title}》" in question:
                match = LinkMatch(subject_title, 1.0, "title")
            else:
                subject = bigrams(subject_title)
                score = min(0.99, len(subject & asked) / len(subject)) if subject else 0.0
                match = LinkMatch(subject_title, score, "fuzzy")
            held = best.get(subject_title)
            if held is None or (match.score, rank[match.source]) > (
                held.score,
                rank[held.source],
            ):
                best[subject_title] = match
        ranked = sorted(best.values(), key=lambda match: (-match.score, match.title))
        return ranked[:top]

    def resolve(
        self, title: str, *, number: str | None = None, jurisdiction: str | None = None
    ) -> tuple[Identity | None, tuple[str, ...]]:
        """The one policy ``title`` (with optional 文号 / region) names, or why there is none."""

        identities, ambiguous = self.identities(title)
        chosen = [
            identity
            for identity in identities
            if identity.matches(number=number, jurisdiction=jurisdiction)
        ]
        if len(chosen) == 1:
            notes: tuple[str, ...] = ()
            if ambiguous:
                notes = (f"{len(ambiguous)}份无文号、无地区的同名文件无法归属，未使用",)
            return chosen[0], notes
        if not chosen:
            return None, ()
        labels = "；".join(identity.label() for identity in chosen)
        return None, (f"同名文件有{len(chosen)}个（{labels}），需指明文号或地区",)

    def merged(
        self, title: str, *, number: str | None = None, jurisdiction: str | None = None
    ) -> PolicyRecord | None:
        """One record per policy (see ``merge``); disagreeing values are kept as conflicts.

        ``None`` when the title is unknown or names several policies (see ``resolve``).
        """

        identity, _ = self.resolve(title, number=number, jurisdiction=jurisdiction)
        if identity is None or not identity.records:
            return None
        return _merged(identity)

    # -------------------------------------------------------- commencement
    def commencement_of(
        self, title: str, *, number: str | None = None, jurisdiction: str | None = None
    ) -> Commencement:
        """From which day the policy applies, all documents considered (POL-2).

        ``effective_on`` is None whenever a later document changed the day, or may have,
        and no exact new day can be established; the notes say why.
        """

        identity, why = self.resolve(title, number=number, jurisdiction=jurisdiction)
        if identity is None and why:
            return Commencement(title, None, (), why)
        library = self._commencements()
        policy = _policy(title, identity, number, jurisdiction)
        found = library.commencement(policy)
        if identity is None and not found.evidence:
            return Commencement(title, None, (), ("语料中没有该文件", *found.notes))
        return replace(found, notes=(*why, *found.notes))

    def _commencements(self) -> Library:
        """What the documents say about commencements, read once per set of records."""

        key = tuple(id(record) for record in self.records)
        if self._library is None or self._library[0] != key:
            self._library = (key, Library(canonical_order(self.records), self._policy_named))
        return self._library[1]

    def _policy_named(self, title: str, number: str | None) -> Policy | None:
        identity, _ = self.resolve(title, number=number)
        if identity is None and number is not None:
            identity, _ = self.resolve(title)
        if identity is None or not identity.records:
            return None
        return _policy(title, identity, number, None)

    def _applied(self, identity: Identity) -> PolicyRecord:
        """The merged record of a policy with the commencement that applies to it."""

        policy = _policy(identity.records[0].subject, identity, None, None)
        return _with_commencement(_merged(identity), self._commencements().commencement(policy))

    def incoming(
        self, record: PolicyRecord, *, members: tuple[PolicyRecord, ...] = ()
    ) -> tuple[list[tuple[PolicyRecord, PolicyRelation]], list[str]]:
        """Relations whose target is ``record``, and why same-titled ones were refused.

        A title match is refused when the relation names a different 文号, or the
        regions of the target and of the stating document (or of the relation's
        文号) differ - unless the stating document is national.

        P9-02/03-R: a same-titled repeal made by ``record`` itself or by one of
        ``members`` (the records merged into it) is about another version when
        that record has its own 文号, and is skipped. When it has none, the
        member may itself be the earlier version (the identity could not tell
        them apart), so an unresolved repeal is kept and stays unresolved.
        """

        key = normalize_title(record.subject)
        number = record.value("document_number")
        number_key = document_number_key(number)
        region = record.value("jurisdiction")
        found: list[tuple[PolicyRecord, PolicyRelation]] = []
        refused: list[str] = []
        for other in canonical_order(self.records):
            if other is record:
                continue
            member = any(other is item for item in members)
            for relation in other.relations:
                if _about_another(other, relation, member):
                    continue
                target_key = document_number_key(relation.target_number)
                if number_key is not None and target_key == number_key:
                    found.append((other, relation))
                    continue
                if normalize_title(relation.target_title) != key:
                    continue
                if number_key is not None and target_key is not None and target_key != number_key:
                    refused.append(
                        f"《{other.subject}》提及同名文件，但文号为{relation.target_number}，"
                        f"与本文件{number}不同，未关联"
                    )
                    continue
                stated = jurisdiction([], relation.target_number) or other.value("jurisdiction")
                if region is not None and stated is not None and stated not in {region, NATIONAL}:
                    refused.append(
                        f"《{other.subject}》提及同名文件，但所属地区为{stated}，"
                        f"与本文件{region}不同，未关联"
                    )
                    continue
                found.append((other, relation))
        return found, refused

    def relations_to(self, record: PolicyRecord) -> list[tuple[PolicyRecord, PolicyRelation]]:
        """Relations in other records whose target is ``record`` (see ``incoming``)."""

        return self.incoming(record)[0]

    # -------------------------------------------------------------- status
    def status_as_of(
        self,
        title: str,
        as_of: date,
        *,
        number: str | None = None,
        jurisdiction: str | None = None,
    ) -> StatusAssessment:
        identity, notes_found = self.resolve(title, number=number, jurisdiction=jurisdiction)
        if identity is None and notes_found:  # several same-titled policies
            return StatusAssessment(
                title, as_of, TemporalStatus.UNKNOWN, FactStatus.UNKNOWN, (), notes_found
            )
        record = None if identity is None or not identity.records else _merged(identity)
        stub = record is None
        if record is None:
            # not a document of the corpus, but another document may speak about it
            record = PolicyRecord("", title)
            stated_number = number
            if stated_number is None and (found := DOCUMENT_NUMBER.fullmatch(title.strip())):
                stated_number = found.group(0)
            if stated_number is not None:
                record.facts["document_number"] = PolicyFact(
                    "document_number", stated_number, FactStatus.STATED, (), "query"
                )
            if jurisdiction is not None:
                record.facts["jurisdiction"] = PolicyFact(
                    "jurisdiction", jurisdiction, FactStatus.STATED, (), "query"
                )
        notes: list[str] = list(notes_found)
        members = () if identity is None else tuple(identity.records)
        incoming, refused = self.incoming(record, members=members)
        notes.extend(refused)
        commencement = self._commencements().commencement(
            _policy(title, identity, number, jurisdiction)
        )
        if commencement.changed:
            record = _with_commencement(record, commencement)
            notes.extend(commencement.notes)
        incoming = _without_suspensions(incoming, commencement)
        if stub and not incoming and not commencement.evidence:
            return StatusAssessment(
                title,
                as_of,
                TemporalStatus.UNKNOWN,
                FactStatus.UNKNOWN,
                (),
                ("语料中没有该文件", *notes),
            )
        if stub:
            notes.append("该文件本身不在语料中，以下仅依据其他文件的表述")

        unresolved: list[Evidence] = []
        carved: list[Evidence] = []
        repealed = self._repealed(record, incoming, as_of, notes, unresolved, carved)
        if repealed is not None:
            return repealed

        for source, relation in incoming:
            if relation.kind in {RelationKind.BASED_ON, RelationKind.REVISES}:
                notes.append(
                    f"《{source.subject}》在本文件基础上制定或修订，但未见明示废止，不能推定本文件已失效"
                )

        own = _own_status(record, as_of, notes, _caveat(incoming, unresolved))
        own = _unless_extended(record, own)
        if unresolved and own.status.value in _STILL_IN_FORCE:
            return StatusAssessment(
                record.subject,
                as_of,
                TemporalStatus.REPEAL_UNRESOLVED,
                FactStatus.UNKNOWN,
                (*unresolved, *carved, *own.evidence),
                own.notes,
            )
        return replace(own, evidence=(*own.evidence, *carved))

    def _repealed(
        self,
        record: PolicyRecord,
        incoming: list[tuple[PolicyRecord, PolicyRelation]],
        as_of: date,
        notes: list[str],
        unresolved: list[Evidence],
        carved: list[Evidence],
    ) -> StatusAssessment | None:
        """The first repeal that decides the status.

        The exceptions of every repeal that does not decide it (partial, proposed,
        reported, conditional, undated or not yet effective) are noted, and quoted
        in ``carved``.
        """

        for source, relation in incoming:
            if relation.kind is not RelationKind.REPEALS:
                continue
            outcome = self._repeal(record, source, relation, as_of, notes, unresolved)
            if outcome is not None:
                return replace(outcome, evidence=(*outcome.evidence, *carved))
            carved.append(relation.evidence)
            if relation.exceptions:
                notes.append(_exception_note(_source_name(source, relation), relation))
                carved.extend(relation.exceptions)
        return None

    def _repeal(
        self,
        record: PolicyRecord,
        source: PolicyRecord,
        relation: PolicyRelation,
        as_of: date,
        notes: list[str],
        unresolved: list[Evidence],
    ) -> StatusAssessment | None:
        """Apply one repeal statement; a status only for an in-force whole repeal."""

        name = _source_name(source, relation)
        if relation.target_identity is TargetIdentity.UNRESOLVED:
            stated = f"（{relation.target_number}）" if relation.target_number else ""
            notes.append(
                f"{name}声明废止同名文件{stated}，但文号不全，无法确认所指是否为本文件，未据此认定"
            )
            unresolved.append(relation.evidence)
            return None
        if relation.scope is RepealScope.PARTIAL:
            planned = "拟" if relation.modality is EffectModality.PROPOSED else ""
            notes.append(
                f"{name}{planned}废止本文件的部分内容（{relation.parts}），其余部分的状态按本文件自身判断"
            )
            return None
        if relation.modality is EffectModality.PROPOSED:
            notes.append(f"{name}拟废止本文件（草案或拟议表述），尚非废止行为")
            return None
        source_record = self._acting(source)
        when, premises, basis = _repeal_date(relation, source_record)
        if when is None:
            notes.append(f"{name}{_unresolved_reason(relation)}")
            unresolved.extend((relation.evidence, *relation.effective_evidence))
            return None
        if as_of < when:
            notes.append(f"{name}声明废止本文件，自{when.isoformat()}起生效，晚于查询日期")
            return None
        repeal_notes = [f"{name}声明自{when.isoformat()}起废止本文件"]
        if relation.transition:
            repeal_notes.append("废止声明附有过渡条款，部分事项可能仍按本文件办理")
        if relation.exceptions:
            quoted = "；".join(item.quote for item in relation.exceptions)
            repeal_notes.append(f"废止声明附有例外条款，例外事项不在废止之列：{quoted}")
        return StatusAssessment(
            record.subject,
            as_of,
            TemporalStatus.REPEALED_PER_STATEMENT,
            basis,
            (relation.evidence, *premises, *relation.transition, *relation.exceptions),
            (*notes, *repeal_notes),
        )

    def _acting(self, source: PolicyRecord) -> PolicyRecord:
        """The policy that declares a repeal, with its own commencement as it applies."""

        if is_notice(source):
            return source
        identity, _ = self.resolve(
            source.subject,
            number=source.value("document_number"),
            jurisdiction=source.value("jurisdiction"),
        )
        return source if identity is None or not identity.records else self._applied(identity)

    def filter_as_of(self, as_of: date) -> dict[TemporalStatus, list[str]]:
        """Temporal retrieval support: partition policies by their status on ``as_of``.

        Same-titled policies of different regions or 文号 are listed separately,
        labelled with their region and 文号 after the title.
        """

        groups: dict[TemporalStatus, list[str]] = {status: [] for status in TemporalStatus}
        seen: set[str] = set()
        for record in self.records:
            key = normalize_title(record.subject)
            if key in seen:
                continue
            seen.add(key)
            identities, _ = self.identities(record.subject)
            if len(identities) <= 1:
                groups[self.status_as_of(record.subject, as_of).status].append(record.subject)
                continue
            for identity in identities:
                assessment = self.status_as_of(
                    record.subject,
                    as_of,
                    number=identity.number,
                    jurisdiction=identity.jurisdiction,
                )
                groups[assessment.status].append(f"{record.subject}（{identity.label()}）")
        return groups

    # ---------------------------------------------------------- comparison
    def compare(self, titles: list[str], field_name: str) -> Comparison:
        rows: list[ComparisonRow] = []
        notes: list[str] = []
        for title in titles:
            identity, why = self.resolve(title)
            record = None if identity is None or not identity.records else self._applied(identity)
            fact = None if record is None else record.get(field_name)
            conflict = None if record is None else _no_value(record, field_name)
            subject = title if record is None else record.subject
            rows.append(ComparisonRow(subject, field_name, fact, conflict))
            if record is None:
                notes.extend(why or (f"语料中没有《{title}》",))
            elif (note := _value_note(rows[-1])) is not None:
                notes.append(note)
        order: tuple[str, ...] | None = None
        if all(row.fact is not None for row in rows):
            try:
                ordered = sorted(rows, key=lambda row: row.fact.value)  # type: ignore[union-attr]
                order = tuple(row.subject for row in ordered)
            except TypeError:
                order = None
        return Comparison(field_name, tuple(rows), order, tuple(notes))


def _about_another(other: PolicyRecord, relation: PolicyRelation, member: bool) -> bool:
    """A relation that is not about the policy its title names, or about another version."""

    if only_commencement(other, relation):
        return True
    return member and (
        relation.target_identity is TargetIdentity.DISTINCT_VERSION
        or (
            relation.target_identity is TargetIdentity.UNRESOLVED
            and document_number_key(other.value("document_number")) is not None
        )
    )


def _without_suspensions(
    incoming: list[tuple[PolicyRecord, PolicyRelation]], found: Commencement
) -> list[tuple[PolicyRecord, PolicyRelation]]:
    """Without 《A》暂缓施行 once it is known from which day 《A》 applies."""

    if found.effective_on is None:
        return incoming
    return [
        (source, relation)
        for source, relation in incoming
        if not (
            (found.changed or _is_quoted(relation.evidence, found))
            and only_commencement(source, relation, settled=True)
        )
    ]


def _is_quoted(evidence: Evidence, found: Commencement) -> bool:
    """曾考虑暂缓, 现决定仍按原日期施行: the sentence itself settles that the day stays."""

    return any(
        quote.document_id == evidence.document_id
        and quote.start < evidence.end
        and evidence.start < quote.end
        for quote in found.evidence
    )


def _merged(identity: Identity) -> PolicyRecord:
    """One record of the policy; dates that a text only passes on are left out of it."""

    return merge_records(
        [
            record if speaks_of_itself(record) else replace(record, facts=_undated(record))
            for record in identity.records
        ]
    )


def _undated(record: PolicyRecord) -> dict[str, PolicyFact]:
    dropped = {*_COMMENCEMENT_FACTS, "validity_window", "validity_inconsistent"}
    return {name: fact for name, fact in record.facts.items() if name not in dropped}


def _policy(
    title: str, identity: Identity | None, number: str | None, jurisdiction: str | None
) -> Policy:
    """How a policy may be named by other documents, and the day its own text gives."""

    if identity is None or not identity.records:
        stated = DOCUMENT_NUMBER.fullmatch(title.strip())
        number = number or (stated.group(0) if stated else None)
        return Policy(title_key(title), document_number_key(number), jurisdiction)
    record = _merged(identity)
    region = next((found for item in identity.records if (found := region_of(item))), None)
    fact = record.get("effective_on")
    disputed = record.get("effective_on_conflict") or record.get("effective_on_imprecise")
    shown = fact or disputed
    return Policy(
        title_key(record.subject),
        document_number_key(next(filter(None, map(number_of, identity.records)), number)),
        region or jurisdiction,
        None if fact is None else fact.value,
        () if shown is None else shown.evidence,
        _article(identity.records, fact),
        "" if disputed is None else "本文件写明的施行日期互相冲突或不能确定到日，未选取",
    )


def _article(records: Iterable[PolicyRecord], fact: PolicyFact | None) -> str:
    """The article of the policy that says from which day it applies."""

    for quoted in () if fact is None else fact.evidence:
        for record in records:
            if record.document_id == quoted.document_id and record.context is not None:
                found = ARTICLE.findall(record.context.text[: quoted.start])
                return str(found[-1]) if found else ""
    return ""


def _with_commencement(record: PolicyRecord, found: Commencement) -> PolicyRecord:
    """``record`` as a later notice left it; what depends on the day is derived again."""

    if not found.changed:
        return record
    facts = _undated(record)
    if found.effective_on is None:
        name, value, status = "effective_on_unsettled", None, FactStatus.UNKNOWN
    else:
        name, value, status = "effective_on", found.effective_on, FactStatus.STATED
    note = "；".join(found.notes)
    facts[name] = PolicyFact(name, value, status, found.evidence, "commencement", note)
    if "expires_on_conflict" not in facts and (derived := derived_validity(facts)):
        facts[derived.name] = derived.as_fact()
    return replace(record, facts=facts, relations=list(record.relations))


def _source_name(source: PolicyRecord, relation: PolicyRelation) -> str:
    name = f"《{source.subject}》"
    if relation.target_identity is not TargetIdentity.NAMED and (
        number := source.value("document_number")
    ):
        return f"{name}（{number}）"  # same title: tell the versions apart
    return name


def _exception_note(name: str, relation: PolicyRelation) -> str:
    """The exceptions of a repeal that is not, or not yet, known to have taken effect."""

    quoted = "；".join(item.quote for item in relation.exceptions)
    return f"{name}的上述声明附有例外条款（不表示废止已经生效）：{quoted}"


def _repeal_date(
    relation: PolicyRelation, source: PolicyRecord
) -> tuple[date | None, tuple[Evidence, ...], FactStatus]:
    """The day a repeal takes effect, its premises and basis; None when it is not known."""

    undecided: tuple[None, tuple[Evidence, ...], FactStatus] = (None, (), FactStatus.UNKNOWN)
    if relation.modality in {EffectModality.REPORTED, EffectModality.UNCLEAR}:
        return undecided
    # with the source's own 印发/发布/公布, possibly dated by another of its documents
    event = None if relation.effective_event is None else source.get(relation.effective_event)
    if event is not None:
        return event.value, event.evidence, event.status
    if relation.modality is EffectModality.CONDITIONAL or relation.effective_event is not None:
        return undecided
    if relation.effective_from is not None:
        return relation.effective_from, relation.effective_evidence, FactStatus.STATED
    effective = source.get("effective_on")
    if effective is None or source.get("effective_on_conflict") is not None:
        return undecided
    return effective.value, effective.evidence, effective.status


def _unresolved_reason(relation: PolicyRelation) -> str:
    if relation.modality is EffectModality.REPORTED:
        return "转述本文件已被废止；转述不是废止文件本身，未据此认定"
    if relation.modality is EffectModality.UNCLEAR:
        return "有语句提到本文件不再有效，但对象、时间或语气无法确认，未据此认定"
    if relation.modality is EffectModality.CONDITIONAL:
        return f"声明在条件满足后废止本文件（{relation.condition}），条件是否满足未知"
    return "声明废止本文件，但未载明废止或施行日期，无法判断截至该日是否已废止"


def _no_value(record: PolicyRecord, field_name: str) -> PolicyFact | None:
    """What the record says about a field it gives no usable value for."""

    return next(
        (
            fact
            for reason in ("conflict", "imprecise", "unsettled")
            if (fact := record.get(f"{field_name}_{reason}")) is not None
        ),
        None,
    )


def _value_note(row: ComparisonRow) -> str | None:
    """What limits the use of a compared value."""

    if row.conflict is not None and row.conflict.field.endswith("_imprecise"):
        return _written_note(f"《{row.subject}》的 {row.field} ", row.conflict)
    if row.conflict is not None and row.conflict.field.endswith("_unsettled"):
        return f"《{row.subject}》的 {row.field} 未能确定：{row.conflict.note}"
    if row.conflict is not None:
        return f"《{row.subject}》的 {row.field} 有互相冲突的陈述，未选取"
    if row.fact is None:
        return f"《{row.subject}》未载明 {row.field}"
    if row.fact.status is FactStatus.DERIVED:
        return f"《{row.subject}》的 {row.field} 为推算值（{row.fact.rule}）"
    return None


def _caveat(incoming: list[tuple[PolicyRecord, PolicyRelation]], unresolved: list[Evidence]) -> str:
    """What may be said about repeals and changes next to an in-force status."""

    if unresolved:
        return UNRESOLVED_CAVEAT
    declared = {RelationKind.REPEALS, RelationKind.REVISES}
    if any(relation.kind in declared for _, relation in incoming):
        return DECLARED_CAVEAT
    return CORPUS_CAVEAT


def _own_status(
    record: PolicyRecord, as_of: date, notes: list[str], caveat: str
) -> StatusAssessment:
    """The status from the policy's own dates; ``notes`` may be added to."""

    effective = record.get("effective_on") or record.get("effective_on_imprecise")
    started = None if effective is None else _reached(effective, as_of)
    if effective is not None and record.get("effective_on_conflict") is None and started is False:
        return StatusAssessment(
            record.subject,
            as_of,
            TemporalStatus.NOT_YET_EFFECTIVE,
            effective.status,
            effective.evidence,
            tuple(notes),
        )
    if (conflicting := _conflicting_dates(record, as_of, notes)) is not None:
        return conflicting
    if effective is None or started is None:
        return _without_commencement(record, as_of, notes)
    if (contradictory := _contradictory_ends(record, as_of, notes)) is not None:
        return contradictory
    if (vague := _vague_end(record, effective, as_of, notes)) is not None:
        return vague
    if (expires := _stated_end(record)) is not None:
        expired = _passed(expires, as_of)
        return StatusAssessment(
            record.subject,
            as_of,
            (
                TemporalStatus.EXPIRED_PER_VALIDITY
                if expired
                else TemporalStatus.WITHIN_STATED_VALIDITY
            ),
            _weakest(effective.status, expires.status),
            effective.evidence + expires.evidence,
            tuple(notes) if expired else (*notes, caveat),
        )
    return _without_stated_end(record, effective, as_of, notes, caveat)


def _unless_extended(record: PolicyRecord, own: StatusAssessment) -> StatusAssessment:
    """WP-POL (V2): a policy whose term was extended has not ended with its first term."""

    extended = record.get("validity_extended")
    if extended is None or own.status is not TemporalStatus.EXPIRED_PER_VALIDITY:
        return own
    return replace(
        own,
        status=TemporalStatus.UNKNOWN,
        basis=FactStatus.UNKNOWN,
        evidence=own.evidence + extended.evidence,
        notes=(*own.notes, "原文另载明期限延长，延长后的届满日无法确认，未据此判断已到期"),
    )


def _without_stated_end(
    record: PolicyRecord, effective: PolicyFact, as_of: date, notes: list[str], caveat: str
) -> StatusAssessment:
    """In effect, and no date is written on which the policy ends."""

    if (window := record.get("validity_window")) is not None:
        return _within_nominal_window(record.subject, window, as_of, notes, caveat)
    if (term := record.get("validity_unattributed")) is not None:
        return _term_of_unknown_holder(record.subject, effective, term, as_of, notes)
    return StatusAssessment(
        record.subject,
        as_of,
        TemporalStatus.EFFECTIVE_NO_END_STATED,
        effective.status,
        effective.evidence,
        (*notes, "原文未载明有效期", caveat),
    )


def _term_of_unknown_holder(
    subject: str, effective: PolicyFact, term: PolicyFact, as_of: date, notes: list[str]
) -> StatusAssessment:
    """WP-POL (V2-V4): a term is stated, but whose it is, or how long, cannot be told."""

    return StatusAssessment(
        subject,
        as_of,
        TemporalStatus.UNKNOWN,
        FactStatus.UNKNOWN,
        effective.evidence + term.evidence,
        (*notes, _UNREAD_TERM_NOTE if term.rule == TERM_NOT_UNDERSTOOD else _WHOSE_TERM_NOTE),
    )


def _span(fact: PolicyFact) -> tuple[date | None, date | None]:
    """The first and last day a date fact may mean; no days when it cannot be read."""

    if isinstance(fact.value, date):
        return fact.value, fact.value
    return fact.value["earliest"], fact.value["latest"]


def _reached(fact: PolicyFact, as_of: date) -> bool | None:
    """Whether ``as_of`` is on or after the date; None on the days it depends on the reading."""

    earliest, latest = _span(fact)
    if earliest is None or latest is None or earliest <= as_of < latest:
        return None
    return as_of >= latest


def _passed(fact: PolicyFact, as_of: date) -> bool | None:
    """Whether the date is over on ``as_of``; None when it depends on the reading."""

    earliest, latest = _span(fact)
    if earliest is None or latest is None or earliest < as_of <= latest:
        return None
    return as_of > latest


def _stated_end(record: PolicyRecord) -> PolicyFact | None:
    return record.get("expires_on") or record.get("expires_on_imprecise")


def _written_note(label: str, fact: PolicyFact) -> str:
    return f"{label}写作“{'、'.join(fact.value['texts'])}”，无法确定到日"


def _vague_end(
    record: PolicyRecord, effective: PolicyFact, as_of: date, notes: list[str]
) -> StatusAssessment | None:
    """PI-2 (S1): undecided when dates stated without an exact day do not settle the end.

    That is on the days their readings differ, and on the days a validity period says
    otherwise than a stated end it cannot be reconciled with. Exact dates are compared in
    ``_contradictory_ends``.
    """

    end, period = _stated_end(record), record.get("validity_period")
    vague = [fact for fact in (effective, end) if fact and fact.field.endswith("_imprecise")]
    if not vague or (end is None and period is None):
        return None
    if end is not None and _settles(end, effective, period, as_of):
        return None
    evidence = effective.evidence
    for fact, label in ((effective, "施行日期"), (end, "到期日")):
        if fact in vague:
            notes.append(_written_note(label, fact))
    if end is not None:
        evidence += end.evidence
    if period is not None:
        evidence += period.evidence
        contradicted = end is not None and _reconciled(effective, period, end) is False
        notes.append(
            "载明的有效期与到期日不一致，未选取其一"
            if contradicted
            else "载明了有效期，但与查询日期的关系无法确定"
        )
    return StatusAssessment(
        record.subject,
        as_of,
        TemporalStatus.UNKNOWN,
        FactStatus.UNKNOWN,
        evidence,
        tuple(notes),
    )


def _settles(
    end: PolicyFact, effective: PolicyFact, period: PolicyFact | None, as_of: date
) -> bool:
    """Whether the stated end decides ``as_of``: its readings agree, and so does the
    period where the two cannot be reconciled."""

    passed = _passed(end, as_of)
    if passed is None or period is None or _reconciled(effective, period, end):
        return passed is not None
    return _nominally_passed(effective, period, as_of) is passed


def _nominal_ends(effective: PolicyFact, period: PolicyFact) -> tuple[date, date] | None:
    """The first and last day the period may end, for any commencement day and counting
    convention; None when the commencement names no day that exists."""

    first, last = _span(effective)
    if first is None or last is None:
        return None
    years, months = period.value["years"], period.value["months"]
    margin = timedelta(days=VALIDITY_MARGIN_DAYS)
    return (
        add_period_minus_one_day(first, years, months) - margin,
        add_period_minus_one_day(last, years, months) + margin,
    )


def _reconciled(effective: PolicyFact, period: PolicyFact, end: PolicyFact) -> bool | None:
    """Whether the period may end on a day the stated end may mean; None when one of the
    dates cannot be read."""

    nominal = _nominal_ends(effective, period)
    first, last = _span(end)
    if nominal is None or first is None or last is None:
        return None
    return first <= nominal[1] and nominal[0] <= last


def _nominally_passed(effective: PolicyFact, period: PolicyFact, as_of: date) -> bool | None:
    nominal = _nominal_ends(effective, period)
    if nominal is None or nominal[0] <= as_of <= nominal[1]:
        return None
    return as_of > nominal[1]


def _conflicting_dates(
    record: PolicyRecord, as_of: date, notes: list[str]
) -> StatusAssessment | None:
    effect_conflict = record.get("effective_on_conflict")
    period_conflict = record.get("validity_period_conflict")
    expiry_conflict = record.get("expires_on_conflict")
    if effect_conflict is not None:
        notes.append(f"本文件的施行条款给出不同日期，未选取：{'、'.join(effect_conflict.value)}")
    if period_conflict is not None:
        notes.append("本文件载有互相冲突的有效期，无法判断是否仍在有效期内")
    if expiry_conflict is not None:
        notes.append("本文件载有互相冲突的到期日，无法确定到期日")
    conflicts = [fact for fact in (effect_conflict, period_conflict, expiry_conflict) if fact]
    if not conflicts:
        return None
    return StatusAssessment(
        record.subject,
        as_of,
        TemporalStatus.UNKNOWN,
        FactStatus.UNKNOWN,
        tuple(ev for fact in conflicts for ev in fact.evidence),
        tuple(notes),
    )


def _without_commencement(record: PolicyRecord, as_of: date, notes: list[str]) -> StatusAssessment:
    for name, wording in (
        ("proposed_effective_on", "仅载明拟施行日期（草案或拟议），尚未确定施行"),
        ("conditional_effective_on", "施行日期附有条件，条件是否满足未知"),
    ):
        if (fact := record.get(name)) is not None:
            notes.append(f"{wording}：{fact.value.isoformat()}")
    if record.get("effective_rule") is not None:
        notes.append("文件规定自印发/发布/公布之日起施行，但未载明该日期")
    missing = "施行日期未载明"
    if (vague := record.get("effective_on_imprecise")) is not None:
        if (undecided := _vague_end(record, vague, as_of, notes)) is not None:
            return undecided
        missing = _written_note("施行日期", vague)
    if (unsettled := record.get("effective_on_unsettled")) is not None:
        missing, vague = _MAY_HAVE_CHANGED, unsettled
    expires = _stated_end(record)
    if expires is not None and _passed(expires, as_of):
        return StatusAssessment(
            record.subject,
            as_of,
            TemporalStatus.EXPIRED_PER_VALIDITY,
            expires.status,
            expires.evidence,
            (*notes, missing),
        )
    return StatusAssessment(
        record.subject,
        as_of,
        TemporalStatus.UNKNOWN,
        FactStatus.UNKNOWN,
        tuple(item for fact in (vague, expires) if fact is not None for item in fact.evidence),
        (*notes, "原文未载明施行日期" if vague is None else missing),
    )


def _contradictory_ends(
    record: PolicyRecord, as_of: date, notes: list[str]
) -> StatusAssessment | None:
    """S1: undecided only on the days when the two stated ends disagree."""

    fact = record.get("validity_inconsistent")
    if fact is None:
        return None
    nominal: date = fact.value["nominal_end"]
    expires: date = fact.value["expires_on"]
    margin = timedelta(days=VALIDITY_MARGIN_DAYS)
    stated = (
        f"按施行日加有效期推算的名义末日{nominal.isoformat()}"
        f"与载明的到期日{expires.isoformat()}不一致"
    )
    ended = as_of > expires and as_of > nominal + margin
    if ended or (as_of <= expires and as_of < nominal - margin):
        notes.append(f"{stated}，两者对查询日期的结论相同")
        return None
    return StatusAssessment(
        record.subject,
        as_of,
        TemporalStatus.UNKNOWN,
        FactStatus.UNKNOWN,
        fact.evidence,
        (*notes, f"{stated}，未选取其一，无法判断查询日期是否仍在有效期内"),
    )


def _within_nominal_window(
    subject: str, window: PolicyFact, as_of: date, notes: list[str], caveat: str
) -> StatusAssessment:
    end: date = window.value["nominal_end"]
    margin = timedelta(days=VALIDITY_MARGIN_DAYS)
    extra = [
        f"到期日为推算值（生效日加有效期，名义末日{end.isoformat()}），"
        "原文未写明到期日和期间计算规则"
    ]
    status, basis = TemporalStatus.EXPIRED_PER_VALIDITY, FactStatus.DERIVED
    if as_of < end - margin:
        status = TemporalStatus.WITHIN_STATED_VALIDITY
        extra.append(caveat)
    elif as_of <= end + margin:
        status, basis = TemporalStatus.UNKNOWN, FactStatus.UNKNOWN
        extra.append(f"查询日期距名义末日不足{VALIDITY_MARGIN_DAYS}天，取决于未载明的计算规则")
    return StatusAssessment(subject, as_of, status, basis, window.evidence, (*notes, *extra))
