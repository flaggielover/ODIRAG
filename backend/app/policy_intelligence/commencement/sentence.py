"""One sentence: which policies it speaks about, what it says, and how it ties them."""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from dataclasses import replace
from datetime import date

from app.policy_intelligence.commencement import wording as w
from app.policy_intelligence.commencement.plain import D, M
from app.policy_intelligence.commencement.predicate import (
    STOP,
    Predicate,
    Subject,
    changes,
    concerns,
    last,
)
from app.policy_intelligence.commencement.statements import Link, Says, Statement, Tie
from app.policy_intelligence.commencement.tokens import ACT_GENRE, GENRE, Mention, Unit, title_key
from app.policy_intelligence.commencement.verdict import Verdict, as_before, judge
from app.policy_intelligence.models import Evidence

_ACT = re.compile(rf"{ACT_GENRE}$")
_CLAUSES = re.compile("[，：]")
_WIDE = str.maketrans(",:;", "，：；")
_OWN_VERB = re.compile(rf"{w.MOVE}|{w.HALT}|{D}|{w.FIELD}")
_WITH = re.compile(r"(?:在|随|随同|与|和|同|自|从|待|于|及其?)$")
_LABEL = re.compile(r"(?:表|说明|情况|事项|通知|附件)[：:]?$")
_ITEM = re.compile(r"^(?:[一二三四五六七八九十]+、|\d+[.．、](?!\d))")
# "延期至D起施行的文件" above its list
_LIST_TITLE = re.compile(
    rf"(?P<said>[^，{M[1:-1]}]*{w.TAKE})的(?:文件|制度|{GENRE})(?:名单|目录|清单)?：?"
)
# "第十条修改为: 本办法自D起施行": the text of the policy as it reads from now on
_REWORDED = re.compile(
    rf"(?:(?:修改|调整|变更|更改|改)为：?|作出?了?(?:如下|以下)(?:修改|调整|变更|更正)："
    rf"|(?:修改|调整|变更|更正)如下：)(?:第?[一二三四五六七八九十\d]+[条、.．])?(?={M})"
)
# 施行日期D调整为D, D修改为D
_AMENDED = re.compile(
    r"(?:[作做]出?了?(?:如下|以下)?(?:修改|调整|变更|更正)[，：]?[将把]?)?"
    rf"(?:原)?(?:{w.FIELD}|(?:{w.MOVE}[至到为]?)?{D}).*(?:{w.MOVE}|{w.HALT}|{D}|不再|取消|作废|另行|待定)"
)
# 原定D施行的《A》: the day only tells which policy is meant
_KNOWN_BY = re.compile(rf"{D}起?[^，{D[1:-1]}]{{0,8}}的(?={M})")
# 将D修改为D, and nothing said of what the first one is
_PUT = re.compile(
    rf"(?:^|，|：|{M}(?=中))(?:[将把由从原自中的]|其中)*{D}(?:{w.MOVE})(?:[为至到成]|自)*{D}"
    r"(?:，(?:现予以?|特此)[^，]{2,4})?[，。；]?$"
)
_ENDS_IN_NAME = re.compile(rf"{M}(?:须|应)?$")
_LISTED = re.compile(rf"：(?={M}(?:[、，]?(?:和|与|及)?{M})*$)")


