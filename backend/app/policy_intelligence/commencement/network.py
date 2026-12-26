"""The commencement of one policy, given everything a knowledge base says.

``Library`` gathers what the documents say, by the policy they say it about. A statement
belongs to a policy when it gives its 文号, or its title without contradicting its 文号 or
region. A title that is only nearly that of a policy, and of no other document, makes the
policy undecided (T1). Policies that take effect together are followed through the notices
that change one of them without mentioning the other (R1, R3, R4).
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from functools import cached_property, lru_cache
from typing import Any

from app.policy_intelligence.commencement.reading import read
from app.policy_intelligence.commencement.sentence import policies_in
from app.policy_intelligence.commencement.settlement import Said, Settled, settle
from app.policy_intelligence.commencement.statements import (
    Link,
    Reading,
    Says,
    Statement,
    Tie,
)
from app.policy_intelligence.commencement.tokens import (
    ACT_GENRE,
    GENRE,
    Mention,
    is_derived,
    is_issue_of,
    own_number,
    title_key,
)
from app.policy_intelligence.commencement.wording import FIELD, NOT_MOVED, TAKE
from app.policy_intelligence.fact_extraction.patterns import CJK, DOCUMENT_NUMBER
from app.policy_intelligence.identity import NATIONAL, document_number_key
from app.policy_intelligence.models import EffectModality, Evidence, PolicyRecord, PolicyRelation

INCOMPLETE = "语料并不完整，不能据此断定施行日期从未变更"
NOTHING_FOUND = f"本库未见改期声明；{INCOMPLETE}"
FACTS = (
    "effective_on",
    "effective_on_conflict",
    "effective_on_written",
    "effective_on_imprecise",
    "proposed_effective_on",
    "conditional_effective_on",
    "effective_rule",
)
_CHANGES = {Says.DAY, Says.ORIGINAL, Says.MOVED, Says.OPEN, Says.UNREAD, Says.REPORTED, Says.CITED}


@dataclass(frozen=True, slots=True)
class Commencement:
    """From which day a policy applies, as far as the corpus tells."""

    subject: str
    effective_on: date | None
    evidence: tuple[Evidence, ...]
    notes: tuple[str, ...]
    changed: bool = False  # a document other than the policy itself decides, or prevents it

    def as_dict(self) -> dict[str, Any]:
        return {
            "subject": self.subject,
            "effective_on": None if self.effective_on is None else self.effective_on.isoformat(),
            "evidence": [item.as_dict() for item in self.evidence],
            "notes": list(self.notes),
        }


@dataclass(frozen=True, slots=True)
class Policy:
    """One policy: how it can be named, and the day its own text gives."""

    title: str
    number: str | None = None
    region: str | None = None
    base: date | None = None
    evidence: tuple[Evidence, ...] = ()
    article: str = ""  # the article of it that sets the day
    unclear: str = ""  # why its own text gives no day, when that is worth saying


@dataclass(frozen=True, slots=True)
class _Text:
    order: int
    record: PolicyRecord
    reading: Reading
    title: str
    dated: date | None
    region: str | None


# --- one document in the corpus ---------------------------------------------------- #
def reading_of(record: PolicyRecord) -> Reading:
    """What the document of ``record`` says; read once."""

    if record.context is None:
        return Reading()
    if record.commencements is None:
        record.commencements = read(record.context)
    reading: Reading = record.commencements
    return reading


def is_notice(record: PolicyRecord) -> bool:
    """A notice about the commencement of the policy its title names, not that policy."""

    return record.context is not None and reading_of(record).notice


def _has_text_of(record: PolicyRecord) -> bool:
    """Whether the document is the policy, not one that only says 我局印发的《A》."""

    if record.context is None:
        return True
    reading = reading_of(record)
    if reading.notice:
        return False
    lines = record.context.text[:400].splitlines()
    key = title_key(record.subject)
    return bool(
        reading.own or reading.policy or any(title_key(x.strip("《》　 ")) == key for x in lines)
    )


_OF_THE_ACT = re.compile(r"本(?:决定|通知|公告|通告|函|批复)\s*$")


def speaks_of_itself(record: PolicyRecord) -> bool:
    """Whether the dates read from the document are those the policy was issued with."""

    reading = reading_of(record)
    key = title_key(record.subject)
    if reading.notice or _dates_the_act(record, key):
        return False
    if record.context is not None and is_derived(title_key(record.context.title), key):
        return False
    if not reading.own and any(_meant(name, key) for name in reading.proposed):
        return False
    said = [item for item in reading.statements if _meant(item.about, key)]
    if not reading.own and not reading.policy and said:
        return False
    return not any(item.says in _CHANGES and not _restates(item) for item in said)


def _meant(name: Mention, key: str) -> bool:
    return name.title == key and not name.is_self


def _restates(item: Statement) -> bool:
    return item.plain and item.says is Says.DAY


def _dates_the_act(record: PolicyRecord, key: str) -> bool:
    """本决定自D起施行 in 关于修改《A》的决定 is the day of the decision."""

    if record.context is None or (fact := record.get("effective_on")) is None:
        return False
    title = title_key(record.context.title)
    inner = title.find(f"《{key}》")
    if inner < 0 or is_issue_of(title, inner):
        return False
    text = record.context.text
    return any(_OF_THE_ACT.search(text[max(0, x.start - 8) : x.start]) for x in fact.evidence)


_ENDS = re.compile(r"撤销|取消|废止|失效|停止(?!施行|实施|生效)|终止|作废|停用")


# 原施行日期取消, 取消《A》D施行的安排: what ends is the day
_DAY_ENDS = re.compile(
    rf"(?:{FIELD}|{TAKE}的?(?:安排|计划|规定|决定))[^，。；《》]{{0,4}}?(?:{_ENDS.pattern})"
    rf"|(?:取消|撤销)[^，。；]{{0,60}}?(?:{FIELD}|{TAKE}的?安排)(?![^，。；《]*》)"
)


# 撤销《通知》, 《A》自D起施行: what ends is the notice
_OTHER_ENDS = re.compile(
    rf"(?:{_ENDS.pattern})《(?P<t>(?:[^《》]|《[^《》]*》)*)》(?:（[^（）]*）)?(?=[，,])"
)


def _ends(quote: str, key: str) -> bool:
    """Whether something in ``quote`` ends that may be the policy ``key``."""

    rest = _OTHER_ENDS.sub(lambda x: x.group() if title_key(x["t"]) == key else "", quote)
    return _ENDS.search(_DAY_ENDS.sub("", rest)) is not None


def only_commencement(
    record: PolicyRecord, relation: PolicyRelation, *, settled: bool = False
) -> bool:
    """Whether what may look like a repeal is about the commencement of its target only.

    So it is when a notice about it is withdrawn, or the sentence was read as giving a
    day. A suspension without a day counts once a later notice has ``settled`` the day.
    """

    key, quoted = title_key(relation.target_title), relation.evidence
    number = document_number_key(relation.target_number)
    return any(
        (item.withdraws and relation.modality is EffectModality.UNCLEAR)
        or (
            item.evidence[0].start < quoted.end
            and quoted.start < item.evidence[0].end
            and not _ends(item.evidence[0].quote, key)
            and _concerns_only_the_day(item, relation.modality, settled)
        )
        for item in reading_of(record).statements
        if item.about.title == key or (number and number == document_number_key(item.about.number))
    )


def _concerns_only_the_day(item: Statement, modality: EffectModality, settled: bool) -> bool:
    if modality is EffectModality.DEFINITE:  # 自D起施行, 原定的D不再施行
        replaced = item.former is not None and item.day is not None and item.former < item.day
        return settled and replaced
    if modality is not EffectModality.UNCLEAR:
        return False
    if item.says is Says.KEPT:  # 不再延期
        return NOT_MOVED.search(item.evidence[0].quote) is not None
    if item.says is Says.PART:
        return True
    return settled if item.plain or item.says is not Says.DAY else True


def _date_of(record: PolicyRecord) -> date | None:
    """When the document was signed, else published; events it narrates are not its own."""

    signed = reading_of(record).signed or record.value("signed_on")
    found = signed or record.value("page_published")
    return found if isinstance(found, date) else None


_REGION = re.compile(
    r"(?!根据|依[据照]|按照?|遵照|参照|由|据|经|城市(?:管理|综合|建设|规划|更新|运行|公用|发展|执法))(?P<r>(?:[一-鿿]{2,8}?|[^\W\d省市县区州全本各我该])(?:自治区|自治州|特别行政区|省|市|县|区|州|盟|旗))"
)


def _places(name: str | None) -> list[str]:
    """甲省, 乙市: the places a name begins with, from the widest."""

    text, found = re.sub(r"\s", "", name or ""), []
    while place := _REGION.match(text):
        found.append(place.group("r"))
        text = text[place.end() :]
    return found


def region_in(name: str | None) -> str | None:
    """The places a name begins with, as it writes them: 甲省乙市."""

    return "".join(_places(name)) or None


_HEADER_NUMBER = re.compile(
    rf"^(?P<lead>[^\n]{{0,80}}?)[（(]?(?P<n>{DOCUMENT_NUMBER.pattern})(?=[）)]?[ \t　]*$|\s)", re.M
)
_SENTENCE = re.compile(r"[。；：:]")
# what stands before the 文号 on its line: a label, the issuing body, (乙市水务局2024年7月3日印发 …
_NUMBER_LEAD = re.compile(
    r"^(?:|(?:.*[\s；;])?(?:发文字?|文件?|文件编)号[:：]?|[（(][^（）()《》\n]{0,60}"
    r"|[一-鿿]{2,30}(?:[局厅委部院办]|政府|办公室|委员会)(?:文件)?)$"
)


# (乙市水务局2024年7月3日印发 …): who issued it, under the title
_ISSUED_IN = re.compile(
    r"^\s*[（(](?P<by>[一-鿿]{4,30})\s*\d{4}\s*年[^（）()\n]{0,60}[）)]?\s*$", re.M
)


def number_of(record: PolicyRecord) -> str | None:
    """The 文号 of a document, also when only a label in its header gives it."""

    if (stated := record.value("document_number")) or record.context is None:
        return None if stated is None else own_number(stated)
    return _header_number(record.context.title, record.context.text[:300])


def _header_number(title: str, text: str) -> str | None:
    """The 文号 on its own line, behind the title, the issuing body or a label."""

    for found in _HEADER_NUMBER.finditer(text):
        number = own_number(found["n"])
        lead = (found["lead"] + found["n"].removesuffix(number)).strip()
        if _SENTENCE.search(text[: found.start()]) and "号" not in lead:
            return None  # the text has begun: what is cited there is another document
        if _NUMBER_LEAD.match(lead) or title_key(lead.strip("《》")) == title_key(title):
            return number
    return None


def _issued_in(record: PolicyRecord) -> str:
    found = _ISSUED_IN.search(record.context.text[:300]) if record.context is not None else None
    return found["by"] if found else ""


def region_of(record: PolicyRecord) -> str | None:
    names: Iterable[str] = record.value("issuers") or ()
    title = record.context.title if record.context is not None else ""
    signer = reading_of(record).signer or _issued_in(record)
    found = next((region for name in (*names, signer, title) if (region := region_in(name))), None)
    return found or record.value("jurisdiction")


def _apart(left: str | None, right: str | None) -> bool:
    """Two places of the same level with different names; others may contain each other."""

    if left is None or right is None or NATIONAL in (left, right):
        return False
    one, two = ({place[-1]: place for place in _places(name) or [name]} for name in (left, right))
    return any(one[level] != two[level] for level in one.keys() & two.keys())


def _elsewhere(left: str | None, right: str | None) -> bool:
    """Two places with different names, of whatever level."""

    one, two = set(_places(left)), set(_places(right))
    return bool(one and two and not one & two)


# --- titles -------------------------------------------------------------------------- #


def _plain_title(title: str) -> str:
    """The title without the place before it and what is in brackets behind it."""

    place = _REGION.match(title)
    rest = title[place.end() :] if place else title
    rest = rest if len(rest) > 4 else title
    return re.sub(r"[（(][^（）()]*[）)]$", "", rest)


_STEM = re.compile(
    rf"^(?P<stem>.*?)(?:管理|实施|暂行|试行|工作|若干)*(?P<genre>{GENRE}|{ACT_GENRE})?(?:（[^）]*）)?$"
)
_REPEATED = re.compile(r"(.{1,6}?)\1+")
_ISSUER = re.compile(r"^.+(?:[省市县区州局厅委]|政府|委员会|办公室)$")


_MOST_EDITS = 3


@lru_cache(maxsize=4096)
def _parts(title: str) -> tuple[str, str | None]:
    """The name without its genre, and the genre."""

    found = _STEM.match(title)
    return (title, None) if found is None else (found.group("stem"), found.group("genre"))


@lru_cache(maxsize=65536)
def nearly(left: str, right: str) -> bool:
    """Wrong, missing, added or exchanged characters, and nothing more.

    What counts is the name without its genre: 甲办法 and 乙办法 differ in all of it.
    """

    if left == right or not left or not right:
        return False
    shorter, longer = sorted((left, right), key=len)
    if _REPEATED.sub(r"\1", left) == _REPEATED.sub(r"\1", right):
        return True
    if longer.endswith(shorter) and _ISSUER.match(longer[: -len(shorter)]):
        return True
    one, two = _parts(left), _parts(right)
    genres = {one[1], two[1]}
    stems = one[0], two[0]
    if None not in genres and len(genres) > 1:
        return False
    if None in genres:  # the genre itself may be misspelt
        stems = left, right
    allowed = _allowed(*stems)
    if stems[0] == stems[1] or _alike(*stems, allowed):
        return True
    # 管理规定 and 管里规定: the mistake is in the words that were taken for the genre
    behind = left[len(stems[0]) :], right[len(stems[1]) :]
    return behind[0] != behind[1] and _alike(left, right, allowed)


def _allowed(left: str, right: str) -> int:
    length = min(len(left), len(right))
    return 0 if length < 2 else 1 if length < 7 else 2 if length < 14 else _MOST_EDITS


def _alike(left: str, right: str, allowed: int) -> bool:
    if Counter(left) == Counter(right):  # exchanged: 海棠区社 for 海棠社区
        return True
    differing = max(
        sum((Counter(left) - Counter(right)).values()),
        sum((Counter(right) - Counter(left)).values()),
    )
    return differing <= allowed and _distance(left, right, allowed) <= allowed


def _distance(left: str, right: str, most: int) -> int:
    """Edits between two titles, an exchange of neighbours counting as one."""

    before: list[int] = []
    row = list(range(len(right) + 1))
    for i, a in enumerate(left, 1):
        following = [i]
        for j, b in enumerate(right, 1):
            cost = min(row[j] + 1, following[j - 1] + 1, row[j - 1] + (a != b))
            if i > 1 and j > 1 and a == right[j - 2] and left[i - 2] == b:
                cost = min(cost, before[j - 2] + 1)
            following.append(cost)
        if min(following) > most:
            return most + 1
        before, row = row, following
    return row[-1]


@dataclass(slots=True)
class _Leaders:
    """What the policies say on which another one depends for its day."""

    days: set[date | None] = field(default_factory=set)
    evidence: list[Evidence] = field(default_factory=list)
    names: list[str] = field(default_factory=list)
    changed: bool = False

    def add(self, found: Commencement, tie: Tie) -> None:
        # a change that does not mention the policy leaves the day of one tied to it open
        unsaid = tie is Tie.TOGETHER and found.changed
        self.days.add(None if unsaid else found.effective_on)
        self.evidence.extend(found.evidence)
        self.names.append(found.subject)
        self.changed = self.changed or found.changed


# what a text may write before a 文号, which a longer 文号 (粤 before 财税) does not begin with
_BEFORE_NUMBER = re.compile(rf"[{CJK}]{{3,}}|[{CJK}]*(?:文件|[局厅委部院办在由])")


_POLICY_TITLE = re.compile(rf"{GENRE}(?:（[^（）]*）)?$")


def _changes_others(text: _Text) -> bool:
    """Whether the document is one that changes the commencement of other policies."""

    about_others = any(
        item.says in _CHANGES and not item.about.is_self for item in text.reading.statements
    )
    return text.reading.notice or (about_others and not text.reading.policy)


# --- the corpus ------------------------------------------------------------------------ #
@dataclass
class Library:
    records: Sequence[PolicyRecord]  # in canonical order
    own_policy: Callable[[str, str | None], Policy | None]  # the policy a title names here
    _settled: dict[Policy, Settled] = field(default_factory=dict)
    _policies: dict[tuple[str, str | None], Policy] = field(default_factory=dict)
    _near: dict[str, list[str]] = field(default_factory=dict)

    def _renumbered(self, reading: Reading) -> Reading:
        """With each 文号 as the corpus has it, without what some texts write before it."""

        def said(item: Statement) -> Statement:
            return replace(item, about=self._renamed(item.about))

        def tied(item: Link) -> Link:
            return replace(item, first=self._renamed(item.first), second=self._renamed(item.second))

        return replace(
            reading,
            statements=tuple(said(item) for item in reading.statements),
            repealed=tuple(said(item) for item in reading.repealed),
            links=tuple(tied(item) for item in reading.links),
        )

    def _renamed(self, name: Mention) -> Mention:
        key = document_number_key(name.number)
        if key is None or key in self._held:
            return name
        for cut in range(1, len(key)):
            title = self._held.get(key[cut:])
            if title is None or not _BEFORE_NUMBER.fullmatch(key[:cut]):
                continue
            if not name.title or name.act or name.title == title or nearly(name.title, title):
                return replace(name, number=key[cut:])
        return name

    @cached_property
    def _held(self) -> dict[str, str]:
        """Every 文号 of the corpus, that of a notice included, and the title it stands for."""

        return {
            key: title_key(item.subject)
            for item in self.records
            if (key := document_number_key(number_of(item)))
        }

    @cached_property
    def texts(self) -> list[_Text]:
        found = []
        for order, record in enumerate(self.records):
            reading = self._renumbered(reading_of(record))
            if reading.statements or reading.links or reading.repealed:
                title = record.context.title or record.subject
                dated = _date_of(record)
                found.append(_Text(order, record, reading, title, dated, region_of(record)))
        return found

    @cached_property
    def titles(self) -> frozenset[str]:
        """The policies whose own text is in the corpus."""

        return frozenset(title_key(item.subject) for item in self.records if _has_text_of(item))

    @cached_property
    def numbers(self) -> dict[str, str]:
        return {
            key: title_key(item.subject)
            for item in self.records
            if not is_notice(item) and (key := document_number_key(number_of(item)))
        }

    @cached_property
    def notices(self) -> dict[str, list[int]]:
        """Documents by the end of their title, to find a notice that another one cites."""

        found: dict[str, list[int]] = {}
        for text in self.texts:
            said = text.reading.statements
            if any(item.says in _CHANGES and not item.about.is_self for item in said):
                title = title_key(text.title)
                if "关于" not in title and _POLICY_TITLE.search(title):
                    continue
                start = title.find("关于")
                found.setdefault(title[max(start, 0) :], []).append(text.order)
        return found

    @cached_property
    def said(self) -> dict[str, list[tuple[_Text, Statement]]]:
        return _by_name(
            (text, item, (item.about,))
            for text in self.texts
            for said in (*text.reading.statements, *text.reading.repealed)
            for item in (
                self._of_notice(said, text)
                if self._is_notice(said)
                else (self._as_given(said, text), *self._passed_on(said, text))
            )
        )

    def _is_notice(self, item: Statement) -> bool:
        """Whether it is said of a notice: by its title, or by the 文号 of one in the corpus."""

        name = item.about
        if name.title:
            return name.act or item.if_notice
        return document_number_key(name.number) in self._notice_numbers

    @cached_property
    def _notice_numbers(self) -> frozenset[str | None]:
        found = (number_of(text.record) for text in self.texts if _changes_others(text))
        return frozenset(document_number_key(number) for number in found if number)

    def _of_notice(self, item: Statement, text: _Text) -> Iterator[Statement]:
        """A notice is changed or withdrawn: so is every commencement that it changed."""

        changed = [said for _, said in self._changed_by(item.about, text)]
        if not changed and not item.withdraws:
            yield from (replace(item, about=name) for name in policies_in(item.about.title))
        for said in changed:
            # 通知中的D修改为D may concern another day than the one of the commencement
            if None in {item.day, item.former} or said.day in {None, item.former}:
                yield replace(item, about=said.about, if_notice=False)

    def _as_given(self, item: Statement, text: _Text) -> Statement:
        """施行日期以《通知》为准: the day is the one in that notice, if the corpus has it."""

        given = {
            said.day
            for _, said in (self._changed_by(item.by, text) if item.by else ())
            if said.says is Says.DAY and self.policy(said.about) == self.policy(item.about)
        }
        if len(given) != 1:
            return item
        return replace(item, says=Says.DAY, day=given.pop(), plain=False)

    def _passed_on(self, item: Statement, text: _Text) -> Iterator[Statement]:
        """What is said of a document whose title does not tell that it changed others."""

        if item.withdraws or item.about.is_self:
            return
        for policy, said in self._changed_by(item.about, text):
            if item.day is not None and item.former is not None and item.former == said.day:
                yield replace(item, about=said.about, says=Says.DAY, plain=False)
            elif not policy and not item.plain and item.says in _CHANGES:
                yield replace(item, about=said.about)

    def _changed_by(self, notice: Mention, text: _Text) -> Iterator[tuple[bool, Statement]]:
        """What ``notice`` changed, and whether it is itself a policy with a commencement."""

        title = notice.title
        number = document_number_key(notice.number)
        orders = self.notices.get(title[max(title.find("关于"), 0) :], ()) if title else ()
        for other in self.texts:
            numbered = number_of(other.record) if number else None
            same = number is not None and document_number_key(numbered) == number
            if other is not text and (other.order in orders or same):
                for said in other.reading.statements:
                    about_other = not said.about.act and not said.about.is_self
                    if said.says in _CHANGES and about_other and not said.withdraws:
                        yield other.reading.policy, said

    @cached_property
    def ties(self) -> dict[str, list[tuple[_Text, Link]]]:
        return _by_name(
            (text, item, (item.first, item.second))
            for text in self.texts
            for item in text.reading.links
        )

    # --- names ----------------------------------------------------------------- #
    def policy(self, name: Mention) -> Policy:
        """The policy a document means by ``name``."""

        number = document_number_key(name.number)
        title = self.numbers.get(number or "") or name.title
        if not name.quoted and title not in self.titles:
            title = next(
                (
                    item
                    for item in sorted(self.titles, key=len, reverse=True)
                    if title.endswith(item)
                ),
                title,
            )
        key = (title, number)
        if key not in self._policies:
            self._policies[key] = self.own_policy(title, number) or Policy(
                title, number, name.region
            )
        return self._policies[key]

    def _names(self, name: Mention, policy: Policy, region: str | None) -> bool | None:
        """Whether ``name`` means ``policy``; None when the titles only nearly agree."""

        number, mine = document_number_key(name.number), document_number_key(policy.number)
        if number is not None and mine is not None:
            return number == mine
        if number is not None and number in self.numbers:
            return False
        if _apart(policy.region, name.region or region):
            return False
        if name.title == policy.title:
            return True
        if not name.quoted and name.title.endswith(policy.title):
            return True
        if not nearly(name.title, policy.title) or self._of_another(name, policy, region):
            return False
        return None

    def _of_another(self, name: Mention, policy: Policy, region: str | None) -> bool:
        """The title is nearly that of ``policy``, and another place or document has it."""

        titles = self._plain_titles.get(_plain_title(name.title), set())
        same = _plain_title(name.title) == _plain_title(policy.title)
        return _elsewhere(policy.region, name.region or region) or bool(titles and not same)

    @cached_property
    def _plain_titles(self) -> dict[str, set[str]]:
        found: dict[str, set[str]] = {}
        for title in self.titles:
            found.setdefault(_plain_title(title), set()).add(title)
        return found

    def _candidates(self, index: dict[str, list[Any]], policy: Policy) -> list[Any]:
        number = document_number_key(policy.number)
        keys = [policy.title, *([f"#{number}"] if number else []), *self._like(policy.title)]
        found = {id(item): (text, item) for key in keys for text, item in index.get(key, ())}
        return list(found.values())

    @cached_property
    def strays(self) -> dict[str, None]:
        """Titles that documents name and that no document in the corpus has."""

        names = (*self.said, *self.ties)
        return {name: None for name in names if name[0] != "#" and name not in self.titles}

    @cached_property
    def _written_with(self) -> dict[str, list[str]]:
        """The strays by the characters in them."""

        found: dict[str, list[str]] = {}
        for name in self.strays:
            for character in dict.fromkeys(name):
                found.setdefault(character, []).append(name)
        return found

    def _like(self, title: str) -> list[str]:
        """The strays that end with ``title`` or are nearly the same; found once.

        At most three characters may differ, so a stray that is nearly ``title`` has one of
        any four of its characters; the four that fewest strays have leave little to compare.
        """

        if title not in self._near:
            stem = _parts(title)[0]
            few = sorted(
                set(stem if len(set(stem)) > _MOST_EDITS else title),
                key=lambda character: (len(self._written_with.get(character, ())), character),
            )
            likely = {title[start:]: None for start in range(1, len(title) - 1)}
            for character in few[: _MOST_EDITS + 1]:
                likely.update(dict.fromkeys(self._written_with.get(character, ())))
            self._near[title] = [
                name
                for name in (likely if len(few) > _MOST_EDITS else self.strays)
                if name != title
                and name in self.strays
                and (name.endswith(title) or nearly(name, title))
            ]
        return self._near[title]

    # --- one policy ------------------------------------------------------------- #
    def settled(self, policy: Policy) -> Settled:
        if policy not in self._settled:
            said = [
                Said(
                    text.title,
                    text.order,
                    text.dated,
                    item,
                    text.reading.notice,
                    text.reading.policy,
                    sure is None,
                    text.reading.issued,
                )
                for text, item in self._candidates(self.said, policy)
                if (sure := self._names(item.about, policy, text.region)) is not False
                and not self._known_act(item, text.order)
                and not (sure is None and item.says in {Says.KEPT, Says.PART})
            ]
            held = {policy.base, *(x.statement.day for x in said)}
            said = [
                item
                for item in said
                if not item.statement.unexplained or item.statement.former in held
            ]
            said.sort(key=lambda item: item.order)
            self._settled[policy] = settle(policy.base, policy.evidence, said, policy.article)
        return self._settled[policy]

    def _known_act(self, item: Statement, order: int) -> bool:
        """A cited notice that is in the corpus speaks for itself."""

        if item.says is not Says.CITED:
            return False
        act = item.act[max(item.act.find("关于"), 0) :]
        return any(found != order for found in self.notices.get(act, ()))

    # --- policies tied to it ------------------------------------------------------- #
    def tied(self, policy: Policy) -> Iterator[tuple[Policy, Tie, Evidence]]:
        """The policies whose commencement bears on that of ``policy``."""

        for text, link in self._candidates(self.ties, policy):
            if self._names(link.first, policy, text.region) is not False:
                yield self.policy(link.second), link.tie, link.evidence
            elif (
                link.tie is Tie.TOGETHER
                and self._names(link.second, policy, text.region) is not False
            ):
                yield self.policy(link.first), link.tie, link.evidence

    def commencement(self, policy: Policy) -> Commencement:
        own = self.settled(policy)
        notes = list(own.notes)
        unsettled = self._unsettled_by(policy, own)
        if unsettled is not None:
            other, evidence = unsettled
            notes.append(
                f"本文件与《{other.title}》的施行日期相关联，后者已变更而未说明本文件，未作判断"
            )
            return Commencement(policy.title, None, (*own.evidence, *evidence), tuple(notes), True)
        if own.words:
            return Commencement(
                policy.title,
                own.day,
                own.evidence,
                tuple(notes),
                own.changed or own.day != policy.base,
            )
        if policy.base is not None:
            caveat = INCOMPLETE if notes else NOTHING_FOUND
            return Commencement(policy.title, own.day, own.evidence, (*notes, caveat))
        return self._from_leader(policy, notes)

    def _from_leader(self, policy: Policy, notes: list[str]) -> Commencement:
        """《A》自《B》施行之日起施行: the day of 《B》 when 《A》 has none of its own."""

        led = self._leaders(policy)
        day = next(iter(led.days)) if len(led.days) == 1 else None
        if day is None:
            notes.extend((policy.unclear or "本文件未载明可以确定的施行日期", INCOMPLETE))
            evidence = tuple(dict.fromkeys(led.evidence)) or policy.evidence
            return Commencement(policy.title, None, evidence, tuple(notes), bool(led.evidence))
        names = "、".join(dict.fromkeys(f"《{name}》" for name in led.names))
        notes.append(f"本文件的施行日期取决于{names}，后者自{day.isoformat()}起施行")
        if not led.changed:
            notes.append(NOTHING_FOUND)
        evidence = tuple(dict.fromkeys(led.evidence))
        return Commencement(policy.title, day, evidence, tuple(notes), True)

    def _leaders(self, policy: Policy) -> _Leaders:
        """The nearest policies with a day of their own that ``policy`` depends on.

        Each policy is visited once, so ties that form a circle end.
        """

        led = _Leaders()
        seen = {policy}
        waiting: list[tuple[Policy, Policy | None]] = [(policy, None)]
        while waiting:
            current, origin = waiting.pop(0)
            ties = list(self.tied(current))
            if origin is not None and all(other == origin for other, _, _ in ties):
                led.days.add(None)  # no day, and nothing to take it from
            for other, tie, evidence in ties:
                if other in seen:
                    continue
                seen.add(other)
                led.evidence.append(evidence)
                if tie is Tie.FOLLOWS:
                    led.days.add(None)
                elif other.base is None and not self.settled(other).words:
                    waiting.append((other, current))
                else:
                    led.add(self.commencement(other), tie)
        return led

    def _unsettled_by(
        self, policy: Policy, own: Settled
    ) -> tuple[Policy, tuple[Evidence, ...]] | None:
        """A tied policy that was changed by a notice which does not mention ``policy``."""

        if policy.base is None and not own.words:
            return None
        network = self._network(policy)
        for other in network:
            settled = self.settled(other)
            if other == policy or not settled.changed or settled.day == own.day:
                continue
            for word in settled.words:
                if (
                    word.order in own.spoken
                    or _older(word.dated, own.firm)
                    or not (own.unaffected is None or _older(own.unaffected, word.dated))
                ):
                    continue
                reached = self._reach(policy, network, word.order)
                if other in reached:
                    return other, (*reached[other], *settled.evidence)
        return None

    def _network(self, policy: Policy) -> dict[Policy, list[tuple[Policy, Evidence]]]:
        """Every policy ``policy`` is tied to, directly or not, with their ties."""

        found: dict[Policy, list[tuple[Policy, Evidence]]] = {}
        waiting = [policy]
        while waiting:
            current = waiting.pop()
            if current in found:
                continue
            found[current] = [(other, evidence) for other, _, evidence in self.tied(current)]
            waiting.extend(other for other, _ in found[current])
        return found

    def _reach(
        self,
        policy: Policy,
        network: dict[Policy, list[tuple[Policy, Evidence]]],
        order: int,
    ) -> dict[Policy, tuple[Evidence, ...]]:
        """The policies whose change by document ``order`` bears on ``policy``, and the ties.

        A policy that the same document speaks about passes nothing on: what the document
        says about it is what applies (R4).
        """

        reached: dict[Policy, tuple[Evidence, ...]] = {policy: ()}
        waiting = [policy]
        while waiting:
            current = waiting.pop(0)
            if current != policy and order in self.settled(current).spoken:
                continue
            for other, evidence in network[current]:
                if other not in reached:
                    reached[other] = tuple(dict.fromkeys((*reached[current], evidence)))
                    waiting.append(other)
        return reached


def _older(dated: date | None, firm: date | None) -> bool:
    return dated is not None and firm is not None and dated < firm


def _by_name(items: Iterable[tuple[_Text, Any, tuple[Mention, ...]]]) -> dict[str, list[Any]]:
    index: dict[str, list[Any]] = {}
    for text, item, names in items:
        for name in names:
            if name.title:
                index.setdefault(name.title, []).append((text, item))
            if (number := document_number_key(name.number)) is not None:
                index.setdefault(f"#{number}", []).append((text, item))
    return index
