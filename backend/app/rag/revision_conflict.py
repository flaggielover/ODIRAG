"""Veto conflicting evidence. Do not choose a new value or resolve policy history."""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from datetime import date
from decimal import Decimal

from app.rag.timing import policy_timing, timing_conflict
from app.retrieval.models import RetrievalHit

_AMOUNT = re.compile(r"金额|补助标准|补贴标准|多少钱|多少万?元")
_LIMIT = re.compile(r"截止|截至|申请期限|申报期限")
_MONEY = re.compile(r"(\d{1,16}(?:\.\d+)?)(亿|万|千)?元")
_SCALE = {"亿": 100000000, "万": 10000, "千": 1000, None: 1}
_DATE = re.compile(r"(\d{4})[年./-](\d{1,2})[月./-](\d{1,2})日?")
_APPLICATION = re.compile(r"截止|截至|受理|申请|申报")
_CHANGE = re.compile(
    r"调[整高低]|变更|修改|提高|上调|下调|降低|改为|延[长期至后]|提前|顺延|推迟|另行"
)
_UNASSERTED = re.compile(
    r"拟|建议|草案|征求意见|不属实|不实|谣言|失实|不变|并非|并未|不予|暂不|未(?:作|予以)?(?:调整|变更|修改|提高|延长)"
)
_BASIS = re.compile(r"(?:根据|依据|参照|按照|依照)$")
_OTHER_ACCOUNT = re.compile(r"培训经费|管理费|预算总额|罚款|违约金")
_OTHER_TOPIC = re.compile(r"申请|受理|申报|培训|项目|对象|范围|条件|资格|材料|部门")
_HISTORY = re.compile(r"(?:调整|变更|修订|修改)前")


# Only a stand-alone denial can retract the immediately preceding claim.
# "Other terms remain unchanged" and denials about other topics must not.
_RETRACTION = re.compile(
    r"(?:(?:该|此|这一|上述)?(?:说法|消息|传言|表述|信息))?(?:并)?(?:不属实|失实|不实|(?:系|是|纯属)谣言)"
)


def _published(hit: RetrievalHit) -> date | None:
    try:
        return date.fromisoformat(str(hit.metadata.get("publish_date"))[:10])
    except ValueError:
        return None


def _relevant(fact: RetrievalHit, notice: RetrievalHit) -> bool:
    if notice.document_id == fact.document_id:
        return False
    old, new = _published(fact), _published(notice)
    # Tied or unknown publication order cannot justify ignoring a conflict.
    return old is None or new is None or old <= new


# Only a predicate without its own subject may borrow the preceding field.
_CONNECTIVE = re.compile(r"(?:经(?:研究|审议|讨论)(?:决定|同意)?|决定|现决定)")
_ADVERBIAL = re.compile(r"(?:现|后|再|已|将|决定|统一|一律|现决定|现将|由|从|自)?")


def _continuation(clause: str) -> bool:
    change = _CHANGE.search(clause)
    if not change:
        return False
    prefix = _DATE.sub("", clause[: change.start()], count=1)
    return bool(_ADVERBIAL.fullmatch(prefix))


def _claims(body: str) -> Iterator[str]:
    """Keep an application subject across commas, never across a new topic."""
    clauses = [part for part in re.split("[，,]", body) if part]
    subject = ""
    for i, clause in enumerate(clauses):
        following = clauses[i + 1] if i + 1 < len(clauses) else ""
        if _UNASSERTED.search(clause) or _RETRACTION.fullmatch(following):
            subject = ""
            continue
        application = _APPLICATION.search(clause)
        if application:
            subject = application[0]
        elif subject and not _CONNECTIVE.fullmatch(clause):
            # Carry only the field name, never an earlier date or amount.
            if _continuation(clause):
                clause = subject + clause
            subject = ""
        yield clause


def _statements(content: str, title: str) -> Iterator[str]:
    """Bound ownership to the named instrument, not the whole notice."""
    text = "".join(content.split())
    for sentence in re.split(r"[。；;！？]", text):
        before, found, rest = sentence.partition(title)
        if not found or _BASIS.search(before.removesuffix("《")) or _UNASSERTED.search(before):
            continue
        if "《" in before and not before.endswith("《"):
            continue
        # Do not borrow values from a following instrument or treat a
        # different (longer) quoted title as a reference to this one.
        if before.endswith("《") and not rest.startswith("》"):
            continue
        body = rest.removeprefix("》").partition("《")[0]
        yield from _claims(body)


def _money(text: str) -> list[Decimal]:
    return [Decimal(m[1]) * _SCALE[m[2]] for m in _MONEY.finditer(text)]


def _dates(text: str) -> list[tuple[int, int, int]]:
    return [(int(m[1]), int(m[2]), int(m[3])) for m in _DATE.finditer(text)]


def _contradicts(body: str, statement: str, money: bool) -> bool:
    if money:
        if _OTHER_ACCOUNT.search(statement):
            return False
        amounts = _money(statement)
        if amounts:
            return set(_money(body)) != {amounts[-1]}
        return bool(_AMOUNT.search(statement) and _CHANGE.search(statement))
    if not _APPLICATION.search(statement):
        return False
    days = _dates(statement)
    if days:
        return set(_dates(body)) != {days[-1]}
    return bool(_CHANGE.search(statement))


def _veto(question: str, title: str, fact: RetrievalHit, context: Sequence[RetrievalHit]) -> bool:
    money = bool(_AMOUNT.search(question))
    if money or _LIMIT.search(question):
        if _HISTORY.search(question):
            return False
        return any(
            _contradicts("".join(fact.content.split()), statement, money)
            for notice in context
            if _relevant(fact, notice)
            for statement in _statements(notice.content, title)
        )
    # Look at the evidence for the named document, not the wording or
    # word order of the question. A separate process has its own dates.
    if _OTHER_TOPIC.search(question) or not policy_timing(fact).supported:
        return False
    return timing_conflict([fact], context)


def revised_fact(
    aspect: str, hits: Sequence[RetrievalHit], context: Sequence[RetrievalHit]
) -> bool:
    text = "".join(aspect.split())
    for hit in hits:
        title = "".join(hit.title.split()).strip("《》")
        if len(title) < 3 or title not in text:
            continue
        question = text.replace(f"《{title}》", "").replace(title, "").strip("，,")
        if _veto(question, title, hit, context):
            return True
    return False
