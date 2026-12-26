"""One policy: which of the statements about its commencement is the last one.

Statements are ordered by the date of the notice that makes them, by the day a notice says
it replaces, and by nothing else; never by the order in which documents were supplied. When
several could be the last one they must agree, or there is no answer.
"""

from __future__ import annotations

from collections.abc import Sequence, Set
from dataclasses import dataclass, field, replace
from datetime import date

from app.policy_intelligence.commencement.statements import Says, Statement
from app.policy_intelligence.models import Evidence

_GIVES_DAY = {Says.DAY, Says.ORIGINAL}
_SECOND_HAND = {Says.REPORTED, Says.CITED}


@dataclass(frozen=True, slots=True)
class Said:
    """A statement with the document that makes it."""

    source: str  # the title of the document
    order: int  # its place in the canonical order; identifies the document
    dated: date | None
    statement: Statement
    notice: bool = False
    policy: bool = False  # the document is a policy that mentions this one
    doubtful: bool = False  # the title is only nearly that of the policy
    issued: bool = False  # the document is a notice or decision, not a text about one


@dataclass(frozen=True, slots=True)
class Word:
    """What one document says in all about the policy."""

    order: int
    source: str
    dated: date | None
    day: date | None  # None: no day can be taken from it
    evidence: tuple[Evidence, ...]
    note: str = ""
    former: date | None = None
    plain: bool = False  # it states a day and does not say that the day is new
    second_hand: bool = False  # it tells of a change made by another document
    policy: bool = False
    bare: bool = False
    issued: bool = False
    again: bool = False
    cited: bool = False  # it names a notice that is not in the corpus


@dataclass(slots=True)
class Settled:
    """The commencement of one policy from the statements about itself alone."""

    day: date | None = None
    evidence: tuple[Evidence, ...] = ()
    notes: list[str] = field(default_factory=list)
    base: date | None = None
    words: tuple[Word, ...] = ()  # the last ones, which decide
    spoken: frozenset[int] = frozenset()  # documents that say which day applies
    unaffected: date | None = None  # the last time it is said that others do not move it
    firm: date | None = None  # the date of the last notice that names a day

    @property
    def changed(self) -> bool:
        """Whether a later document changed the day, or left it open."""

        return bool(self.words) and (self.day is None or self.day != self.base)


def settle(
    base: date | None,
    own_evidence: tuple[Evidence, ...],
    said: Sequence[Said],
    article: str = "",
) -> Settled:
    """``article`` is the one of the policy that sets ``base``, when that is known."""

    said = [replace(item, statement=_of_article(item.statement, base, article)) for item in said]
    result = Settled(base, own_evidence, base=base)
    settling = {*_GIVES_DAY, Says.KEPT}
    result.spoken = frozenset(
        item.order for item in said if not item.doubtful and item.statement.says in settling
    )
    apart = [item.dated for item in said if item.statement.unaffected and item.dated]
    result.unaffected = max(apart, default=None)
    documents: dict[int, list[Said]] = {}
    for item in said:
        documents.setdefault(item.order, []).append(item)
    words = [
        word
        for order in sorted(documents)
        if (word := _word(documents[order], base, result.notes)) is not None
    ]
    words = _deciding([_term(word, words, base) for word in words], base, result.notes)
    if words:
        _decide(result, words)
    return result


def _of_article(item: Statement, base: date | None, article: str) -> Statement:
    """第二十条中的D改为D is about the whole when that article sets the commencement."""

    if item.says is not Says.PART or base is None or item.day is None:
        return item
    if item.former not in {None, base} or (item.former is None and article not in item.articles):
        return item
    if not article:
        return replace(item, says=Says.UNREAD, day=None)
    return replace(item, says=Says.DAY, plain=False) if article in item.articles else item


def _decide(result: Settled, words: Sequence[Word]) -> None:
    last = _last(words)
    days = {word.day for word in last}
    result.words = tuple(last)
    result.evidence = tuple(dict.fromkeys(item for word in last for item in word.evidence))
    result.day = days.pop() if len(days) == 1 else None
    result.notes.extend(_superseded(words, last))
    if result.day is not None:
        dated = [word.dated for word in last if word.dated is not None]
        result.firm = max(dated, default=None)
        sources = "、".join(dict.fromkeys(word.source for word in last))
        result.notes.append(f"施行日期以{sources}为准：{result.day.isoformat()}")
        return
    result.notes.extend(dict.fromkeys(word.note for word in last if word.day is None))
    if len({word.day for word in last}) > 1:
        named = "、".join(sorted({word.day.isoformat() for word in last if word.day}))
        result.notes.append(f"多份通知的说法不一致且无法确定先后（{named}），未选取其一")