class Sentence:
    def __init__(
        self,
        unit: Unit,
        evidence: Evidence,
        topic: tuple[Mention, ...],
        own: str,
        reports: bool,
        before: Statement | None = None,
    ) -> None:
        self.before = before  # the last statement of the sentence before
        self.basis: tuple[Mention, ...] = ()
        self.unit = unit
        self.shape = joined(unit.shape)
        self.evidence = evidence
        self.topic = topic
        self.own = own  # the policy whose text this is
        self.judged = judge("，".join(self._remarks()))  # …, 会议未形成决议
        self.planned = self._is_planned()
        self.denied = w.DENIED.search(self.shape) is not None
        self.hearsay = reports or w.HEARSAY.search(self.shape) is not None
        self.acts: list[Statement] = []
        self.excepted: list[Mention] = []
        self.carried = False
        self.lists = False  # a heading of the lines below
        self.subjects = self._list_ahead() or self._reworded(topic) or self._subjects(topic)
        if w.CHANGED_AHEAD.search(self.shape):
            names = [name for name in unit.mentions if not name.act]
            self.acts.extend(Statement(name, Says.REPORTED, (evidence,)) for name in names)
        named = (name for item in self.subjects for name in item.names if not self.carried)
        self.named = tuple(name for name in dict.fromkeys(named) if not name.act)

    def _is_planned(self) -> bool:
        if self.judged is Verdict.NOT_MADE:
            return True
        put_forward = self.judged is not Verdict.MADE and w.put_forward(self.shape)
        return put_forward or _planned(self.shape) or self._quotes_a_draft()

    def _quotes_a_draft(self) -> bool:
        """《征求意见稿》提出, 《A》推迟至D施行."""

        drafts = any(w.DRAFT.search(name.title) for name in self.unit.mentions)
        noted = w.NOTED_AS_DRAFT.search(self.evidence.quote) is not None
        return noted or (drafts and not decides(self.shape))

    @property
    def asked_for(self) -> list[Mention]:
        """《关于推迟施行〈A〉的请示》收悉: the policies that a request is about."""

        asked = [x.title for x in self.unit.mentions if w.ASKED_FOR.search(x.title)]
        return [name for title in asked for name in policies_in(title)]

    @property
    def touched(self) -> list[Mention]:
        """The policies whose commencement it, or a notice that it names, is to change."""

        titles = [name.title for name in self.unit.mentions if name.act]
        found = [name for title in titles for name in policies_in(title)]
        if w.CHANGE.search(self.shape):
            found += [name for name in self.unit.mentions if not name.act] or self.topic
        return found

    def _mentions(self, shape: str) -> tuple[Mention, ...]:
        return tuple(self.unit.mention(mark) for mark in re.findall(M, shape))

    # --- who the sentence is about -------------------------------------------- #
    def _list_ahead(self) -> list[Subject]:
        """下列文件延期施行, with the list behind the colon or on the lines below."""

        if titled := _LIST_TITLE.fullmatch(self.shape):
            self.carried = self.lists = True
            return [Subject((Mention(""),), "", [titled.group("said")])]
        if not w.LIST_AHEAD.search(self.shape):
            return []
        head, _, names = _LISTED.sub(STOP, self.shape).partition(STOP)
        if re.search(M, head):
            return []
        self.carried = not names
        clauses = [item for item in _CLAUSES.split(w.LIST_AHEAD.sub("", head)) if item]
        return [Subject(self._mentions(names) or (Mention(""),), "", clauses)]

    def _reworded(self, topic: tuple[Mention, ...]) -> list[Subject]:
        """第十条修改为"本办法自D起施行": the policy is the one named before."""

        found = _REWORDED.search(self.shape)
        if found is None:
            return []
        own = self.unit.mention(self.shape[found.end()])
        if not own.is_self:
            return []
        clauses = _CLAUSES.split(self.shape[found.end() + 1 :])
        ahead = [name for name in self._mentions(self.shape[: found.start()]) if not name.act]
        behind = self._mentions(self.shape[found.end() + 1 :])  # …, 涉及文件为《A》
        named = [name for name in ahead if not name.is_self] or [
            name for name in behind if not (name.act or name.is_self)
        ]
        names = tuple(named or ahead) or topic or (replace(own, is_self=False),)
        return [Subject(names, "", [f"调整为{clauses[0]}", *clauses[1:]])]

    def _subjects(self, topic: tuple[Mention, ...]) -> list[Subject]:
        found: list[Subject] = []
        ahead: list[str] = []  # the clauses before the first name
        for clause in _CLAUSES.split(self.shape):
            opened = self._named_in(clause)
            if opened and not found:
                opened[0].ahead = ahead
            found.extend(opened)
            if not found:
                ahead.append(clause)
            if not opened:
                self._continue(found, clause, topic)
        return found

    def _named_in(self, clause: str) -> list[Subject]:
        opened: list[Subject] = []
        groups = list(w.GROUP.finditer(clause))
        at = 0
        for index, group in enumerate(groups):
            left, right = clause[at : group.start()], clause[group.end() :]
            predicate = clause[group.end() : _end(clause, groups[index:])]
            at = group.end()
            names = self._mentions(group.group())
            behind = predicate + self.shape.partition(clause)[2]
            amended = self._amends(names, left, behind)
            if self._set_apart(names, left, right) and not amended:
                self._stirred(names, left, right, behind)
                continue
            if names[0].act or not names[0].title:
                predicate = _about_the_act(predicate)
            if not opened or _own_predicate(left, predicate):
                opened.append(Subject(names, left, [predicate]))
        return opened

    def _set_apart(self, names: tuple[Mention, ...], left: str, right: str) -> bool:
        """Names that are not what the clause is about: a basis, an exception, a notice."""

        self._withdrawn(names, left, right)
        acts = [name for name in names if name.act]
        for name in acts:
            self._act(name, left, right)
        if acts or self._change_withdrawn(names, left):
            return True
        if _excepted(left, right):
            self.excepted.extend(names)
            return True
        if w.WITHDRAWN.search(left):
            if re.match(rf"的?(?:{w.MOVE}|{w.HALT})", right):  # 撤销《A》推迟施行的决定
                quote = (self.evidence,)
                self.acts.extend(Statement(x, Says.MOVED, quote, withdraws=True) for x in names)
                return False
            return re.match(w.DAY_SET, right) is None
        if not w.BASIS.search(left) or w.BEFORE_NAME.search(left):
            return False
        self.basis = names
        if w.CHANGED_BASIS.match(right):
            self.acts.extend(Statement(name, Says.REPORTED, (self.evidence,)) for name in names)
        return True

    def _change_withdrawn(self, names: tuple[Mention, ...], left: str) -> bool:
        """取消推迟施行《A》的决定."""

        if w.CHANGE_WITHDRAWN.search(left) is None:
            return False
        quote = (self.evidence,)
        self.acts.extend(Statement(name, Says.MOVED, quote, withdraws=True) for name in names)
        return True

    def _amends(self, names: tuple[Mention, ...], left: str, predicate: str) -> bool:
        """《关于延期施行〈A〉的通知》确定的施行日期改为D: said of what the notice is about."""

        said = w.OF_THE_ACT.sub("", predicate)
        if not all(name.act for name in names) or w.WITHDRAWS.match(predicate):
            return False
        if w.WITHDRAWN.search(left) or (w.BASIS.search(left) and not w.BEFORE_NAME.search(left)):
            return False
        return bool(w.BEFORE_NAME.search(left) or _AMENDED.match(said))

    def _continue(self, found: list[Subject], clause: str, topic: tuple[Mention, ...]) -> None:
        """A clause without a name goes on about the policy named before it."""

        if re.search(M, clause):
            return
        if not clause or _leaves(clause):
            if found:
                found[-1].clauses.append(STOP)
        elif found:
            clauses = found[-1].clauses
            if STOP in clauses and w.RESUMES.match(clause):
                del clauses[clauses.index(STOP) :]
            clauses.append(clause)
        elif self.basis and w.ITS.search(clause):  # 为保证《A》施行, 将其施行日期推迟
            found.append(Subject(self.basis, "", [clause.replace("其", "", 1)]))
        elif topic and not self.unit.mentions:
            self.carried = True
            found.append(Subject(topic, "", [clause]))

    def _withdrawn(self, names: tuple[Mention, ...], left: str, right: str) -> None:
        """A document that is withdrawn; it may be a notice that changed a commencement."""

        if w.WITHDRAWN.search(left) or w.WITHDRAWS.match(right):
            evidence = (self.evidence,)
            self.acts.extend(
                Statement(
                    replace(name, act=not maybe),
                    Says.MOVED,
                    evidence,
                    withdraws=True,
                    if_notice=maybe,
                )
                for name in names
                for maybe in (bool(name.title) and not name.act,)
            )

    def _act(self, name: Mention, left: str, right: str) -> None:
        """《关于延期施行〈A〉的通知》: what is said about it, for every policy in its title."""

        withdrawn = bool(w.WITHDRAWN.search(left) or w.WITHDRAWS.match(right))
        says, act = (Says.MOVED, "") if withdrawn else (Says.CITED, name.title)
        self.acts.extend(
            Statement(about, says, (self.evidence,), act=act, withdraws=withdrawn)
            for about in policies_in(name.title)
        )

    def _stirred(self, names: tuple[Mention, ...], left: str, right: str, behind: str) -> None:
        """《关于延期施行〈A〉的通知》暂缓施行: the notice itself; what that means is not said."""

        taken_back = w.WITHDRAWS.match(right)
        right, named, _ = right.partition(next(iter(re.findall(M, right)), STOP))
        if named and w.BEFORE_NAME.search(right):
            return  # 《关于…的通知》要求暂缓施行《A》
        if _says_the_day(names, self._mentions(behind), behind):
            return  # 《关于…〈A〉的通知》规定的期限延长, 《A》自D起施行
        said = _about_the_act(right)
        turned = (
            (changes(said) and concerns(said) not in {"other", "part"})
            or w.NOT_YET.search(said)
            or w.NOT_IN_TIME.search(said)
            or (w.DAY_DROPPED.search(behind) and not re.search(M, behind))
        )
        told = w.BASIS.search(left) or w.WITHDRAWN.search(left) or taken_back
        if turned and not told:
            quote = (self.evidence,)
            self.acts.extend(Statement(x, Says.UNREAD, quote) for x in names if x.act)

    # --- what it says ----------------------------------------------------------- #
    def statements(self) -> list[Statement]:
        if self.planned or w.DENIED.search(self.shape):
            return self._unexplained([], []) if w.IN_DOUBT.search(self.shape) else []
        withdrawn = self._withdraws_change()
        found = [
            replace(
                self._weighed(item),
                plain=item.plain and not withdrawn,
                withdraws=item.withdraws or withdrawn,
                now=w.DECIDES_NOW.search(self.shape) is not None,
                unaffected=w.UNAFFECTED.search(self.shape) is not None,
            )
            for item in map(self._as_spoken_of, self._predicates())
            if not self._of_its_own(item)
        ]
        found.extend(Statement(name, Says.KEPT, (self.evidence,)) for name in self.excepted)
        decided = {item.about.title for item in found if item.says in {Says.DAY, Says.ORIGINAL}}
        acts = [item for item in self.acts if item.about.title not in decided]
        return [*found, *acts, *self._unexplained(found, acts)]

    def _remarks(self) -> list[str]:
        """The clauses behind the last one that names a policy or a day."""

        clauses = _CLAUSES.split(self.shape)
        stated = [i for i, x in enumerate(clauses) if re.search(f"{M}|{D}", x)]
        if not stated or w.CHANGE.search(self.shape) is None:
            return []
        return [x for x in clauses[stated[-1] + 1 :] if not as_before(x)]

    def _behind(self) -> list[str]:
        """The clauses behind the one that gives a new day."""

        clauses = _CLAUSES.split(self.shape)
        stated = next((i for i, x in enumerate(clauses) if w.ON_A_DAY.search(x)), len(clauses))
        return clauses[stated + 1 :]

    def _taken_up(self) -> bool:
        """延期至D施行, 此为…: what is said of the change is not that it is decided."""

        clauses, behind = _CLAUSES.split(self.shape), self._behind()
        return (
            any(w.REFERS_BACK.match(x) and not w.SETTLED.search(x) for x in clauses[1:])
            or any(map(_qualifies, behind[:1]))
            or not all(map(w.harmless, behind))
        )

    def _as_spoken_of(self, item: Statement) -> Statement:
        """推迟至D施行一事正在走程序: spoken of, and whether it was decided is not said."""

        if item.says not in {Says.DAY, Says.ORIGINAL}:
            return item
        if self.judged is Verdict.UNCLEAR or any(map(w.WAITS_FOR.match, self._behind()[:1])):
            return self._in_doubt(item)
        taken_up = self.judged is not Verdict.MADE and self._taken_up()
        goes_on = taken_up or any(
            self.unit.day(found["day"]) == item.day and w.ENDS_THERE.match(found["rest"]) is None
            for found in w.ON_A_DAY.finditer(self.shape)
        )
        spoken_of = not item.plain and w.SPOKEN_OF.search(self.shape) is not None
        if not (goes_on or spoken_of) or w.APPROVED.search(self.shape):
            return item
        return item if decides(self.shape) else self._in_doubt(item)

    def _withdraws_change(self) -> bool:
        """Whether it withdraws a notice, or what a notice says, on a commencement."""

        about_change = w.ITS_CHANGE.search(self.shape) is not None
        return any(
            item.withdraws
            and (
                about_change
                or not (item.about.act or item.if_notice)
                or (item.about.act and _on_commencement(item.about.title))
            )
            for item in self.acts
        )

    def _unexplained(self, found: list[Statement], acts: list[Statement]) -> list[Statement]:
        """What names a policy, a day and a change, and was read as none of its own.

        Whether that matters depends on the day: it does when it is the one that holds,
        and always when the words are those of a commencement that is moved.
        """

        read = self.hearsay or any(item.day or item.former for item in found)
        if read or self.unit.question or w.TURNS.search(self.shape) is None:
            return []
        told = {item.about for item in (*found, *acts) if item.says is not Says.CITED}
        names = [
            name
            for name in dict.fromkeys(self._mentions(self.shape))
            if name not in told and not name.is_self and name not in self.basis
        ]
        unsure = not self._moves_it()
        return [
            Statement(name, says, (self.evidence,), day, former, unexplained=unsure)
            for name in names
            for says, day, former in self._turned_days()
        ]

    def doubt(self) -> Statement | None:
        """A commencement and a word of change that no rule read, about the only policy named.

        Asked for only when nothing was read of the sentence: the day that the policy itself
        gives is then not to be relied on, unless the document explains it elsewhere.
        """

        names = [name for name in dict.fromkeys(self._mentions(self.shape)) if not name.is_self]
        told = self.hearsay or self.unit.question or w.DENIED.search(self.shape) is not None
        unsure = any(x.search(self.shape) for x in (w.UNSURE, w.MEANWHILE_NOT, w.IN_DOUBT))
        told = told or (self.planned and not unsure)
        if told or len(names) != 1 or names[0].act or names[0] in self.basis:
            return None
        shape = re.sub(D, "", self.shape)  # 自D起施行 alone is no change
        on_its_day = w.ON_ITS_DAY.search(shape) is not None and not _only_supposed(shape)
        if not (on_its_day or any(map(_in_doubt, _CLAUSES.split(shape.rstrip("。；"))))):
            return None
        return Statement(names[0], Says.UNREAD, (self.evidence,))

    def _moves_it(self) -> bool:
        """推迟至D施行 is said, not as a possibility, and not denied."""

        softened = (w.TENTATIVE, w.IN_CASE, w.IF, w.NOT_MOVED, w.STAYS, w.ITS_RULES)
        return (
            len(set(re.findall(M, self.shape))) == 1
            and w.MOVES_IT.search(self.shape) is not None
            and not any(pattern.search(self.shape) for pattern in softened)
        )

    def _turned_days(self) -> list[tuple[Says, date | None, date]]:
        """The days of a sentence, each of which may be the one that no longer holds."""

        shape = _KNOWN_BY.sub("", self.shape)
        days = [
            day
            for mark in re.finditer(D, shape)
            if (day := self.unit.day(mark.group())) is not None
            and not w.OF_ANOTHER.search(shape[: mark.start()])
        ]
        if _PUT.search(shape) and len(days) == 2:
            return [(Says.DAY, days[1], days[0])]
        return [(Says.UNREAD, None, day) for day in dict.fromkeys(days)]

    def _predicates(self) -> list[Statement]:
        found: list[Statement] = []
        for subject in self.subjects:
            predicate = Predicate(
                self.unit, self.evidence, self.carried, last(found) or self.before
            )
            clauses = (subject.before, *subject.clauses)
            said = predicate.read(subject)
            if said is not None and self._supported(said):
                said = self._understood(said, *clauses)
                said = self._in_doubt(said) if said.says is Says.UNREAD else said
                found.extend(replace(said, about=name) for name in subject.names)
        kept = {item.about for item in found if item.denies}  # 有单位宣称…, 《A》施行日期没有变化
        return [x for x in found if x.says is not Says.UNREAD or x.about not in kept]

    def _understood(self, said: Statement, lead: str, *clauses: str) -> Statement:
        """A new day counts only when the rules know every word that leads to it."""

        if said.day is None or said.plain or w.APPROVED.search(self.shape):
            return said
        unknown = (mark for clause in clauses if (mark := w.moved_by_unknown(clause)))
        if w.leads_in(lead) and all(self.unit.day(mark) != said.day for mark in unknown):
            return said
        return self._in_doubt(said)

    def _in_doubt(self, item: Statement) -> Statement:
        """What it says is not known, unless it adds that the day is still the first."""

        if w.STILL.search(self.shape):
            return replace(item, says=Says.KEPT, day=None, denies=True)
        return replace(item, says=Says.UNREAD, day=None)

    def _supported(self, item: Statement) -> bool:
        """A sentence without a name counts for the policy named before it only when it
        gives a day or suspends; a heading such as 施行日期调整表 does neither."""

        if not self.carried or item.says in {Says.DAY, Says.ORIGINAL, Says.KEPT}:
            return True
        if _LABEL.search(self.shape):
            return False
        return item.says is Says.PART or any(
            pattern.search(self.shape)
            for pattern in (re.compile(D), w.LEFT_OPEN, w.NOT_YET, w.LIST_AHEAD, w.DAY_DROPPED)
        )

    def _of_its_own(self, item: Statement) -> bool:
        """The clause of a policy about itself is read with its facts, not here."""

        return item.plain and (item.about.is_self or item.about.title == self.own != "")

    def _weighed(self, item: Statement) -> Statement:
        """What a report says is not a decision, even when it gives the day."""

        firm = item.says in {Says.PART, Says.KEPT} or (item.plain and item.says is Says.DAY)
        return item if firm or not self.hearsay else replace(item, says=Says.REPORTED)

    # --- which policies it ties together ------------------------------------------ #
    def links(self) -> list[Link]:
        if self.planned or w.DENIED.search(self.shape):
            return []
        found = [link for clause in self._link_clauses() for link in self._leading(clause)]
        if not found and w.TOGETHER.search(self.shape) and not w.NOT_TOGETHER.search(self.shape):
            found.extend(self._joint())
        return found

    def _link_clauses(self) -> list[str]:
        """The clauses; 待《B》施行后, 再施行《A》 counts as one."""

        whole = w.ONCE_IN_FORCE.sub(
            lambda found: f"待{found['b'] or found['c'] or found['d']}施行后", self.shape
        )
        whole = w.WHENEVER.sub(lambda found: f"待{found.group('b')}施行后", whole)
        return _CLAUSES.split(whole)

    def _leading(self, clause: str) -> Iterator[Link]:
        """《A》自《B》施行之日起施行, 《A》随《B》一并施行."""

        for pattern in (w.FROM_DAY_OF, w.CONDITIONAL_ON, w.WHEN_IN_FORCE, w.AFTER_LEADER):
            match = pattern.search(clause)
            if match is None or not w.TAKES.search(clause[match.end("b") :]):
                continue
            rest = match.groupdict().get("rest", "")
            around = clause[: match.start()] + clause[match.end() :] + rest
            direct = pattern is w.CONDITIONAL_ON and _ENDS_IN_NAME.search(clause[: match.start()])
            if not (direct or pattern is w.AFTER_LEADER or w.TAKES.search(around)):
                continue
            tie = _tie(pattern, rest, clause[match.end() :])
            leader = self.unit.mention(match.group("b"))
            for name in self._mentions(around) or self._speaker():
                if not name.act and not same(name, leader):
                    yield Link(name, leader, tie, self.evidence)
            return

    def _joint(self) -> Iterator[Link]:
        """《A》《C》同步施行, 《B》另定: only those of the clause, when it names several."""

        several = [
            clause
            for clause in _CLAUSES.split(self.shape)
            if w.TOGETHER.search(clause) and len(re.findall(M, clause)) > 1
        ]
        for shape in several or [self.shape]:
            marks = [
                match.group()
                for match in re.finditer(M, shape)
                if not w.BASIS.search(_CLAUSES.split(shape[: match.start()])[-1])
            ]
            names = [x for x in dict.fromkeys(self._mentions("".join(marks))) if not x.act]
            if len(names) == 1:
                names = [*self._others(names[0]), *names]
            for name in names[1:]:
                if not same(names[0], name):
                    yield Link(names[0], name, Tie.TOGETHER, self.evidence)

    def _others(self, name: Mention) -> Sequence[Mention]:
        """与《B》同步施行: the policies the sentence, or else the one before, is about."""

        return [item for item in self._speaker() if not same(item, name)] or self.topic

    def _speaker(self) -> tuple[Mention, ...]:
        return self.named or tuple(name for item in self.subjects for name in item.names)


