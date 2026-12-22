"""Shared timing values, field boundaries and clause-level predicates."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from enum import StrEnum

from app.policy_intelligence.extraction import (
    date_pattern,
    parse_calendar_date,
)
from app.rag.policy_names import (
    mentions,
    outside_instruments,
)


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


_ARTICLE = re.compile(r"^第[一二三四五六七八九十百零〇0-9]+条")
_NAMED = re.compile(r"《([^》]+)》")
_CESSATION = re.compile(r"废止|失效|作废|撤销|暂缓|延期|延后|推迟|暂停|中止|延至|顺延")
_INCIDENTAL = re.compile(
    r"截止|截至|申请期限|受理|补贴资格|申请资格|申报|项目|活动|处罚|期限届满|期满"
)
_CHANGE = re.compile(r"改为|调整|变更|修改|修订|顺延|改至|更正")
_RELATED_TITLE = re.compile(r"关于|通知|解释|修订|延期|废止|决定|解读")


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


def _parts(content: str) -> Iterator[str]:
    for raw in re.split(r"[。；;！？\n]", re.sub(r"[ \t\r]+", "", content)):
        if raw:
            yield _ITEM.sub("", raw)


def _notice_dependency(part: str) -> bool:
    """The bound policy's commencement depends on the notice itself."""
    text = _NAMED.sub("", part)
    return "本通知" in text and bool(_EVENT.search(text)) and not _CALENDAR.search(text)
