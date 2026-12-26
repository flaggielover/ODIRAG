"""What one document says about the day other policies, or its own, take effect.

A unit is read clause by clause. A clause says something about the commencement of a
policy only when the policy itself, or its 施行日期, is what the clause is about; the
date of an application, a training or a subsidy named after the policy is not. What is
about the commencement but cannot be read is kept as ``UNREAD`` and later prevents an
answer (contract 3.6): it is never dropped because no pattern fits it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import replace
from datetime import date

from app.policy_intelligence.commencement import wording as w
from app.policy_intelligence.commencement.plain import D, M
from app.policy_intelligence.commencement.predicate import last
from app.policy_intelligence.commencement.sentence import (
    Sentence,
    decides,
    is_act,
    on_another_matter,
    same,
)
from app.policy_intelligence.commencement.statements import Link, Reading, Says, Statement, Tie
from app.policy_intelligence.commencement.tokens import (
    GENRE,
    Mention,
    Unit,
    is_derived,
    is_issue_of,
    title_key,
    title_unit,
    units,
)
from app.policy_intelligence.commencement.verdict import Verdict, covers_all, judge, judge_aside
from app.policy_intelligence.fact_extraction.context import ExtractionContext
from app.policy_intelligence.fact_extraction.patterns import _WRITTEN_DATE as WRITTEN_DATE
from app.policy_intelligence.fact_extraction.values import read_written_date
from app.policy_intelligence.models import Evidence

_SPACE = re.compile(r"\s+")
_NAME = re.compile(r"《[^《》]*(?:〈[^〈〉]*〉[^《》]*)?》")
_DECIDES = re.compile(r"(?<!未)(?<!没有)(?:决定|批准|同意|通过)")
_ASIDE = re.compile(r"[（(]([^（）()]{2,60})[）)]")
# 此前印发的征求意见稿作废: a draft of before, and not this document
_FORMER_DRAFT = re.compile(
    r"(?:此前|之前|先前|前期|原)[^，。；\n]{0,12}(?:稿|草案|征求意见)[^，。；\n]{0,12}"
)
_NOTICE = re.compile(r"通知|公告|决定|通告|函|批复")
_LIST_LINE = re.compile(rf"[^{D[1:-1]}]{{0,8}}?({M}(?:[、，,]?{M})*)[，；;。、,]*")
_SETS_OWN_DAY = re.compile(rf"{M}[^，]{{0,6}}{D}[^，]{{0,6}}{w.TAKE}")
_SIGNATURE = re.compile(rf"(?P<body>[^，,]{{0,40}}?)(?P<d>{D})(?:印发|发布)?[。]?")
_SIGNER = re.compile(
    r"(?:局|厅|委|委员会|政府|办公室|办|部|会|中心|院|署|处|所|公司|（章）|\(章\))$"
)


_ROW = re.compile(
    rf"(?:\d+|[一二三四五六七八九十]+)?[.．、]?{M}(?:[、，,]?[{M[1:-1]}{D[1:-1]}])*[，；;。]?"
)


# 1《A》D 待定, below the heading of a table
_TABLE_LINE = re.compile(rf"(?:\d+|[一二三四五六七八九十]+)?[.．、]?{M}[^，。；：]{{1,12}}")
_ANNEXED = re.compile(r"附[件表]?所列|所附|附件中的?")


def _columns(shape: str) -> list[str]:
    """The date columns of a table by its heading: 原施行日期, 新施行日期, ..."""

    if re.search(f"{M}|{D}", shape):
        return []
    labels = re.findall(r"([^，]*?)(?:日期|时间)", shape)
    if len(labels) < 2 and not re.match(r"序号|文件名称?", shape):
        return []
    return [
        "former" if re.search(r"原|前", label) else "new" if w.TAKES.search(label) else "other"
        for label in labels
    ]


def read(ctx: ExtractionContext) -> Reading:
    """Everything ``ctx`` says about commencements."""

    return _Reader(ctx).reading()


# 第一条 …, 本办法自D起施行
_ITS_TEXT = re.compile(rf"^\s*第[一二三四五六七八九十百]+[章条]|本{GENRE}(?!稿|草案)", re.MULTILINE)


class _Reader:
    def __init__(self, ctx: ExtractionContext) -> None:
        self.ctx = ctx
        self.statements: list[Statement] = []
        self.doubts: list[Statement] = []  # sentences of which nothing was read
        self.links: list[Link] = []
        self.pending: tuple[Statement, ...] = ()  # "下列文件延期施行" awaiting its list
        self.notice, self.titled = _titled(ctx)
        self.topic = self.titled or _spoken_of(ctx)
        self.reports = any(w.REPORT_TITLE.search(text or "") for text in (ctx.title, ctx.kind))
        draft = ctx.draft and not _FORMER_DRAFT.search(ctx.text[:120])
        proposed = draft or (w.PLANNED.search(ctx.title) and not w.DECIDED.search(ctx.title))
        self.proposal = bool(proposed) and (self.notice or self.reports)
        self.own = "" if self.notice or self.reports else _policy_of(ctx)
        if self.own and _only_passes_on(ctx):
            self.own, self.topic = "", (Mention(self.own),)
        self.proposal = self.proposal or (not self.own and bool(w.IS_A_DRAFT.search(ctx.text)))
        self.before: Statement | None = None  # the last one of the sentence before
        self.annexed: tuple[Statement, ...] = ()  # 附件所列文件, awaiting the annex
        self.joint: Evidence | None = None  # a list of 同步施行 and the policies below it
        self.members: list[Mention] = []
        self.columns: list[str] = []  # what the dates in the rows of a table are
        self.rows: list[tuple[Mention, Evidence]] = []  # policies on a line of their own
        self.proposed: dict[Mention, Evidence] = {}  # changes that are only proposed so far
        self.carried_out: dict[Mention, Evidence] = {}  # and those that were then approved
        self.consulting = False  # 现公开征求意见: the text goes on about what is proposed
        self.supplements = _supplemented(ctx)  # what 关于《A》的补充通知 adds to
        self.since: list[str] = []  # the sentences behind the last one that said something
        self.latest = 0  # the first of the statements made by the last sentence

    def reading(self) -> Reading:
        found = units(self.ctx, is_act)
        for unit in found:
            if unit.heading or unit.question or self.proposal:
                continue
            if unit.shape:
                self._unit(unit)
            self._asides(self.ctx.span(*_trimmed(self.ctx.text, unit)))
        self._from_proposals()
        self._from_title()
        self._from_rows()
        self._from_doubts()
        signed, signer = _signature(self.ctx.text, found)
        signed = signed or labelled_day(self.ctx.text)
        policy = not (self.notice or self.reports) and any(map(_sets_own_day, found))
        said = tuple(dict.fromkeys(self.statements))
        return Reading(
            statements=tuple(item for item in said if not item.if_notice),
            links=tuple(self.links),
            repealed=tuple(item for item in said if item.if_notice),
            reports=self.reports,
            notice=self.notice,
            signed=signed,
            signer=signer,
            own=self.own,
            policy=policy,
            proposed=tuple(self.proposed) if not self.proposal else _policies_named(found),
            issued=bool(_NOTICE.search(title_key(self.ctx.title)[-6:])) and not self.reports,
        )

    def _unit(self, unit: Unit) -> None:
        if unit.own_number is not None:
            return
        evidence = self.ctx.span(*_trimmed(self.ctx.text, unit))
        self.columns = _columns(unit.shape) or self.columns
        if self.annexed and unit.shape.startswith("附"):
            self.pending, self.annexed = self.annexed, ()
        if self.joint is not None and _LIST_LINE.fullmatch(unit.shape):
            self._member(unit, self.joint)
        elif self.pending and _LIST_LINE.fullmatch(unit.shape):
            self.statements.extend(self._listed(unit, evidence))
        elif (self.notice and _ROW.fullmatch(unit.shape)) or (
            "new" in self.columns and _TABLE_LINE.fullmatch(unit.shape)
        ):
            self._row(unit, evidence)
        else:
            self._sentence(unit, evidence)

    def _sentence(self, unit: Unit, evidence: Evidence) -> None:
        sentence = Sentence(unit, evidence, self.topic, self.own, self.reports, self.before)
        links = sentence.links()
        said = [item for item in sentence.statements() if not _only_tied(item, links, unit)]
        said = self._weighed(sentence, evidence, said)
        said = self._after_a_proposal(sentence, said)
        if said:
            self.since = []
        self.links.extend(links)
        self.latest = len(self.statements) if said else self.latest
        self.statements.extend(item for item in said if item.about.title or item.about.number)
        if w.FORMER_LINE.match(sentence.shape) is None:
            self.before = last(said)
        if not (said or links) and (doubt := sentence.doubt()) is not None:
            self.doubts.append(doubt)
        self._list_below(sentence, said)
        self.topic = sentence.named or self.topic

    def _after_a_proposal(self, sentence: Sentence, said: list[Statement]) -> list[Statement]:
        """What a sentence adds to a change before it, or to one that was not made.

        《A》延期至C施行, 未获通过。现决定《A》自D起施行: the day that was decided is new.
        """

        if not any(item.day for item in said):
            return [] if self._only_judges(sentence) else said
        if _DECIDES.search(sentence.shape) is None:
            return said
        return [_as_change(item) if self._only_proposed(item.about) else item for item in said]

    def _only_judges(self, sentence: Sentence) -> bool:
        """该提案已撤回, 该方案已经批准: it says nothing more than that."""

        verdict = self._look_back(sentence)
        named = "《" in sentence.evidence.quote
        return verdict is Verdict.NOT_MADE or (verdict is Verdict.MADE and not named)

    def _look_back(self, sentence: Sentence) -> Verdict | None:
        """《A》延期至D施行。该提案已撤回: what it says of the change before it."""

        text = _SPACE.sub("", sentence.evidence.quote)
        names = sentence.unit.mentions if "《" in text else ()
        return self._judged(text, [name for name in names if name.quoted], sentence.evidence)

    def _asides(self, evidence: Evidence) -> None:
        """《A》延期至D施行, and 尚待批准 in brackets: that says it as well."""

        for aside in _ASIDE.findall(_NAME.sub("", _SPACE.sub("", evidence.quote))):
            self._apply(judge_aside(aside), self._changes(aside, []), evidence)

    def _judged(self, text: str, names: Sequence[Mention], evidence: Evidence) -> Verdict | None:
        found = self._changes(text, names)
        about = all(any(same(name, item.about) for item in found) for name in names)
        verdict = self._verdict(text, evidence) if found and about else None
        self.since.append(text)
        self._apply(verdict, found, evidence)
        return verdict

    def _changes(self, text: str, names: Sequence[Mention]) -> list[Statement]:
        """The changes a sentence is about: those of the policies it names, all, or the last."""

        start = 0 if names or covers_all(text) else self.latest
        found = filter(_is_a_change, self.statements[start:])
        return [x for x in found if not names or any(same(name, x.about) for name in names)]

    def _verdict(self, text: str, evidence: Evidence) -> Verdict | None:
        before = self.ctx.text[: evidence.start]
        verdict = judge(_NAME.sub("", text), self.since, before)
        if self._means_a_policy(text):  # 该方案尚待批准: the change or the policy itself
            return Verdict.UNCLEAR if verdict is Verdict.NOT_MADE else None
        return verdict

    def _apply(
        self, verdict: Verdict | None, found: Sequence[Statement], evidence: Evidence
    ) -> None:
        if verdict is Verdict.NOT_MADE:
            self.statements = [item for item in self.statements if item not in found]
            self.proposed.update((item.about, evidence) for item in found)
        elif verdict is Verdict.UNCLEAR:
            self.statements = [_unsure(x) if x in found else x for x in self.statements]

    def _means_a_policy(self, text: str) -> bool:
        """该方案 is the policy when that is what its name ends in."""

        ends = {name.title[-2:] for name in self.topic if name.title}
        return any(f"{this}{end}" in text for this in ("该", "此", "上述") for end in ends)

    def _weighed(
        self, sentence: Sentence, evidence: Evidence, said: list[Statement]
    ) -> list[Statement]:
        """What the sentences around it make of what a sentence says."""

        self._note_proposal(sentence, evidence)
        if sentence.carried and w.OTHER_RULES.search(sentence.shape):
            return []
        if not decides(sentence.shape):
            said = self._decided(sentence, said)
        if w.OTHERS_APART.search(sentence.shape):
            return [_unread(item) for item in said]
        if w.OTHERS_STAY.search(evidence.quote) and not (self.own or self.reports):
            if not said:  # it is about the sentence before
                self.statements[self.latest :] = map(_as_change, self.statements[self.latest :])
            return [_as_change(item) for item in said]
        said = [_as_change(item) if self._supplemented(item.about) else item for item in said]
        return [*said, *_parts_apart(sentence, said)]

    def _decided(self, sentence: Sentence, said: list[Statement]) -> list[Statement]:
        """现公开征求意见。新的施行日期为D: without what is said of a proposal."""

        if sentence.carried and any(map(self._only_proposed, self.topic)):
            return []
        if not self.consulting:
            return said
        return [item for item in said if not self._only_proposed(item.about)]

    def _note_proposal(self, sentence: Sentence, evidence: Evidence) -> None:
        """Keep what is proposed so far, and what of it was then approved."""

        shape = sentence.shape
        if not (sentence.planned or sentence.denied):
            self.consulting = self.consulting and not decides(shape)
            self.proposed.update(dict.fromkeys(sentence.asked_for, evidence))
            if w.CARRIED_OUT.search(shape) or w.GRANTED.search(shape):
                self.carried_out, self.proposed = {**self.carried_out, **self.proposed}, {}
            return
        self.proposed.update(dict.fromkeys(sentence.touched, evidence))
        if self.proposed and w.CONSULTS.search(shape) and not w.PAST.search(shape):
            self.consulting = True

    def _supplemented(self, name: Mention) -> bool:
        return any(same(name, other) for other in self.supplements)

    def _list_below(self, sentence: Sentence, said: Sequence[Statement]) -> None:
        """What a heading says holds for the policies on the lines below it, or in the annex."""

        shape = sentence.unit.shape
        heading = shape[-1] in "：:"
        together = heading and not (sentence.unit.mentions or sentence.planned)
        self.joint = sentence.evidence if together and w.TOGETHER.search(shape) else None
        self.members = []
        given = tuple(item for item in said if item.says is not Says.KEPT)
        self.pending = given if sentence.carried and (heading or sentence.lists) else ()
        if sentence.carried and _ANNEXED.search(shape):
            self.annexed = given

    def _member(self, unit: Unit, heading: Evidence) -> None:
        for mark in re.findall(M, unit.shape):
            self.members.append(unit.mention(mark))
            if len(self.members) > 1:
                pair = self.members[0], self.members[-1]
                self.links.append(Link(*pair, Tie.TOGETHER, heading))

    def _listed(self, unit: Unit, evidence: Evidence) -> Iterator[Statement]:
        for mark in re.findall(M, unit.shape):
            for item in self.pending:
                quotes = (*item.evidence, evidence)
                yield replace(item, about=unit.mention(mark), evidence=quotes)

    def _row(self, unit: Unit, evidence: Evidence) -> None:
        """ "《A》 D D" in a notice about commencements: the columns say which day is which."""

        self.rows.extend((unit.mention(mark), evidence) for mark in re.findall(M, unit.shape))
        days = [unit.day(mark) for mark in re.findall(D, unit.shape)]
        if not days:  # 一、《A》, and what is said about it on the next line
            self.topic = tuple(name for name in unit.mentions if not name.act)
        if len(days) != len(self.columns) or self.columns.count("new") != 1:
            return
        given = dict(zip(self.columns, days, strict=True))
        if (day := given["new"]) is not None:
            self.statements.extend(
                Statement(unit.mention(mark), Says.DAY, (evidence,), day, given.get("former"))
                for mark in re.findall(M, unit.shape)
            )

    def _from_rows(self) -> None:
        """A policy that a notice about commencements lists, and nothing more is read."""

        for name, evidence in self.rows:
            if not any(same(name, said.about) for said in self.statements):
                self.statements.append(Statement(name, Says.UNREAD, (evidence,)))

    def _from_doubts(self) -> None:
        for doubt in self.doubts:
            about = (said for said in self.statements if same(said.about, doubt.about))
            if all(said.plain for said in about):
                self.statements.append(doubt)

    def _only_proposed(self, name: Mention) -> bool:
        return any(same(name, other) for other in self.proposed)

    def _from_proposals(self) -> None:
        """拟推迟施行《A》, 市政府已同意: a change, if nothing says more about it."""

        for name, evidence in self.carried_out.items():
            if not any(same(name, said.about) and not said.plain for said in self.statements):
                self.statements.append(Statement(name, Says.MOVED, (evidence,)))

    def _from_title(self) -> None:
        """A title that announces a change which nothing in the text explains."""

        text, title = self.ctx.text, self.ctx.title
        for name in () if self.proposal else self.titled:
            about = [said for said in self.statements if same(name, said.about)]
            if any(not said.plain or said.says is Says.PART for said in about):
                continue
            if not about and self._only_proposed(name):
                continue
            start = max(0, text.find(title))
            stop = start + len(title) if title in text else min(len(text), 40)
            quote = self.ctx.span(start, stop)
            self.statements.append(Statement(name, Says.MOVED, (quote,)))


def _only_tied(item: Statement, links: Sequence[Link], unit: Unit) -> bool:
    """《A》自本办法施行之日起施行 ties 《A》 to a policy, and says no more about its day."""

    if (
        item.says not in {Says.OPEN, Says.UNREAD}
        or w.CHANGE.search(unit.shape)
        or w.LEFT_OPEN.search(unit.shape)
    ):
        return False
    return any(link.tie is Tie.FROM_DAY_OF and same(item.about, link.first) for link in links)


_ON_IT = re.compile(rf"(?:有关|相关|贯彻|落实|{w.TAKE})*(?:事项|事宜|问题|工作|情况)?的")


def _spoken_of(ctx: ExtractionContext) -> tuple[Mention, ...]:
    """关于《A》有关事项的通知: what a sentence that names no policy is about."""

    title = title_key(ctx.title)
    inner = title.find("《")
    if inner < 0 or is_issue_of(title, inner):
        return ()
    if on_another_matter(title) and not _ON_IT.match(title.rpartition("》")[2]):
        return ()
    names = tuple(title_unit(ctx, is_act).mentions)
    return names if len(names) == 1 and not names[0].act else ()


def _as_change(item: Statement) -> Statement:
    return replace(item, plain=False) if item.says is Says.DAY else item


def _parts_apart(sentence: Sentence, said: list[Statement]) -> list[Statement]:
    """除附件外, 《A》自D起施行: something is said of the annex as well."""

    clauses = sentence.shape.split("，")
    if not any(w.BUT_A_PART.match(x) or (w.PART.match(x) and re.search(D, x)) for x in clauses):
        return []
    return [replace(item, says=Says.PART, day=None) for item in said if item.day]


def _is_a_change(item: Statement) -> bool:
    return not item.plain and item.says not in {Says.KEPT, Says.CITED, Says.PART}


def _unsure(item: Statement) -> Statement:
    return replace(item, says=Says.UNREAD, day=None) if item.day is not None else item


def _unread(item: Statement) -> Statement:
    return replace(item, says=Says.UNREAD, day=None) if item.says is Says.DAY else item


def _supplemented(ctx: ExtractionContext) -> tuple[Mention, ...]:
    """The policies that a 补充通知 or 更正 adds to: a day in it is not the one known before."""

    around = re.sub(r"《[^《》]*》", "", title_key(ctx.title))
    if not w.SUPPLEMENT.search(around):
        return ()
    return tuple(name for name in title_unit(ctx, is_act).mentions if not name.act)


def _titled(ctx: ExtractionContext) -> tuple[bool, tuple[Mention, ...]]:
    """Whether the title is that of a notice about a commencement, and the policies whose
    commencement it says is changed."""

    title = title_key(ctx.title)
    inner = title.find("《")
    issue = inner >= 0 and is_issue_of(title, inner)
    if issue or not _NOTICE.search(title[-6:]):
        return False, ()
    unit = title_unit(ctx, is_act)
    changed = w.CHANGE.search(unit.shape)
    named = unit.mentions or re.search(rf"文件|{GENRE}", unit.shape)
    about = re.search(rf"{w.TAKE}|延期|推迟|暂缓" if named else w.TAKE, unit.shape)
    field = re.search(rf"恢复{w.TAKE}|{w.TAKE}(?:日期|时间|事项|事宜|问题)", unit.shape)
    if not about or not (changed or field) or on_another_matter(title):
        return False, ()
    if not changed or w.PART.search(unit.shape):
        return True, ()
    return True, tuple(name for name in unit.mentions if not name.act)


def _policy_of(ctx: ExtractionContext) -> str:
    """The policy whose text the document is, by its title; empty when it is about one."""

    title, subject = title_key(ctx.title), title_key(ctx.subject)
    inner = title.find(f"《{subject}》")
    if is_derived(title, subject):
        return ""
    return subject if title in {"", subject} or is_issue_of(title, max(inner, 0)) else ""


def _only_passes_on(ctx: ExtractionContext) -> bool:
    """关于转发《A》的通知 without the text of 《A》: what it says is about 《A》."""

    title, text = title_key(ctx.title), ctx.text
    passes_on = title.partition("《")[0].endswith("转发")
    return passes_on and _ITS_TEXT.search(text) is None


def _policies_named(units: Iterable[Unit]) -> tuple[Mention, ...]:
    names = (name for unit in units for name in unit.mentions if not name.act)
    return tuple(dict.fromkeys(names))


def _sets_own_day(unit: Unit) -> bool:
    return any(name.is_self for name in unit.mentions) and bool(_SETS_OWN_DAY.search(unit.shape))


def _signature(text: str, found: Sequence[Unit]) -> tuple[date | None, str]:
    """The day that stands alone below, or behind, the name of the issuing body.

    Without such a name, the only day that stands on a line of its own.
    """

    signed: list[tuple[date, str]] = []
    alone: set[date] = set()
    above = ""
    for unit in found:
        match = _SIGNATURE.fullmatch(unit.shape)
        day = unit.day(match.group("d")) if match else None
        if match is not None and day is not None:
            signer = match.group("body") or above
            if _SIGNER.search(signer):
                signed.append((day, signer))
            elif not match.group("body"):
                alone.add(day)
        above = text[unit.start : unit.end].strip()
    if signed:
        return signed[-1]
    return (alone.pop() if len(alone) == 1 else None), ""


# a day that a label or brackets in the header or below the signature name as that of the text
_ISSUED_LABEL = r"(?:成文|发文|签发|印发)(?:日期|时间)"
_SHOWN_LABEL = (
    r"(?:发布|公布|公开|发稿)(?:日期|时间)|(?<![^\s|])(?:日期(?=[：:])|时间(?=[^\n]*来源))"
)
_BRACKETED = re.compile(
    rf"^[^\S\n]*[（(]\s*(?P<d>{WRITTEN_DATE})(?:[^（）()\n]{{0,40}}(?:公布|发布|印发|通过))?\s*[）)][^\S\n]*$",
    re.M,
)
_LABELLED = [
    re.compile(rf"(?:{label})\s*[】\]]?\s*[：:]?\s*(?P<d>{WRITTEN_DATE})")
    for label in (_ISSUED_LABEL, _SHOWN_LABEL)
]


def labelled_day(text: str) -> date | None:
    """成文日期 D, 发布日期 D or D in brackets on a line of its own; None when several differ."""

    for pattern in (_LABELLED[0], _BRACKETED, _LABELLED[1]):
        days = {read_written_date(found["d"]) for found in pattern.finditer(text)}
        if days:
            first, last = days.pop()
            return first if not days and first == last else None
    return None


def _trimmed(text: str, unit: Unit) -> tuple[int, int]:
    raw = text[unit.start : unit.end]
    return unit.start + len(raw) - len(raw.lstrip()), unit.start + len(raw.rstrip())
