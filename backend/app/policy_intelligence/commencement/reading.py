"""What one document says about the day other policies, or its own, take effect.

A unit is read clause by clause. A clause says something about the commencement of a
policy only when the policy itself, or its 施行日期, is what the clause is about; the
date of an application, a training or a subsidy named after the policy is not. What is
about the commencement but cannot be read is kept as ``UNREAD`` and later prevents an
answer (contract 3.6): it is never dropped because no pattern fits it.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from dataclasses import replace
from datetime import date

from app.policy_intelligence.commencement import wording as w
from app.policy_intelligence.commencement.plain import D, M
from app.policy_intelligence.commencement.predicate import last
from app.policy_intelligence.commencement.sentence import Sentence, is_act, on_another_matter, same
from app.policy_intelligence.commencement.statements import Link, Reading, Says, Statement, Tie
from app.policy_intelligence.commencement.tokens import (
    GENRE,
    Mention,
    Unit,
    is_issue_of,
    title_key,
    title_unit,
    units,
)
from app.policy_intelligence.fact_extraction.context import ExtractionContext
from app.policy_intelligence.fact_extraction.patterns import _WRITTEN_DATE as WRITTEN_DATE
from app.policy_intelligence.fact_extraction.values import read_written_date
from app.policy_intelligence.models import Evidence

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


class _Reader:
    def __init__(self, ctx: ExtractionContext) -> None:
        self.ctx = ctx
        self.statements: list[Statement] = []
        self.doubts: list[Statement] = []  # sentences of which nothing was read
        self.links: list[Link] = []
        self.pending: tuple[Statement, ...] = ()  # "下列文件延期施行" awaiting its list
        self.notice, self.titled = _titled(ctx)
        self.topic = self.titled
        self.reports = any(w.REPORT_TITLE.search(text or "") for text in (ctx.title, ctx.kind))
        proposed = ctx.draft or (w.PLANNED.search(ctx.title) and not w.DECIDED.search(ctx.title))
        self.proposal = bool(proposed) and (self.notice or self.reports)
        self.own = "" if self.notice or self.reports else _policy_of(ctx)
        self.before: Statement | None = None  # the last one of the sentence before
        self.annexed: tuple[Statement, ...] = ()  # 附件所列文件, awaiting the annex
        self.joint: Evidence | None = None  # a list of 同步施行 and the policies below it
        self.members: list[Mention] = []
        self.columns: list[str] = []  # what the dates in the rows of a table are
        self.rows: list[tuple[Mention, Evidence]] = []  # policies on a line of their own

    def reading(self) -> Reading:
        found = units(self.ctx, is_act)
        for unit in found:
            if unit.shape and not (unit.heading or unit.question or self.proposal):
                self._unit(unit)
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
        self.links.extend(links)
        self.statements.extend(item for item in said if item.about.title or item.about.number)
        if w.FORMER_LINE.match(sentence.shape) is None:
            self.before = last(said)
        if not (said or links) and (doubt := sentence.doubt()) is not None:
            self.doubts.append(doubt)
        self._list_below(sentence, said)
        self.topic = sentence.named or self.topic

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

    def _from_title(self) -> None:
        """A title that announces a change which nothing in the text explains."""

        text, title = self.ctx.text, self.ctx.title
        for name in () if self.proposal else self.titled:
            if any(same(name, said.about) and not said.plain for said in self.statements):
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
    return subject if title in {"", subject} or is_issue_of(title, max(inner, 0)) else ""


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