def same(left: Mention, right: Mention) -> bool:
    return bool(
        (left.title and left.title == right.title) or (left.number and left.number == right.number)
    )


def joined(shape: str) -> str:
    """Names set apart by commas are one group; marks at the ends go."""

    shape = w.JOINED_BY.sub("和", _ITEM.sub("", shape))
    listed = rf"(?<={M})，(?={M}(?:[、，]|和|与|及|均|$))"
    shape = re.sub(listed, "、", shape.rstrip("。；;！!").translate(_WIDE))
    shape = w.ITS_CLAUSE.sub("", w.ONCE_MOVED.sub("", shape))
    shape = w.BY_WHOM.sub(r"\1", w.IN_BETWEEN.sub(r"，原定\1施行", shape))
    shape = w.SEE_BELOW.sub("为", w.AS_TOLD.sub("规定的", shape))
    shape = w.WHEN_IT_TAKES.sub("的施行", w.MEANWHILE.sub("", w.TIMES.sub(r"\1", shape)))
    return w.LABELLED.sub(r"\g<f>为", shape)


def _end(clause: str, groups: Sequence[re.Match[str]]) -> int:
    """Where the predicate of the first of ``groups`` ends: at a name with its own."""

    for index, group in enumerate(groups[1:], 1):
        following = groups[index + 1].start() if index + 1 < len(groups) else len(clause)
        left = clause[groups[index - 1].end() : group.start()]
        if _own_predicate(left, clause[group.end() : following]):
            return group.start()
    return len(clause)


