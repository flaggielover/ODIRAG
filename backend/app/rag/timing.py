"""Narrow policy commencement evidence for chat, without inferring current legal status."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from app.policy_intelligence.extraction import (
    PolicyFactExtractor,
    date_pattern,
    parse_calendar_date,
)
from app.retrieval import RetrievalHit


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
_WHEN = re.compile(r"什么时候|何时|日期|时间|哪天|哪日|期限|从何时")
_STOP = re.compile(
    r"暂缓|暂不|尚不|暂停|延期|推迟|延后|并非|不是自|不再|不予|原定|废止|失效|撤销|作废|尚未|待定|草案|征求意见|拟自"
)
_CONDITION = re.compile(
    r"经.{1,16}(?:批准|同意)|批准后|通过后|同意后|备案后|满足|条件下|前提下|待.+后|如若|若|方可|视.+而定"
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


def asks_effective_date(question: str) -> bool:
    subject_free = re.sub(r"实施(?:细则|方案|办法|意见|条例)", "", question)
    return bool(_WHEN.search(subject_free) and _EVENT.search(subject_free))


def _subject_clause(sentence: str, title: str) -> str | None:
    """An omitted subject is allowed for a bare provision, not after a foreign topic."""
    clause = sentence
    explicit = f"《{title}》"
    if re.search(r"原《|旧《", clause):
        return None
    if clause.startswith(explicit):
        clause = clause[len(explicit) :]
    if _OTHER.search(clause) or "《" in clause:
        return None
    return clause


def timing_blocked(hit: RetrievalHit) -> bool:
    text = re.sub(r"\s+", "", hit.content)
    return bool(
        _STOP.search(hit.title + text)
        or hit.metadata.get("policy_status")
        in {"repealed", "expired", "suspended", "废止", "失效", "已废止"}
    )


def policy_timing(hit: RetrievalHit) -> Timing:
    # Our chat path has only retrieved passages. Never use publication metadata
    # to turn a relative rule into an absolute day.
    text = re.sub(r"\s+", "", hit.content)
    if timing_blocked(hit):
        return _UNKNOWN
    found: list[Timing] = []
    for sentence in re.split(r"[。；;！？]", text):
        if _CONDITION.search(sentence) and _EVENT.search(sentence):
            return Timing(TimingKind.CONDITIONAL)
        for i, part in enumerate(re.split(r"[，,]", sentence)):
            if i and not (_SELF.search(part) or part.startswith(f"《{hit.title}》")):
                continue
            if timing := _provision(part, hit):
                found.append(timing)
    return found[0] if len({t.values for t in found}) == 1 else _UNKNOWN


def _provision(sentence: str, hit: RetrievalHit) -> Timing | None:
    if not _EVENT.search(sentence):
        return None
    clause = _subject_clause(sentence, hit.title)
    if not clause:
        return None
    # Relative and labelled forms are accepted only for the policy itself
    # or an otherwise unqualified commencement provision.
    bare = _SELF.sub("", clause, count=1).lstrip("#：:")
    if field := _FIELD.fullmatch(bare):
        if day := parse_calendar_date(field["day"]):
            return Timing(TimingKind.ABSOLUTE, field[0], (day.isoformat(),))
        return None
    if interval := _RANGE.fullmatch(bare):
        start, end = (parse_calendar_date(interval[key]) for key in ("start", "end"))
        if start and end and start <= end:
            return Timing(TimingKind.INTERVAL, interval[0], (start.isoformat(), end.isoformat()))
        return None
    if relative := _RELATIVE.fullmatch(bare):
        return Timing(TimingKind.RELATIVE, relative[0], (relative[0],))
    # Same-width synonym keeps source offsets aligned. Reuse the policy
    # extractor for Chinese numerals, date validity, modality and subject.
    record = PolicyFactExtractor().extract(
        hit.document_id, clause.replace("实行", "施行"), title=hit.title
    )
    fact = record.get("effective_on")
    if fact is not None and len(fact.evidence) == 1:
        span = fact.evidence[0]
        return Timing(TimingKind.ABSOLUTE, clause[span.start : span.end], (fact.value.isoformat(),))
    elif record.get("conditional_effective_on"):
        return Timing(TimingKind.CONDITIONAL)
    return None


def timing_in_answer(answer: str, timing: Timing) -> bool:
    compact = re.sub(r"\s+", "", answer)
    if _STOP.search(compact) or _CONDITION.search(compact) or _OTHER.search(compact):
        return False
    if not _EVENT.search(compact) and re.search(r"截止|签署|印发|发布|公布", compact):
        return False
    dates = tuple(
        d.isoformat()
        for match in _CALENDAR.finditer(compact)
        if (d := parse_calendar_date(match[0]))
    )
    if timing.kind == TimingKind.RELATIVE:
        return timing.quote in compact and not re.search(r"年|月|\d{4}[-/]|暂缓|并非|延期", compact)
    return timing.supported and dates == timing.values
