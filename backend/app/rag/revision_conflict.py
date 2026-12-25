"""Veto direct revisions of a requested field without inferring the new answer."""

from __future__ import annotations

import re
from collections.abc import Sequence

from app.rag.timing import timing_conflict
from app.retrieval.models import RetrievalHit

# Only a question about the instrument itself can mean commencement.
# In particular, an application window can start on a different date.
_START = re.compile(
    r"(?:请问)?(?:是|从|自|现在|已经|是否|已|目前)*"
    r"(?:何时|什么时候|哪天|哪一天|几时|什么时间)?(?:起|开始|正式)*"
    r"(?:启用|适用|执行|施行|实施|生效|实行|开始)(?:了|吗|呢|没有)*[?？。]?$"
)
_AMOUNT = re.compile(r"金额|补助标准|补贴标准|多少钱|多少万?元")
_LIMIT = re.compile(r"截止|截至|申请期限|申报期限")
_MONEY_CHANGE = re.compile(
    r"(?:金额|补助标准|补贴标准|补助金额|补贴金额)"
    r"(?:由|从|原为)?(?:[0-9.]+[亿万]?元)?(?:调整|变更|修改|提高|上调|下调|降低|改)(?:为|至)"
)
_DATE_CHANGE = re.compile(
    r"(?:截止(?:日期|时间)?|申请期限|申报期限)"
    r"(?:(?:由|从)[0-9年月日./-]+)?(?:调整|变更|修改|提前|延期|延长|推迟|顺延|改)(?:为|至|到)"
)
_PREFIX = re.compile(r"^(?:现|决定|将|对|把)*")
_SUBJECT = re.compile(
    r"^(?:中|的|规定的)?(?:每[艘人户个台辆家])?(?:申请|申报|项目|补贴|补助|资金)?$"
)
_NEGATIVE = re.compile(r"^(?:暂不|未|不予|拟|建议)|不变$")


def _direct_change(text: str, target: str, field: re.Pattern[str]) -> bool:
    for clause in re.split(r"[。；;！？，,]", text):
        subject = _PREFIX.sub("", clause, count=1)
        for name in (f"《{target}》", target):
            if subject.startswith(name) and _changed(subject[len(name) :], field):
                return True
    return False


def _changed(rest: str, field: re.Pattern[str]) -> bool:
    match = field.search(rest)
    return bool(match and _SUBJECT.fullmatch(rest[: match.start()]) and not _NEGATIVE.search(rest))


def revised_fact(
    aspect: str, hits: Sequence[RetrievalHit], context: Sequence[RetrievalHit]
) -> bool:
    text = "".join(aspect.split())
    for hit in hits:
        title = "".join(hit.title.split()).strip("《》")
        if len(title) < 3 or title not in text:
            continue
        question = text.replace(f"《{title}》", "").replace(title, "").strip("，,")
        if _START.fullmatch(question) and timing_conflict([hit], context):
            return True
        if _field_changed(question, title, hit.document_id, context):
            return True
    return False


def _field_changed(question: str, title: str, owner: str, context: Sequence[RetrievalHit]) -> bool:
    for intent, change in ((_AMOUNT, _MONEY_CHANGE), (_LIMIT, _DATE_CHANGE)):
        if intent.search(question) and any(
            hit.document_id != owner and _direct_change("".join(hit.content.split()), title, change)
            for hit in context
        ):
            return True
    return False