def _tie(pattern: re.Pattern[str], rest: str, behind: str) -> Tie:
    if pattern is w.WHEN_IN_FORCE and w.TOGETHER.search(behind):
        return Tie.TOGETHER
    exact = pattern is w.FROM_DAY_OF and not w.PERIOD.search(rest)
    return Tie.FROM_DAY_OF if exact else Tie.FOLLOWS


def _says_the_day(acts: Sequence[Mention], names: Sequence[Mention], text: str) -> bool:
    """Whether what a changed notice means for its policy is said in the same sentence."""

    ours = [name for name in names if name.title and any(name.title in act.title for act in acts)]
    return bool(ours) and re.search(rf"{M}[^，]{{0,8}}{D}[^，]{{0,4}}{w.TAKE}", text) is not None


def _leaves(clause: str) -> bool:
    """Whether the sentence turns to something else with this clause."""

    if any(pattern.search(clause) for pattern in (w.DAY_DROPPED, w.REST_OF_AREA, w.TAKEN_BACK)) or (
        w.PAST.match(clause) and w.CHANGE.search(clause)
    ):
        return False
    return bool(w.REST.match(clause) or w.TAKES_UP.match(clause))


def _own_predicate(left: str, right: str) -> bool:
    """Whether a second name in a clause has something said about it of its own."""

    if _WITH.search(left):
        return False
    return bool(w.BEFORE_NAME.search(left) or _OWN_VERB.search(right))