# --- what one document says in all ----------------------------------------------------- #
def _word(said: list[Said], base: date | None, notes: list[str]) -> Word | None:
    """The one thing a document says; None when it leaves the day as it was."""

    name = f"《{said[0].source}》"
    sure = [item for item in said if not item.doubtful]
    if not _saying(sure, _GIVES_DAY) and len(sure) < len(said):
        return _doubt(name, [item for item in said if item.doubtful])
    if _saying(sure, {Says.PART}):
        notes.append(f"{name}只调整本文件部分内容的施行日期，整份文件的施行日期不受影响")
    kept = [item for item in _saying(sure, {Says.KEPT}) if item.statement.denies]
    changing = _saying(sure, set(Says) - {Says.KEPT, Says.PART})
    return _changed(name, changing, kept, base) if changing else None


def _saying(said: Sequence[Said], says: Set[Says]) -> list[Said]:
    return [item for item in said if item.statement.says in says]


def _doubt(name: str, said: list[Said]) -> Word:
    titles = "、".join(f"《{title}》" for title in sorted({x.statement.about.title for x in said}))
    return _open(
        said,
        f"{name}涉及{titles}的施行日期，该标题与本文件仅有个别字不同，疑似同一文件，未据此判断",
    )


def _changed(name: str, said: list[Said], kept: list[Said], base: date | None) -> Word:
    told_plainly = all(item.statement.plain for item in said)
    said = _without_history(sorted(said, key=_place))
    said = _confirmed(said, kept)
    giving = _saying(said, _GIVES_DAY)
    days = {_day(item.statement, base) for item in giving}
    if len(days) > 1 or (kept and days - {base}):
        return _open([*giving, *kept], f"{name}就本文件给出不同的施行日期，未选取其一")
    reasons = _unclear(said, giving, base) or (giving if None in days else [])
    if reasons:
        return _open(reasons, _why(name, reasons[0].statement))
    first = said[0]
    told = [item.statement for item in giving]
    return Word(
        first.order,
        name,
        first.dated,
        days.pop(),
        _quotes(giving),
        former=next((item.former for item in told if item.former), None),
        plain=told_plainly and not first.notice,
        policy=first.policy,
        issued=first.issued,
        bare=all(item.bare for item in told),
    )


def _confirmed(said: list[Said], kept: list[Said]) -> list[Said]:
    """按期施行, and the notice that changed the day is withdrawn: the first day applies."""

    if not kept or not all(item.statement.withdraws for item in said):
        return said
    return [replace(kept[0], statement=replace(kept[0].statement, says=Says.ORIGINAL))]


def _unclear(said: list[Said], giving: list[Said], base: date | None) -> list[Said]:
    """What the day given in the document, if any, leaves open."""

    if not giving:
        return said
    moved = any(not item.statement.withdraws for item in _saying(said, {Says.MOVED}))
    explained = {*_GIVES_DAY, *_SECOND_HAND}
    if not (moved and _only_restated(giving, base)):
        explained.add(Says.MOVED)
    return _saying(said, set(Says) - explained)


def _place(item: Said) -> int:
    return item.statement.evidence[0].start


def _without_history(said: list[Said]) -> list[Said]:
    """Without the day told before the change: 《A》自D起施行。现决定延期……"""

    decided = [index for index, item in enumerate(said) if item.statement.now]
    decided = [index for index in decided if said[index].statement.says is Says.DAY]
    for index, item in enumerate(said):
        if not item.statement.plain or item.statement.says is not Says.DAY:
            if decided and index < decided[-1] and not item.statement.now:
                continue  # 现决定…: what is told before that is history too
            gives = _saying(said[index:], {*_GIVES_DAY, Says.OPEN})
            return said[index:] if gives else said
    changed = any(not item.statement.plain for item in said[: decided[0]]) if decided else False
    return said[decided[0] :] if changed else said


def _only_restated(giving: Sequence[Said], base: date | None) -> bool:
    """The day is changed, and the only day mentioned is the one that was changed."""

    return all(item.statement.plain and item.statement.day == base for item in giving)


def _day(statement: Statement, base: date | None) -> date | None:
    return base if statement.says is Says.ORIGINAL else statement.day


def _quotes(said: Sequence[Said]) -> tuple[Evidence, ...]:
    return tuple(dict.fromkeys(quote for item in said for quote in item.statement.evidence))


