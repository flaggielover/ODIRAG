"""A document as units in which every mention of a policy and every date is one character.

The wording rules then never see the words inside a title (《…施行细则》) or inside a
date, and a line break or a space in the middle of a sentence does not matter. Every
character keeps its place in the text, so evidence always quotes the text itself.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from datetime import date

from app.policy_intelligence.fact_extraction.context import ExtractionContext
from app.policy_intelligence.fact_extraction.patterns import _NUMBER, _WRITTEN_DATE, CJK
from app.policy_intelligence.fact_extraction.values import normalize_title, read_written_date
from app.policy_intelligence.identity import NumberMention, document_number_mentions

FIRST_MENTION, FIRST_DATE = 0xE000, 0xE800
M, D = "[\ue000-\ue7ff]", "[\ue800-\uefff]"
_MOST = FIRST_DATE - FIRST_MENTION

GENRE = (
    r"(?:办法|规定|细则|条例|方案|规则|规程|意见|标准|措施|指南|目录|准则|规范|制度|通则|章程"
    r"|计划|规划|政策|清单)"
)
ACT_GENRE = r"(?:通知|公告|决定|通告|函|批复|公示|通报|令)"

_DATE = re.compile(_WRITTEN_DATE)
_YEARLESS = re.compile(
    r"(?:[今明后次本当同去]年\s*|(?<![\d年]))\d{1,2}\s*月\s*\d{1,2}\s*日(?!期(?!间))"
)
# 2022年度资金: the year of a thing, no day
_OF_A_YEAR = re.compile(
    rf"\d{{4}}年(?:度|(?=[{CJK}])(?![{CJK}]?(?:前|后|底|初|内|春|夏|秋|冬|末|元旦|国庆|五一|起|施行|实施|执行"
    r"|生效|试行|启用|实行|开始|正式|全年|季度|半年|年)))"
)
_OPEN, _CLOSE = "《〈<", "》〉>"
_SHORT = re.compile(r"以下(?:简称|统称|称)(?:为)?[《“\"]?([^》”\"，,）)]{2,20})")
_SELF = re.compile(rf"本(?:实施)?(?P<genre>{GENRE})")
TAKING = r"(?:施行|实施|执行|生效)"
# 本通知自《A》施行之日起施行; in 本通知自发布之日起施行 it is the notice, whatever that is about
_SELF_TIED = re.compile(
    rf"本(?P<genre>{ACT_GENRE})(?=(?:自|从|与|和|同|随)《|(?:同步|一并|同时|同日){TAKING})"
)
# 第十条“本通告自D起施行”: the words of the policy, in a document about it
_SELF_QUOTED = re.compile(rf"本(?P<genre>{ACT_GENRE})(?=[自从于])")
_MOVING = re.compile(r"延期|延迟|延后|推迟|推后|顺延|暂缓|提前|调整")
_PRONOUN = re.compile(rf"(?:该|此|这一|上述|前述|以上|两[个份部项]?)(?P<genre>{GENRE}|文件)")
_ATTACHED = re.compile(rf"(?:所附|印发)的?[{CJK}]{{0,6}}?{GENRE}")  # 甲发2024年3号文件所附细则
_NAMED_NEXT = re.compile(r"[^。；\n]*[：:（(]\s*《")  # 上述两个文件(《A》《B》)
_SEVERAL = re.compile(r"上述|前述|以上|两")
_ISSUED = re.compile(r"(?:印发|发布|公布|颁布|下发|出台|转发|制定)$")
_ISSUE_TITLE = re.compile(r"关于(?:联合)?(?:印发|发布|公布)(?P<t>[^《》]{4,}?)的通知$")
_ISSUED_BY = re.compile(rf"[{CJK}]{{4,}}?(?=关于(?:联合)?(?:印发|发布|公布))")
_BARE = re.compile(rf"[{CJK}A-Za-z0-9]{{2,40}}?{GENRE}(?:（(?:试行|暂行|修订)）)?")
# 《A》(甲水规(2024)3号)
_BESIDE = re.compile(r"\s*[（(]((?:[^（）()]|[（(][^（）()]{1,12}[）)]){1,80})[）)]")
_BARE_LEAD = re.compile(
    r"^.*(?:关于|决定|同意|施行|实施|执行|生效|延期|暂缓|推迟|提前|调整|将|把|对|就|由|据|按|照|除"
    r"|和|与|及)"
)
_VAGUE = re.compile(
    rf"^(?:有关|相关|配套|其他|其它|各项|原|新|旧|现行|上级|下列|以下|本|该)*{GENRE}$"
)

# 甲市水务局甲水规2024年3号: the name of the body is not part of the 文号
_BODY = re.compile(
    rf"^[{CJK}]{{2,}}?[省市县区州盟旗](?:人民)?(?:政府|[{CJK}]{{2,}}?(?:局|厅|委员会|委|部|院|处|署|中心))"
    rf"(?:办公室|办公厅)?(?=[{CJK}]{{2,}})"
)
_OURS = re.compile(r"^[我本该][局厅委部办院市县区省](?=.{2})")  # 我局甲水规2024年3号
# 见甲水规2024年3号
_POINTS = re.compile(
    rf"^(?:详见|参见|凡?涉及?|参照|依据|根据|按照|[见指系附]|即(?!墨))(?=[{CJK}]{{2}})"
)
_ORDINAL = re.compile(r"(?<=[〕\]】）)])\s*第\s*(?=\d)")  # 2024年第3号
_WHERE = re.compile(rf"[{CJK}]{{2,8}}(?:省|市|县|区|自治州|自治区|特别行政区)")

_NUMBER_LEAD = re.compile(
    r".*(?:决定|同意|批准|[把对以就]|将(?!乐))(?=.{2})"
    r"|.*(?:发文字号|文号|编号)[为是]?(?=.{2})"
    rf"|.*(?:[在由]|(?:人民政府|办公室|办公厅|委员会)(?:文件)?|文件)(?=[{CJK}]{{2}})"
    r"|.*(?:日起?|施行|实施|执行|生效|延期|推迟|暂缓|暂停|恢复|提前|撤销|废止|取消)(?=.{2})"
)

# where a line break ends a statement even without punctuation
_ITEM = re.compile(
    r"\s*(?:[一二三四五六七八九十]+、|[（(][一二三四五六七八九十\d]+[）)]|\d+[.．、]|第[^\s]{1,6}条|附件|附表)"
    r"|\s*[^\s，。；：:《》]{0,8}(?:日期|时间|名称|文号)[：:]"
)
_OPEN_END = re.compile(
    r"(?:[至到自于为由从的将对和与及、，,]|关于|(?<!的)决定|\d年|\d月|\d年\s*\d{1,2}|\d月\s*\d{1,2})$"
)
_RUNS_ON = re.compile(
    r"\s*(?:月\s*\d|日[起前后止，。；]|[至到为起、，,）)]|的|(?:施行|实施|执行|生效)[。，；])"
)
_TABLE_ROW = re.compile(
    rf"[^\S\n]*\d*[.、]?[^\S\n]*《[^》\n]+》(?:[^\S\n|]*\|?[^\S\n]*{_WRITTEN_DATE})+[^\S\n|]*\|?[^\S\n]*(?=\n)"
)
_DIGITS = "0123456789〇○◯零一二三四五六七八九"
_MUTE = "“”\"'‘’|｜"  # quotation marks and the lines of a table
_BROKEN = re.compile(r"(?<=\S)[^\S\n]*\n\s*(?=\S)")
_WRAPPED = 24  # a line this long that ends without punctuation is taken to be wrapped


@dataclass(frozen=True, slots=True)
class Mention:
    """A policy, or a notice about one, as a unit names it."""

    title: str  # normalised; empty when only a 文号 is given
    number: str | None = None
    act: bool = False  # a notice, decision, ... named by its own title
    is_self: bool = False  # 本办法
    quoted: bool = True
    region: str | None = None  # the place written before the title


@dataclass(slots=True)
class Unit:
    """One sentence: ``shape`` with one character for each mention and date."""

    start: int
    end: int
    shape: str
    mentions: list[Mention] = field(default_factory=list)
    dates: list[tuple[date | None, date | None]] = field(default_factory=list)
    heading: bool = False
    question: bool = False

    def mention(self, mark: str) -> Mention:
        return self.mentions[ord(mark) - FIRST_MENTION]

    @property
    def own_number(self) -> str | None:
        """The 文号 on a line of its own, which is that of the document."""

        alone = re.fullmatch(M, self.shape) and not self.mentions[0].title
        return self.mentions[0].number if alone else None

    def day(self, mark: str) -> date | None:
        """The day a date names; None when it is not one exact day."""

        first, last = self.dates[ord(mark) - FIRST_DATE]
        return first if first == last else None


def title_key(title: str) -> str:
    """``normalize_title`` that also folds the brackets of a title inside a title.

    关于印发甲办法的通知, written without brackets, is 甲办法 itself.
    """

    key = normalize_title(title).translate(str.maketrans("〈〉<>", "《》《》"))
    issued = _ISSUE_TITLE.search(key)
    return issued["t"] if issued else key


def units(ctx: ExtractionContext, is_act: Callable[[str], bool]) -> list[Unit]:
    """The sentences of a document, with short names and pronouns resolved.

    ``is_act`` tells from its title whether a document only speaks about the commencement
    of others.
    """

    reader = _Names(ctx, is_act)
    heading = title_key(ctx.title)
    found: list[Unit] = []
    for start, end in _spans(ctx.text):
        start, end = _unframed(ctx.text, start, end, heading)
        unit = reader.read(start, end)
        unit.heading = bool(heading) and title_key(ctx.text[start:end]) == heading
        found.append(unit)
    _number_all([*found, title_unit(ctx, is_act)])
    return found


def _unframed(text: str, start: int, end: int, heading: str) -> tuple[int, int]:
    """The heading 《关于延期施行〈A〉的通知》 without the brackets around all of it."""

    line = text[start:end]
    inner = line.strip()[1:-1]
    if not heading or line.strip() != f"《{inner}》" or title_key(inner) != heading:
        return start, end
    start += line.index("《") + 1
    return start, start + len(inner)


def _number_all(found: list[Unit]) -> None:
    """A title that is once written with its 文号 has that number in the whole document."""

    numbers: dict[str, set[str]] = {}
    for unit in found:
        for name in unit.mentions:
            if name.title and name.number:
                numbers.setdefault(name.title, set()).add(name.number)
    for unit in found:
        for index, name in enumerate(unit.mentions):
            if name.number is None and len(known := numbers.get(name.title, set())) == 1:
                unit.mentions[index] = replace(name, number=next(iter(known)))


def title_unit(ctx: ExtractionContext, is_act: Callable[[str], bool]) -> Unit:
    """The title of the document read as a sentence; its offsets have no meaning."""

    return _Names(replace(ctx, text=ctx.title), is_act).read(0, len(ctx.title))


def is_issue_of(title: str, inner_start: int) -> bool:
    """关于印发《T》的通知 is T itself, not a notice about it."""

    return bool(_ISSUED.search(title[:inner_start]))


# --- sentences ---------------------------------------------------------------- #
def _spans(text: str) -> Iterator[tuple[int, int]]:
    start = 0
    title = _FRAMED.match(text)
    for match in re.finditer(r"[。；;！!？?\n]", text):
        after_title = title is not None and match.start() == title.end()
        if match.group() == "\n" and not after_title and _continues(text, start, match.start()):
            continue
        if text[start : match.end()].strip():
            yield start, match.end()
        start = match.end()
    if text[start:].strip():
        yield start, len(text)


_FRAMED = re.compile(r"\s*《.*》[^\S\n]*(?=\n)")  # the title of the document on its first line


def _continues(text: str, start: int, at: int) -> bool:
    """Whether the line break at ``at`` stands in the middle of a sentence."""

    if _TABLE_ROW.match(text, max(start, text.rfind("\n", 0, at) + 1)):
        return False
    line = text[max(start, text.rfind("\n", 0, at) + 1) : at].strip()
    following = text[at + 1 :].split("\n", 1)[0] if at + 1 < len(text) else ""
    if not line or not following.strip() or _ITEM.match(following):
        return False
    if line[-1] in "：:":
        return False
    if _OPEN_END.search(line) or _RUNS_ON.match(following) or _within_brackets(line):
        return True
    rest = re.sub(r"\s", "", following)
    alone = _DATE.fullmatch(rest) or (len(rest) < 4 and rest[-1] not in "。；，")
    return len(line) >= _WRAPPED and not alone and not following.lstrip().startswith("《")


def _within_brackets(line: str) -> bool:
    """A title or a 文号 that goes on in the next line."""

    return any(line.count(one) > line.count(two) for one, two in ("《》", "〔〕"))


# --- names --------------------------------------------------------------------- #
class _Names:
    """Reads units in order and remembers what short names and pronouns stand for."""

    def __init__(self, ctx: ExtractionContext, is_act: Callable[[str], bool]) -> None:
        self.text = ctx.text
        self.is_act = is_act
        self.subject = Mention(title_key(ctx.subject), is_self=True)
        self.short: dict[str, Mention] = {}
        self.recent: list[Mention] = []  # the policies of the last unit that named any
        self.moving = False  # whether that unit puts them off
        self.listed = False  # whether that unit was a line of a list

    def read(self, start: int, end: int) -> Unit:
        raw = _BROKEN.sub("", self.text[start:end])  # 2024年7 / 月1日, on two lines
        unit = Unit(start, end, "", question=raw.rstrip()[-1:] in "？?")
        shape: list[str] = []
        numbers = {_number_start(found): found for found in document_number_mentions(raw)}
        at = 0
        while at < len(raw):
            if (stop := self._special(raw, at, numbers, unit, shape)) is None:
                if not raw[at].isspace() and raw[at] not in _MUTE:
                    shape.append(raw[at])
                stop = at + 1
            at = stop
        unit.shape = _plainly(_without_asides(_same_days(unit, _numbered(unit, "".join(shape)))))
        if not unit.mentions:
            self._bare(unit)
        self._remember(unit)
        return unit

    def _special(
        self,
        raw: str,
        at: int,
        numbers: dict[int, NumberMention],
        unit: Unit,
        shape: list[str],
    ) -> int | None:
        """Read a title, date, 文号 or pronoun at ``at``; returns where it ends."""

        if raw[at] == "《" and (stop := _closing(raw, at)) is not None:
            return self._quoted(raw, at, stop, unit, shape)
        if day := _day_at(raw, at):
            shape.append(_mark(unit.dates, day[0], FIRST_DATE))
            return day[1]
        if number := numbers.get(at):
            name = Mention("", own_number(number.raw[at - number.start :]))
            shape.append(_mark(unit.mentions, name, FIRST_MENTION))
            stop = _skip(raw, _skip(raw, number.end, "文"), "件")
            attached = _ATTACHED.match(raw, stop)
            return attached.end() if attached else stop
        if word := self._itself(raw, at):
            shape.append(_mark(unit.mentions, self.subject, FIRST_MENTION))
            return word.end()
        if (word := _SELF.match(raw, at)) and self._own(word.group("genre")):
            name = self._put_off(raw, at, word.group("genre")) or self.subject
            shape.append(_mark(unit.mentions, name, FIRST_MENTION))
            return word.end()
        if word := _PRONOUN.match(raw, at):
            named = _NAMED_NEXT.match(raw, word.end())
            meant = [] if named else self._meant(word, unit)
            shape.extend(meant or raw[at : word.end()])
            return word.end()
        return None

    def _itself(self, raw: str, at: int) -> re.Match[str] | None:
        """本通知自《A》施行之日起施行, or “本通告自D起施行” as a policy is quoted."""

        word = _SELF_TIED.match(raw, at)
        if word and self.subject.title.endswith(word["genre"]):
            return word
        return _SELF_QUOTED.match(raw, at) if quoted_itself(raw, at) else None

    def _own(self, genre: str) -> bool:
        return genre in self.subject.title[-6:] or not re.search(GENRE, self.subject.title[-6:])

    def _put_off(self, raw: str, at: int, genre: str) -> Mention | None:
        """《A》延期施行。延期后, 本办法自D起施行: in a notice, 本办法 is the one put off."""

        if quoted_itself(raw, at) or genre in self.subject.title[-6:] or not self.moving:
            return None
        meant = [name for name in self.recent if name.title.endswith(genre) and not name.act]
        return meant[0] if len(meant) == 1 else None

    def _quoted(self, raw: str, at: int, stop: int, unit: Unit, shape: list[str]) -> int:
        title = title_key(raw[at + 1 : stop])
        inner = title.find("《")
        bracket = _BESIDE.match(raw[stop + 1 :])
        aside = _ORDINAL.sub("", bracket.group(1)) if bracket else ""
        number = _number_in(aside)
        short = _SHORT.search(bracket.group(1)) if bracket else None
        if inner > 0 and is_issue_of(title, inner):
            title = title[inner + 1 : title.rfind("》")]
        name = self._known(title, number) or Mention(
            title,
            number,
            act=self.is_act(title),
            region=self._region(raw[at + 1 : stop], aside, "".join(shape)),
        )
        if short:
            self.short[title_key(short.group(1))] = name
        shape.append(_mark(unit.mentions, name, FIRST_MENTION))
        end = stop + 1 + (bracket.end() if bracket and (number or short) else 0)
        attached = _ATTACHED.match(raw, end)
        return attached.end() if attached else end

    @staticmethod
    def _region(title: str, aside: str, ahead: str) -> str | None:
        """《A》(乙市), 乙市的《A》, 《乙市水务局关于印发〈A〉的通知》."""

        if _WHERE.fullmatch(aside):
            return aside
        issuer = _ISSUED_BY.match(title)
        return _place_before(issuer.group() if issuer else ahead)

    def _known(self, title: str, number: str | None) -> Mention | None:
        """What a short name stands for; its 文号 may be given only here."""

        known = self.short.get(title)
        return replace(known, number=known.number or number) if known else None

    def _meant(self, word: re.Match[str], unit: Unit) -> list[str]:
        genre = word.group("genre")
        if _SEVERAL.match(word.group()):
            meant = self.recent
        else:
            known = [*unit.mentions, *self.recent] if not unit.mentions else unit.mentions[-1:]
            fitting = [name for name in known if name.title.endswith(genre)]
            meant = (fitting or known)[-1:]
        meant = [name for name in meant if not name.act]
        joined: list[str] = []
        for name in meant:
            joined.append(_mark(unit.mentions, name, FIRST_MENTION))
        return joined

    def _bare(self, unit: Unit) -> None:
        """Titles written without 《》: kept as unquoted, compared by their ending."""

        def named(match: re.Match[str]) -> str:
            text = match.group()
            lead = _BARE_LEAD.match(text)
            title = text[lead.end() :] if lead else text
            if len(title) < 5 or _VAGUE.match(title):
                return text
            name = Mention(title_key(title), quoted=False)
            return text[: len(text) - len(title)] + _mark(unit.mentions, name, FIRST_MENTION)

        unit.shape = _BARE.sub(named, unit.shape)

    def _remember(self, unit: Unit) -> None:
        names = [name for name in unit.mentions if not name.act]
        if not names or unit.own_number is not None:
            return
        line = re.fullmatch(
            rf"(?:[\d一二三四五六七八九十]+[.．、]|[（(].{{1,3}}[）)])?{M}[；;。，,、]?", unit.shape
        )
        self.recent = [*self.recent, *names] if line and self.listed else names
        self.moving = _MOVING.search(unit.shape) is not None
        self.listed = line is not None


def _day_at(raw: str, at: int) -> tuple[tuple[date | None, date | None], int] | None:
    """The date written at ``at`` and where it ends."""

    if _OF_A_YEAR.match(raw, at) and raw[at - 1 : at] in {"", *"。，；：、（(\n"}:
        return None
    if raw[at] in _DIGITS and (found := _DATE.match(raw, at)):
        return read_written_date(found.group()), found.end()
    if found := _YEARLESS.match(raw, at):  # 10月1日: a day, but not known which
        return (None, date.min), found.end()
    return None


def _number_in(text: str) -> str | None:
    for found in document_number_mentions(text):
        return own_number(text[_number_start(found) : found.end])
    other = _NUMBER.search(text)
    return other.group() if other else None


def own_number(number: str) -> str:
    """A 文号 without the name of the body that some texts write before it."""

    return _BODY.sub("", _OURS.sub("", _POINTS.sub("", number)))


# 甲发2024年3号《A》, 以甲发2024年3号印发的《A》; 《A》[甲发2024年3号], 《A》, 文号甲发2024年3号
_AHEAD = re.compile(
    rf"(?<!按)(?<!照)(?<!据)(?:以|[（(])?(?P<n>{M})[）)]?(?:文件?)?(?:(?:印发|发布|公布|颁布|下发|出台|制定)的?|[：:])?(?P<t>{M})"
)
_BEHIND = re.compile(
    rf"(?P<t>{M})(?:[\[【](?P<n>{M})[\]】]|[，,]?(?:文号|发文字号|编号)[为是：:]?(?P<m>{M})[，,]?"
    rf"|[，,]?(?:即|系|也就是)(?P<k>{M})(?:文件?)?[，,]?)"
)


def _numbered(unit: Unit, shape: str) -> str:
    """A 文号 written beside a title belongs to it; both become one mention."""

    def one(found: re.Match[str]) -> str:
        behind = found.groupdict()
        number = found["n"] or behind.get("m") or behind.get("k") or ""
        title = unit.mention(found["t"])
        named = unit.mention(number)
        if named.title not in {"", title.title} or not title.title or title.number:
            return found.group()
        unit.mentions[ord(found["t"]) - FIRST_MENTION] = replace(title, number=named.number)
        return found["t"]

    return _BEHIND.sub(one, _AHEAD.sub(one, shape))


def _mark(values: list, value: object, first: int) -> str:  # type: ignore[type-arg]
    if len(values) >= _MOST:
        return ""
    values.append(value)
    return chr(first + len(values) - 1)


def _number_start(found: NumberMention) -> int:
    """Where the 文号 itself begins: 暂停施行甲发2024年3号 is read from 甲."""

    lead = _NUMBER_LEAD.match(found.raw)
    return found.start + (lead.end() if lead else 0)


def _skip(raw: str, at: int, word: str) -> int:
    return at + len(word) if raw.startswith(word, at) else at


def _closing(raw: str, at: int) -> int | None:
    """The bracket that closes the title opened at ``at``; titles may be nested."""

    depth = 0
    for index in range(at, min(len(raw), at + 160)):
        if raw[index] in _OPEN:
            depth += 1
        elif raw[index] in _CLOSE:
            depth -= 1
            if depth == 0:
                return index
    return None


# 两份文件(《A》《B》)
_MEMBERS = re.compile(rf"(?<=文件|制度|规定|办法)[（(]({M}(?:[、，,和与及]?{M})*)[）)]")
# 《A》(D起施行)延期至D
_KNOWN_DAY = re.compile(
    rf"(?<={M})[（(][自从]?{D}起?(?:正式)?(?:施行|实施|执行|生效)[）)](?=.*{D})"
)
# 延后三个月(至D)
_UNTIL = re.compile(rf"((?:{_MOVING.pattern})[^，（(]{{0,8}})[（(](?:即|也就是)?[至到]({D})[）)]")
_ASIDE = re.compile(r"[（(]([^（）()]*)[）)]")
_TELLS = re.compile(rf"原(?:定|为|是)?{D}|施行|实施|执行|生效|暂缓|延|推")


# 推迟到明年元旦(2026年1月1日)
_IN_FULL = re.compile(
    rf"(?<=[至到于自为])(?:{D}(?:元旦|春节|五一|国庆|劳动节|[年月]?[初底末])|[^，。；：（(\ue000-\uf8ff]{{2,10}})节?"
    rf"[（(](?:即|也就是)?(?P<b>{D})[）)]"
)


def _same_days(unit: Unit, shape: str) -> str:
    """明年6月1日(2024年6月1日): the day in brackets is the one before them, in full."""

    def one(found: re.Match[str]) -> str:
        return found["b"] if unit.day(found["a"]) is None else found["a"]

    shape = re.sub(rf"(?P<a>{D})[（(](?:即|也就是)?(?P<b>{D})[）)]", one, shape)
    return _IN_FULL.sub(r"\g<b>", shape)


def _without_asides(shape: str) -> str:
    """Brackets go, unless they speak of a commencement; then they are a clause."""

    shape = _UNTIL.sub(r"\1，至\2", _KNOWN_DAY.sub("", shape))
    shape = _MEMBERS.sub(r"\1", shape)
    return _ASIDE.sub(lambda m: f"，{m[1]}，" if _TELLS.search(m[1]) else "", shape)


_PLACE = re.compile(
    rf"(?P<place>(?:[{CJK}]{{2,6}}?(?:省|自治区))?[{CJK}]{{1,6}}?(?:省|市|县|自治区|自治州|特别行政区|区))"
    rf"[{CJK}]{{0,14}}?"
    r"(?:局|厅|委|委员会|政府|办公室|中心)?(?:印发|制定|发布|出台)?的?$"
)


_NO_PLACE = re.compile(
    r"^[我全本各该]|(?:^.?|[城园景社辖片灌矿库]|开发|保护|示范|试验|功能|改革|合作|试点)区$"
)


def quoted_itself(raw: str, at: int) -> bool:
    """Whether the words at ``at`` open a quotation."""

    return raw[:at].rstrip()[-1:] in {"“", '"', "：", ":"}


def _plainly(shape: str) -> str:
    """暂缓组织施行 is 暂缓施行, 再行推迟 is 再次推迟, 变更前D and 变更后D are 由D调整为D."""

    for written, plain in _SAID_PLAINLY:
        shape = written.sub(plain, shape)
    return shape


_SAID_PLAINLY = (
    # 不再于D施行《A》, 《A》无法于D如期施行
    (
        re.compile(
            rf"(?:不再|不会|不予|不能|不宜|无法|难以|未能|不)(?:于|在|自|从){D}起?(?:如期|按期|按时|正式)*"
            rf"(?={TAKING}(?:[，。；]|{M}|$))"
        ),
        "推迟",
    ),
    (
        re.compile(
            rf"(?<!{D})(?:无法|不能|难以|未能|不会|不宜|不便|不)(?:按期|如期|按时|按原定?(?:日期|时间|计划))"
            rf"(?={TAKING}(?:[，。；]|$))"
        ),
        "推迟",
    ),
    # 我局决定将其推迟
    (re.compile(r"(?<![^，。；])[我本][局厅委办市县区省部会](?:研究)?(?=决定)"), ""),
    # D至施行前
    (re.compile(rf"{D}起?[至到](?=(?:正式)?{TAKING}之?前)"), ""),
    # 以D为施行日期
    (re.compile(rf"(?:请|应当?|均|统一)*以({D})[为作]({TAKING}(?:日期|时间))"), r"\2为\1"),
    # 讨论了《A》是否推迟至D施行的问题, 决定
    (re.compile(rf"(?:讨论|研究|审议|商议)了?({M})是否[^，]*，"), r"\1，"),
    (
        re.compile(rf"(?<={M}){TAKING}(?:准备|条件|基础)(?:不足|不够|尚?不充分|尚?不成熟)"),
        "不具备施行条件",
    ),
    # 将晚于原定日期施行
    (
        re.compile(
            rf"(?:晚|迟)于原[定来先]?的?(?:{TAKING}?(?:日期|时间)|计划)(?={TAKING}(?:[，。；]|$))"
        ),
        "推迟",
    ),
    # 暂定D施行, 现定于D施行
    (re.compile(rf"暂定(?=[于在]?{D}起?{TAKING}，现)"), "原定"),
    # 施行日期有误, 正确日期为D
    (re.compile(rf"(?<=有误)，正确的?(?:{TAKING}?(?:日期|时间))?[为是](?={D})"), "，应更正为"),
    # D应为D
    (re.compile(rf"(?<={D})应当?[为是](?={D})"), "更正为"),
    # 《A》设三个月过渡期, 期满后自D起施行
    (
        re.compile(
            rf"(?<={M})[^，的{D[1:-1]}]{{0,3}}[一二三四五六七八九十两半\d]+多?个?[多半]?[年月周天日]的?(?:缓冲|过渡|宽限|准备)期，"
            rf"(?:(?:缓冲|过渡|宽限|准备)?期(?:届?满|结束|过)之?后，?)?"
            rf"(?=(?:自|从|于)?{D}起?(?:正式)?{TAKING}(?:[，。；]|$))"
        ),
        "延期，",
    ),
    (
        re.compile(
            rf"(?<={M})在(?:正式)?{TAKING}前(?:增加|增设|设置|设立)[^，]*(?:缓冲|过渡|宽限|准备)期，"
        ),
        "延期，",
    ),
    # 附则第二项中"自D起施行"
    (
        re.compile(
            rf"(?<=附则)第.{{1,3}}[项款](?=中?的?[自从]{D}起{TAKING}(?:修?改|调整|变更|更正|应))"
        ),
        "",
    ),
    (re.compile(rf"(暂缓|暂停|暂不|停止|推迟)(?:组织|启动|开展|安排|予以)(?={TAKING})"), r"\1"),
    (re.compile(r"再行(?=推迟|延期|延后|顺延|调整|变更|提前)"), "再次"),
    (
        re.compile(
            rf"(?P<f>{TAKING}(?:日期|时间))?(?:(?:变更|调整|更改|修改)情况)?(?:如下)?[：，]?"
            rf"(?P<c>变更|调整|更改|修改|延期|推迟)前(?:的?(?P<g>{TAKING}(?:日期|时间)))?[为是：]?(?P<a>{D})[，；、]"
            rf"(?P=c)后(?:的?{TAKING}(?:日期|时间))?[为是：]?(?P<b>{D})"
        ),
        lambda found: f"{found['f'] or found['g'] or ''}由{found['a']}调整为{found['b']}",
    ),
)


def _place_before(shape: str) -> str | None:
    found = _PLACE.search(re.split(r"[，。：；]", shape)[-1])
    place = found.group("place") if found else None
    return None if place is None or _NO_PLACE.search(place) else place