def _excepted(left: str, right: str) -> bool:
    """除《A》外, 不影响《A》."""

    outside = w.EXCEPT.search(left) and re.match(r"以?外|之外", right)
    return bool(outside or w.SPARED.search(left))


def _about_the_act(predicate: str) -> str:
    """《关于延期施行〈A〉的通知》中的D改为D: the dates it names are those of the commencement."""

    if re.match(rf"原(?:定|计划)?(?:自|从|于|在)?{D}", predicate):
        return predicate
    said = w.OF_THE_ACT.sub("", predicate)
    return f"原定于{said}" if re.match(D, said) else said


def _planned(shape: str) -> bool:
    """Whether the sentence only proposes; a decision that follows makes it one."""

    stated = dated = False  # a change, and its day, were stated in a clause before
    for clause in _CLAUSES.split(shape):
        if stated and w.GROUNDS.search(clause):
            return False
        found = _left_unsettled(clause, stated, dated)
        if _states_a_change(clause):
            stated, dated = True, dated or re.search(D, clause) is not None
        if found is None or w.CONSULTED.match(clause):
            continue
        behind = shape.index(clause) + found.end()
        if not decides(shape, behind) or _asks_opinions(shape[behind:]):
            return True
    return False


def _left_unsettled(clause: str, stated: bool, dated: bool) -> re.Match[str] | None:
    """The words that make a change one that is only proposed, or not yet certain."""

    if w.OF_THE_DAY.search(clause) is None:
        return _proposes(clause, stated) or (w.UNCERTAIN.search(clause) if dated else None)
    if stated and not dated:
        return None  # 推迟施行, 待批准新的日期后公布: only the new day is still open
    return _proposes(clause, stated)


