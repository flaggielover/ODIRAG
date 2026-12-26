"""What the clauses after the name of a policy say about its commencement."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import date

from app.policy_intelligence.commencement import wording as w
from app.policy_intelligence.commencement.plain import D
from app.policy_intelligence.commencement.statements import Says, Statement
from app.policy_intelligence.commencement.tokens import Mention, Unit
from app.policy_intelligence.models import Evidence

STOP = "\0"  # a clause after which the sentence speaks about something else
_DAY_NAMED = re.compile(w.FIELD)
_CHANGED = re.compile(rf"{w.MOVE}|{w.HALT}|延长|{D}")
_LOCAL = re.compile(r"[区县镇乡]|街道|试点|段$|流域")  # and not 临江市自D起施行《A》
_SAME_AS_BEFORE = re.compile(
    rf"{w.JOINT}|随之|相应|亦|也|(?:自|从|于|至)(?:该|同|此|上述|前述)(?:日|时间)"
)


@dataclass(slots=True)
class Subject:
    names: tuple[Mention, ...]
    before: str  # what stands before the names in their clause and concerns them
    clauses: list[str] = field(default_factory=list)
    ahead: list[str] = field(default_factory=list)  # the clauses before that one


@dataclass(slots=True)
class Predicate:
    """The clauses about one policy, read in order; every flag is only ever set."""

    unit: Unit
    evidence: Evidence
    carried: bool  # the sentence names no policy and goes on about the one before
    previous: Statement | None = None  # about the policy named before in the sentence
    days: list[date] = field(default_factory=list)
    former: date | None = None
    vague: bool = False  # a date without an exact day, or only a bound
    open: bool = False
    moved: bool = False
    stays: bool = False
    denies: bool = False
    original: bool = False
    unread: bool = False
    supposed: bool = False  # the clause before said 如有调整
    told: bool = False  # the day is another one, which the sentence does not give
    part: bool = False
    effect: bool = False
    only_part: bool = False  # a clause before named the provisions concerned
    articles: list[str] = field(default_factory=list)
    replaced: date | None = None  # in the text of an article, by ``put``
    put: date | None = None
    elsewhere: bool = False  # a clause before was about something else
    bound: bool = False  # and what follows can only be about that thing
    scoped: bool = False  # the sentence is only about some of what the policy covers
    asks_day: bool = False  # a clause before was only "《A》的施行日期"
    past: bool = False  # the clauses so far tell what was decided before
    taken_back: bool = False  # an earlier change no longer holds
    by: Mention | None = None  # 以《通知》为准
    known: str = ""  # 此前延期的, before the name: a change told of, not made here

    def read(self, subject: Subject) -> Statement | None:
        if w.TENTATIVE.search(subject.before):
            subject.clauses = _from_now(subject.clauses)
            self.moved = bool(subject.clauses)
            subject.before = "" if subject.clauses else subject.before
        if w.IF.match(subject.before) or w.TENTATIVE.search(subject.before):
            return None
        if w.PLAN_DROPPED.match("".join(subject.clauses[:1])):  # D施行《A》的安排取消
            subject.before = "取消"
        if w.WITHDRAWN.search(subject.before):  # 取消《A》D的施行安排
            self.moved = True
            subject.clauses[:1] = [""]
        told = w.PAST.search(subject.before) is not None
        self.past = told and subject.before[-1:] not in "的中内里"  # not 此前印发的《A》
        leading = w.BEFORE_NAME.search(subject.before)
        verb = leading.group("verb") if leading else ""
        if w.CHANGED_BEFORE.search(subject.before):
            verb, leading, self.known = "", None, subject.before
        if given_up := w.FORMER_AHEAD.search(subject.before):
            verb, leading, self.former = "", None, self.unit.day(given_up["d"])
        if leading and w.AREA.fullmatch(subject.before[: leading.start()]):
            self.open = True  # 各县推迟施行《A》
        if w.TIMED.search(subject.before) and w.TIMING.match("".join(subject.clauses[:1])):
            self.elsewhere, subject.clauses[:1] = True, []
        self._before(subject)
        return self._clauses(subject.clauses, verb)

    def _clauses(self, clauses: list[str], verb: str) -> Statement | None:
        for index, clause in enumerate(clauses):
            if clause == STOP:
                break
            self._clause(clause, verb if index == 0 else "")
        return self._result()

    def _before(self, subject: Subject) -> None:
        """自D起施行《A》; 自D起, 《A》施行; 除青山区外, 《A》…"""

        rest = "".join(subject.clauses[:1])
        for text in (*subject.ahead[-1:], subject.before):
            found = w.DAY_BEFORE.search(text)
            if found and not (text in subject.ahead and changes(text[: found.start()])):
                self._day_ahead(found, text[: found.start()], subject.before, rest)
        self.moved = self.moved or any(
            w.MISTAKE.search(text) or w.CORRECTS.match(text) or _approved(text)
            for text in subject.ahead
        )
        scoped = any(
            w.SCOPE.match(text) and not (re.search(D, text) or w.BUT_A_PART.match(text))
            for text in subject.ahead
        )
        self.scoped = scoped and not subject.before.startswith(("现", "决定"))

    def _day_ahead(self, day: re.Match[str], left: str, before: str, rest: str) -> None:
        if w.AREA.fullmatch(w.WHOLE_AREA.sub("", left)):
            self.open = self.open or _LOCAL.search(left) is not None
        if w.TAKES.search(day.group() + before + rest) is None:
            return
        if w.PART.match(rest) and not w.OWN_CLAUSE.match(rest):
            return  # 自D起, 《A》第三条施行
        if w.NOT_THEN.match(rest):  # D《A》暂不施行
            self.former, self.moved = self.unit.day(re.findall(D, day.group())[0]), True
        elif not re.search(D, rest):
            self._read(day.group(), touches=True)

    # --- one clause ------------------------------------------------------------- #
    def _clause(self, clause: str, verb: str) -> None:
        whole = verb + clause
        if self._set_aside(clause):
            return
        self._turn(clause)
        if w.REST_OF_AREA.match(clause) and not self.only_part:
            self.open = True  # 城区自D起施行, 其他区自D起施行
            return
        kind = self._kind(clause, verb)
        touches = _touches(whole)
        if self.asks_day and w.ELSEWHERE.match(clause) and not w.BY_THIS.search(clause):
            self.unread = True
        elif kind == "part" or self.only_part:
            self._part_of_it(whole, touches, named=kind == "part")
        elif w.AS_CHANGED.match(whole) and not w.LEFT_OPEN.search(whole):
            self.told = True
        elif kind in {"other", "reason"}:
            self.elsewhere = self.elsewhere or kind == "other"
            self.bound = self.bound or w.THING_NAMED.match(clause) is not None
        elif not self._goes_on_elsewhere(whole, kind):
            self._of_the_whole(whole, kind, touches)

    def _set_aside(self, clause: str) -> bool:
        """What gives no day itself: an earlier change taken back, the end of 如有调整."""

        if w.TAKEN_BACK.search(clause):
            self.taken_back = True
            return True
        if w.CORRECTS.match(clause):
            if self.past and self.days:  # 此前误为D, 现予更正
                self.former, self.past = self.days[-1], False
                self.days.clear()
            self.moved = True
            return True
        if w.UNREADY.match(clause):
            self.moved = True
            return True
        if w.ANNOUNCES.match(clause):
            return True
        supposed, self.supposed = self.supposed, False
        return supposed and not re.search(D, clause)

    def _turn(self, clause: str) -> None:
        """此前已延期至D, 现再延期至D: the first day is history once the second is given."""

        if self.days and w.NOW.match(clause) and (self.past or self.moved or changes(clause)):
            self.former, self.moved = self.days[-1], True
            self.days.clear()
            self.past = False
        self.past = self.past and w.NOW.match(clause) is None
        self.past = self.past or (not self.days and w.PAST.match(clause) is not None)

    def _goes_on_elsewhere(self, clause: str, kind: str) -> bool:
        """Whether the clause goes on about another thing that a clause before named."""

        returns = kind == "self" and w.TAKES.search(clause) is not None
        return self.bound or (self.elsewhere and not returns)

    def _of_the_whole(self, clause: str, kind: str, touches: bool) -> None:
        if kind == "area":
            self.open = self.open or touches
        elif not self._hedged(clause, touches):
            self._about_it(clause, touches, sure=kind == "self")

    def _part_of_it(self, clause: str, touches: bool, *, named: bool) -> None:
        """Which articles, and the day put in place of another in their text."""

        self.articles.extend(w.ARTICLE.findall(clause))
        between = re.split(D, clause)[1:-1]
        if len(between) == 1 and w.CHANGED_TO.search(between[0]):
            self.replaced, self.put = (self.unit.day(mark) for mark in re.findall(D, clause))
        elif len(between) == 0 and _DAY_SET.search(clause):  # 第二十条施行日期修改为D
            self.put = self.unit.day(re.findall(D, clause)[0])
        if (
            touches
            and not (named or self.part)
            and _DAY_NAMED.match(clause)
            and re.search(D, clause)
        ):
            self.unread = True  # 附件作了修订, 施行日期推迟至D: of the annex or of the whole
        self.part = self.part or touches or w.GRACE.search(clause) is not None
        self.only_part = True

    def _about_it(self, clause: str, touches: bool, *, sure: bool) -> None:
        if sure:
            self._read(clause, touches or self.asks_day)
            self.asks_day = self.asks_day or _DAY_NAMED.search(clause) is not None
            return
        self.unread = self.unread or self._stirs(clause, touches)
        self.elsewhere = self.elsewhere or not w.TAKES.search(clause)

    def _hedged(self, clause: str, touches: bool) -> bool:
        """A clause that only expects, permits or supposes a change."""

        dated = re.search(D, clause) is not None
        if w.IN_PRINCIPLE.search(clause):
            self.unread = self.unread or touches
            return True
        if w.TENTATIVE.search(clause):
            settled = bool(self.days) and not touches  # 推迟至D施行, 拟于8月培训
            self.open = self.open or (self.moved and dated and not settled)
            return True
        if w.IN_CASE.search(clause):
            self.supposed = True
            return True
        if w.IF.match(clause) or w.PERMITTED.search(clause):
            self.unread = self.unread or (dated and touches)
            return True
        return False

    def _kind(self, clause: str, verb: str) -> str:
        """What the clause is about; a verb before the name makes it about the policy."""

        if verb and w.PART.match(clause) and not w.OWN_CLAUSE.match(clause):
            return "part"  # 暂缓施行《A》第九条
        if self._names_the_day(clause):
            return "self"
        if verb:
            return "other" if clause and concerns(clause) == "other" else "self"
        if w.DAY_DROPPED.search(clause):
            return "self"
        if w.ENDING.search(clause) and not re.search(w.MOVE, clause):
            return "other"
        return concerns(clause)

    def _names_the_day(self, clause: str) -> bool:
        """现将该日期调整为D, or 时间为D, where only the day of the policy can be meant."""

        told = (self.carried and self.previous is not None) or self.former is not None
        if told and w.THAT_DAY.match(clause):
            return True
        if self.asks_day and w.BY_THIS.search(clause):
            return True
        before = self.previous.says if self.carried and self.previous is not None else None
        stated = (self.moved or before is Says.MOVED) and not self.days and not self.elsewhere
        self.asks_day = self.asks_day or (stated and w.ITS_DAY.match(clause) is not None)
        return stated and w.ITS_DAY.match(clause) is not None

    def _stirs(self, clause: str, touches: bool) -> bool:
        if (self.carried or self.days) and not w.TAKES.search(clause):
            return False  # 原定过渡安排同步顺延
        if self.stays and not self.moved:
            return False  # 《A》如期施行, 计量收费推迟至D起执行
        stirs = w.STIR.search(clause) or w.AFTER_EVENT.search(clause)
        return touches and stirs is not None

    def _read(self, clause: str, touches: bool) -> None:
        clause = w.OWN_CLAUSE.sub("", clause)
        self.effect = self.effect or bool(w.TAKES.search(clause))
        body = self._kept(clause)
        moved = bool(
            changes(body)
            or any(said.search(body) for said in _MOVES)
            or (self.asks_day and w.CHANGE.search(body))
        )
        self.open = self.open or w.IN_STEPS.search(body) is not None
        self._dates(body, touches, moved)
        self.moved = self.moved or moved
        if re.search(D, body) and not w.DAY_DROPPED.search(body):
            self.open = self.open or w.LEFT_OPEN.search(body) is not None
        else:
            self._without_day(body, touches, moved)

    def _kept(self, clause: str) -> str:
        """Notes that the day stays; returns the clause without what is denied."""

        refused = w.NOT_MOVED.search(clause)
        body = clause
        if refused:  # 并未推迟至D施行: the day is denied with the change
            body = clause[: refused.start()] + w.TO_A_DAY.sub("", clause[refused.end() :])
        self.stays = self.stays or w.UNMOVED_BY.search(body) is not None
        body = w.UNMOVED_BY.sub("", body)
        stays = w.STAYS.search(body) is not None and not w.NOT_IN_TIME.search(body)
        self.stays = self.stays or stays or refused is not None
        self.denies = self.denies or stays or bool(refused and "再" not in refused.group())
        in_time = not (w.NOT_IN_TIME.search(body) or w.DAY_DROPPED.search(body))
        self.original = self.original or (in_time and w.AS_FIRST_SET.search(body) is not None)
        return body

    def _without_day(self, body: str, touches: bool, moved: bool) -> None:
        if w.LEFT_OPEN.search(body):
            self.open = True
            if another := w.BY_ANOTHER.search(body):
                self.by = self.unit.mention(another[1])
        elif w.AFTER_EVENT.search(body):
            self.open = self.open or not self.carried
        elif _SAME_AS_BEFORE.search(body) and self._with_the_one_before(body):
            self._as_before()
        elif touches and not (moved or self.stays or self.original):
            self.unread = self.unread or w.STIR.search(body) is not None

    def _with_the_one_before(self, body: str) -> bool:
        """《A》同步延期; or 《A》同步施行 behind a policy that was given another day."""

        changed = self.previous is not None and not self.previous.plain
        joint = changed and w.TAKES.search(body) and not w.NOT_TOGETHER.search(body)
        return w.CHANGE.search(body) is not None or bool(joint)

    def _as_before(self) -> None:
        """《A》同步延期: the day given to the policy named before it."""

        if self.previous is not None and self.previous.day is not None and not self.days:
            self.days.append(self.previous.day)
            self.moved = True

    # --- dates --------------------------------------------------------------------- #
    def _dates(self, clause: str, touches: bool, moved: bool) -> None:
        marks = list(re.finditer(D, clause))
        for index, mark in enumerate(marks):
            left, right = clause[: mark.start()], clause[mark.end() :]
            following = marks[index + 1].start() if index + 1 < len(marks) else mark.end()
            replaced = w.CHANGED_TO.search(clause[mark.end() : following]) is not None
            replaced = replaced or right.startswith("的基础上") or w.PHRASE.match(right) is not None
            mistaken = w.MISTAKEN.match(right) is not None
            self.moved, replaced = self.moved or mistaken, replaced or mistaken
            event = w.EVENT_DATE.match(right.split("，")[0]) is not None
            event = event or w.SPAN.match(right) is not None
            if not event and (moved or not w.ENDS_ON.search(left)):
                self._date(self.unit.day(mark.group()), left, right, replaced, touches)

    def _date(self, day: date | None, left: str, right: str, replaced: bool, touches: bool) -> None:
        as_planned = w.AS_PLANNED.search(left) is not None
        dropped = w.DROPPED.search(left) or w.NOT_ON.match(right)
        self.original = self.original or (as_planned and dropped is None)
        if dropped or replaced or (not as_planned and _is_former(left, right)):
            self.former = day
            self.moved = self.moved or dropped is not None
        else:
            self._new_date(day, left, right, touches)

    def _new_date(self, day: date | None, left: str, right: str, touches: bool) -> None:
        if w.one_of_several(left, right):
            self.open = self.open or touches
        elif day is None or w.BOUND.match(right):
            self.vague = self.vague or touches
        elif touches or w.TOWARDS.search(left):
            self.unread = self.unread or not touches
            self.days.append(day)

    # --- the result ------------------------------------------------------------------ #
    def _result(self) -> Statement | None:
        plain = not (self._turned() or self.original or self.former)
        found = Statement(
            Mention(""), Says.UNREAD, (self.evidence,), former=self.former, plain=plain
        )
        found = replace(found, again=w.AGAIN.search(self.unit.shape) is not None)
        days = set(self.days)
        if self.unread or len(days) > 1:
            return found
        if self.open or (self.vague and not days) or (self.scoped and (days or self.moved)):
            return replace(found, says=Says.OPEN, by=self.by)
        if days:
            given = Says.REPORTED if self.past and self.moved else Says.DAY
            return replace(found, says=given, day=days.pop(), bare=not self.effect)
        return self._undated(found)

    def _turned(self) -> bool:
        compared = w.COMPARED.search(self.unit.shape) is not None
        return self.moved or self.stays or self.taken_back or compared

    def _undated(self, found: Statement) -> Statement | None:
        says = self._without_days()
        if says is Says.PART:
            named = tuple(self.articles)
            return replace(found, says=says, day=self.put, former=self.replaced, articles=named)
        if says is None:
            return None
        return replace(found, says=says, denies=self.denies, withdraws=self.taken_back)

    def _without_days(self) -> Says | None:
        if self.original:
            return Says.ORIGINAL
        if self.taken_back:
            return Says.ORIGINAL if self.stays else Says.MOVED
        if self.stays and not self.moved:
            return Says.REPORTED if self.known else Says.KEPT
        if self.told:
            return Says.REPORTED
        if self.moved:
            told = w.ALREADY.search(self.unit.shape.replace(self.known, "", 1))
            return Says.REPORTED if told else Says.MOVED
        return Says.PART if self.part else Says.REPORTED if self.known else None


_MOVES = (
    w.NOT_YET,
    w.DAY_DROPPED,
    w.NOT_IN_TIME,
    w.RESTORED,
    w.BY_THIS,
    w.MISTAKE,
    w.SHOULD_BE,
)


_DAY_SET = re.compile(rf"条的?{w.FIELD}(?:{w.MOVE})[为至到]*{D}")


def _approved(clause: str) -> bool:
    """审议通过了延期建议, 《A》自D起施行."""

    return w.APPROVED.search(clause) is not None and changes(clause)


def _from_now(clauses: list[str]) -> list[str]:
    """What is decided after 此前拟推迟《A》: 现确定自D起施行."""

    at = next((i for i, clause in enumerate(clauses) if w.FROM_NOW.match(clause)), len(clauses))
    return clauses[at:]


def _touches(clause: str) -> bool:
    """Whether a clause speaks of taking effect or of a change at all."""

    return bool(w.TAKES.search(clause) or changes(clause) or w.LEFT_OPEN.search(clause))


def changes(clause: str) -> bool:
    """Whether the day changes; 作如下修改 alone is about the text of the policy."""

    if w.OF_TIME.search(clause):
        return w.CHANGE.search(clause) is not None
    return w.CHANGE.search(w.REVISES.sub("", clause)) is not None


def _is_former(left: str, right: str) -> bool:
    """Whether a date is the one given up: 原定于D, 由D改为."""

    return bool(
        w.FORMER.search(left)
        or (w.FROM.search(left) and not w.FROM_ON.match(right))
        or re.search(rf"{w.FIELD}[由从]$", left)
    )


def concerns(clause: str) -> str:
    """self (the policy), part, area, reason, other (recognised as such) or unknown."""

    clause = w.OWN_CLAUSE.sub("", clause)
    first = w.CUE.search(clause)
    lead = clause[: first.start()] if first else clause
    if _is_part(lead, clause):
        return "part"
    lead = without_adverbs(w.WHOLE_AREA.sub("", lead))
    lead = w.CAUSE.sub("", lead)
    if lead.startswith("的"):  # 《A》的…: the thing named after it, if any
        return "other" if without_adverbs(lead[1:]) else "self"
    if not lead:
        return "self" if first is None else _moved_thing(clause, first)
    if w.AREA.fullmatch(lead):
        return "area"
    if first is None:
        return "reason" if w.REASON.match(clause) else "other"
    # 缴费时间: that of something else
    named = first.group() in {"日期", "时间"} and not w.TAKES.search(clause)
    named = named or clause[first.end() :].startswith(("日期", "时间"))  # 表格更新时间
    # 《A》…的施行日期推迟至D is unknown when nothing else is named that it could be of
    ours = lead.endswith("的") and not _is_thing(lead[:-1]) and changes(clause)
    return _lead_kind(lead, named) if not ours else "unknown"


def _is_part(lead: str, clause: str) -> bool:
    return bool(w.PART.search(lead) or w.PART_NAMED.match(clause))


def _lead_kind(lead: str, named: bool) -> str:
    return "other" if named or "的" in lead or _is_thing(lead) else "unknown"


def _is_thing(lead: str) -> bool:
    return any(w.THING.search(text) for text in (lead, w.EXTENDED.sub("", lead, count=1)))


def _moved_thing(clause: str, first: re.Match[str]) -> str:
    """施行前的过渡政策延长至D: what is changed stands between 施行 and the change."""

    change = _CHANGED.search(clause, first.end())
    behind = clause[first.end() :]
    kept = w.LEFT_OPEN.search(behind) or w.NOT_YET.search(behind)
    if change is None and w.WHILE.match(behind) and not kept:
        return "other"
    if change is None or not w.TAKES.fullmatch(first.group()):
        return "self"
    named = re.match(r"([^，]{1,10}?)(?:至|到)", clause[change.end() :])
    if named and not w.TAKES.search(named[1]) and w.THING.search(named[1]):
        return "other"  # 施行前推迟检查至D
    between = clause[first.end() : change.start()]
    if w.WORK.match(between):
        return "self"
    return "other" if w.THING.search(between) or re.search(r"[前后的]", between) else "self"


def without_adverbs(lead: str) -> str:
    while found := w.ADVERB.match(lead):
        lead = lead[found.end() :]
    return lead


def last(found: Sequence[Statement]) -> Statement | None:
    return found[-1] if found else None