def _open(said: Sequence[Said], note: str) -> Word:
    first = said[0]
    says = {item.statement.says for item in said}
    return Word(
        first.order,
        f"《{first.source}》",
        first.dated,
        None,
        _quotes(said),
        note,
        second_hand=says <= _SECOND_HAND,
        again=any(item.statement.again for item in said),
        cited=Says.CITED in says,
        policy=first.policy,
    )


def _why(name: str, statement: Statement) -> str:
    if statement.withdraws:
        return f"{name}撤销了有关本文件施行日期的通知，但未写明施行日期"
    if statement.says is Says.CITED:
        return f"{name}提到《{statement.act}》，该通知不在本库中，施行日期可能已变更"
    if statement.says is Says.REPORTED:
        told = "" if statement.day is None else f"（{statement.day.isoformat()}）"
        return f"{name}称本文件的施行日期已变更{told}，但本库没有作出变更的通知，未据此判断"
    if statement.says is Says.UNREAD:
        return f"{name}涉及本文件的施行日期，但无法确认其含义，未据此判断"
    return f"{name}变更或暂停了本文件的施行，但未给出可用的新日期"


# --- which of them count ------------------------------------------------------------------ #
def _term(word: Word, words: Sequence[Word], base: date | None) -> Word:
    """延期至D, written when the policy already applied, may extend its term instead."""

    if not word.bare or word.day is None or word.dated is None:
        return word
    earlier = [x for x in words if x.day and x.dated and x.dated < word.dated]
    current = max(earlier, key=lambda x: (x.dated, x.day)).day if earlier else base
    if any(x.day is None and _before(x, word) for x in words if not x.second_hand):
        return word  # suspended before, so it did not apply yet
    if current is None or word.dated < current:
        return word
    note = f"{word.source}在本文件施行后写明延期，无法确认是施行日期还是有效期，未据此判断"
    return replace(word, day=None, note=note)


def _deciding(words: list[Word], base: date | None, notes: list[str]) -> list[Word]:
    """Leave out what only repeats a day known from a notice or from the policy itself."""

    acts = [word for word in words if not word.second_hand and not word.plain]
    kept = list(acts)
    for word in words:
        if word.second_hand:
            kept.extend(() if _explained(word, acts) else (word,))
        elif word.plain:
            kept.extend(_restated(word, _last(acts), base, notes))
    return sorted(kept, key=lambda word: word.order)


def _explained(word: Word, acts: Sequence[Word]) -> bool:
    """A change told of is one that the corpus has the notice of."""

    if word.cited:  # that notice may be the last one, unless a later one is known
        return any(_before(word, act) for act in acts)
    known = [act for act in acts if not (act.dated and word.dated) or act.dated <= word.dated]
    return len(known) > (1 if word.again else 0)


def _restated(
    word: Word, last: Sequence[Word], base: date | None, notes: list[str]
) -> tuple[Word, ...]:
    """A plain "《A》自D起施行" beside the last notices, or beside the policy alone."""

    if not last:
        return _beside_policy(word, base, notes)
    if any(act.day == word.day for act in last) or all(_before(word, act) for act in last):
        return ()
    later = all(_before(act, word) and (word.issued or act.day is None) for act in last)
    if later and word.day != base:
        return (replace(word, plain=False),)
    if word.day == base and not any(_before(act, word) for act in last):
        return ()
    return () if word.policy else (_outdated(word),)


def _beside_policy(word: Word, base: date | None, notes: list[str]) -> tuple[Word, ...]:
    if base is None:
        return (word,)
    if word.day == base:
        return ()
    if word.policy:
        notes.append(f"{word.source}写明本文件自另一日期起施行，但并未说明日期有变更，未采用")
        return ()
    return (_outdated(word),)


def _outdated(word: Word) -> Word:
    note = f"{word.source}写明的施行日期与其他文件不一致，无法确认以哪一份为准"
    return replace(word, day=None, note=note)


def _last(words: Sequence[Word]) -> list[Word]:
    return [word for word in words if not any(_before(word, other) for other in words)]


def _before(word: Word, other: Word) -> bool:
    """Whether ``other`` is known to come after ``word``."""

    if word.dated is not None and other.dated is not None and word.dated != other.dated:
        return word.dated < other.dated
    replaces = other.former is not None and other.former == word.day
    replaced = word.former is not None and word.former == other.day
    return replaces and not replaced and other.day != word.day


def _superseded(words: Sequence[Word], last: Sequence[Word]) -> list[str]:
    return [
        f"{word.source}（{word.day.isoformat() if word.day else '未给出日期'}）"
        "已被后来的通知取代，未采用"
        for word in words
        if word not in last
    ]