def _qualifies(clause: str) -> bool:
    """推迟至D施行, 系误传: whether a clause says what the change is."""

    return w.SAYS_OF_IT.match(clause) is not None and w.APPROVED.search(clause) is None


def _states_a_change(clause: str) -> bool:
    if w.OUTLINE.search(clause) or w.IN_ORDER_TO.match(clause):
        return False
    return w.CHANGE.search(clause) is not None


def _proposes(clause: str, stated: bool) -> re.Match[str] | None:
    """The words by which a clause proposes, or says that something stated is proposed."""

    if stated and w.NOT_ABOUT_IT.search(clause):
        return None
    found = (w.PROPOSED_BEHIND if stated else w.PLANNED).search(clause)
    if found is None or w.AWAITS.search(clause):
        return found
    return None if w.APPROVED.search(clause[: found.start()]) else found  # 已同意…的请示


def _asks_opinions(text: str) -> bool:
    clauses = _CLAUSES.split(text)
    return any("征求意见" in x and w.CONSULTED.match(x) is None for x in clauses)


def decides(text: str, start: int = 0) -> bool:
    """Whether a decision is made behind ``start``, and not only awaited or asked for."""

    return any(
        (
            w.YET_TO_DECIDE.search(text[: found.start()]) is None
            or w.DECIDED_BY.search(text[: found.start()]) is not None
        )
        and w.NOT_DECIDED.match(text[found.end() :]) is None
        and not _left_to(text, found)
        for found in w.DECIDED.finditer(text, start)
    )


