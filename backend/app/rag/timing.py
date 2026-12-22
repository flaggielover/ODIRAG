"""Direct policy facts and the final veto on an unsafe commencement answer."""

from __future__ import annotations

import re
from collections.abc import Sequence

from app.policy_intelligence.extraction import (
    PolicyFactExtractor,
    parse_calendar_date,
)
from app.rag.notice_events import notice_conflict
from app.rag.notice_relations import EventOwner as EventOwner
from app.rag.notice_scope import _NoticeScope as _NoticeScope
from app.rag.timing_syntax import (
    _ARTICLE,
    _CALENDAR,
    _CESSATION,
    _CHANGE,
    _CONDITION,
    _EVENT,
    _EVENT_FIELD,
    _FIELD,
    _INCIDENTAL,
    _NAMED,
    _OTHER,
    _RANGE,
    _RELATIVE,
    _SELF,
    _STOP,
    _UNKNOWN,
    _WHEN,
)
from app.rag.timing_syntax import Timing as Timing
from app.rag.timing_syntax import TimingKind as TimingKind
from app.retrieval import RetrievalHit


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


def introductory_subject(hit: RetrievalHit) -> str | None:
    """Only expand a self-reference when its document type matches the cited title."""
    match = _SELF.match(hit.content.lstrip())
    return match[0] if match and hit.title.strip().endswith(match[0][1:]) else None


def _foreign(part: str, title: str) -> bool:
    body = part.replace(f"《{title}》", "")
    return bool(_NAMED.search(body) or _OTHER.search(body) or _INCIDENTAL.search(body))


def _local_clauses(sentence: str, title: str) -> list[str]:
    """Carry a policy subject across commas only until another topic takes over."""
    result = []
    inherit = False
    for i, raw in enumerate(re.split(r"[，,]", sentence)):
        part = _ARTICLE.sub("", raw)
        if _foreign(part, title) and not part.startswith(("待", "经", "须经")):
            inherit = False
            continue
        explicit = bool(_SELF.match(part) or part.startswith(f"《{title}》"))
        if not i or explicit or inherit or _CONDITION.search(part):
            result.append(part)
        inherit = explicit or bool(_EVENT.search(part))
    return result


def _restricted(parts: list[str]) -> bool:
    """A dependent condition can precede or follow the effective clause."""
    event = any(_EVENT.search(part) for part in parts)
    for part in parts:
        if _CESSATION.search(part) or (_STOP.search(part) and _EVENT.search(part)):
            return True
        if event and (
            _CONDITION.search(part) or (_EVENT_FIELD.search(part) and _CHANGE.search(part))
        ):
            return True
    return False


def timing_blocked(hit: RetrievalHit) -> bool:
    return bool(
        _STOP.search(hit.title)
        or hit.metadata.get("policy_status")
        in {"repealed", "expired", "suspended", "废止", "失效", "已废止"}
    )


def policy_timing(hit: RetrievalHit) -> Timing:
    """Extract one unambiguous event, retaining an explicit veto for other chunks."""
    if timing_blocked(hit):
        return Timing(TimingKind.CONDITIONAL)
    found: list[Timing] = []
    for sentence in re.split(r"[。；;！？\n]", hit.content):
        parts = _local_clauses(re.sub(r"\s+", "", sentence), hit.title)
        if _restricted(parts):
            return Timing(TimingKind.CONDITIONAL)
        for part in parts:
            if timing := _provision(part, hit):
                found.append(timing)
    if not found:
        return _UNKNOWN
    if len({t.values for t in found}) != 1:
        return Timing(TimingKind.CONDITIONAL)
    return found[0]


def timing_conflict(pool: Sequence[RetrievalHit], context: Sequence[RetrievalHit]) -> bool:
    """Check the complete retrieved context before restricting support to direct facts."""
    facts = [(h, policy_timing(h)) for h in pool]
    if any(t.kind == TimingKind.CONDITIONAL for _, t in facts):
        return True
    direct = [(h, t) for h, t in facts if t.supported]
    if len({t.values for _, t in direct}) > 1:
        return True
    return any(notice_conflict(h, t, context) for h, t in direct)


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