def _left_to(text: str, found: re.Match[str]) -> bool:
    """是否延至D, 由市政府决定."""

    ends = text[found.end() : found.end() + 1] in {"", "，", "。", "；"}
    return ends and w.LEFT_TO.search(text[: found.start()]) is not None


def on_another_matter(title: str) -> bool:
    """关于延期举办《A》培训班的通知: a title that names 《A》 for something else."""

    behind = title.rpartition("》")[2] if "》" in title else ""
    other = re.match(rf"(?!等|及|和|的|（)[^，]+的{ACT_GENRE}", behind)
    return bool(other and not (changes(behind) or w.TAKES.search(behind)))


def _on_commencement(title: str) -> bool:
    if on_another_matter(title):
        return False
    around = re.sub(r"《[^《》]*》", "", title)
    return bool(changes(around) or re.search(rf"{w.TAKE}(?:日期|时间)|恢复", around))


def is_act(title: str) -> bool:
    """关于延期施行《A》的通知 speaks of A; 关于加强河道管理的通知 is a policy like any other."""

    if not _ACT.search(title) or not _on_commencement(title):
        return False
    return bool(policies_in(title) or re.search(rf"{w.FIELD}|{w.TAKE}安排", title))


def policies_in(title: str) -> list[Mention]:
    """The policies whose commencement the notice with this title is about."""

    if not _on_commencement(title):
        return []
    if inner := re.findall(r"《([^《》]+)》", title):
        return [Mention(title_key(item)) for item in inner]
    bare = re.search(rf"(?:{w.TAKE}|调整|将|对)(?P<t>.{{3,40}}?{GENRE})", title)
    return [Mention(bare.group("t"), quoted=False)] if bare else []


def _in_doubt(clause: str) -> bool:
    """Whether a clause stirs the commencement itself, and not only as a proposal or a chance."""

    if w.UNSURE.search(clause):
        return True
    if w.STIR.search(clause) is None or w.TAKES_ITSELF.search(clause) is None:
        return False
    ends = w.ENDING.search(clause)  # 停止执行, 废止: another matter than from when it applies
    return not (ends or w.PART.search(clause) or _only_supposed(clause))


def _only_supposed(clause: str) -> bool:
    settled = (w.PLANNED, w.TENTATIVE, w.IN_CASE, w.IF, w.PERMITTED, w.NOT_MOVED, w.STAYS)
    return any(pattern.search(clause) for pattern in settled)
