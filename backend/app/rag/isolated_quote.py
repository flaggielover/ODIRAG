"""Extract one intact sentence only when the whole passage is accounted for."""

from __future__ import annotations

import re

from app.policy_intelligence.extraction import parse_calendar_date
from app.rag.output_safety import inspect_model_output
from app.rag.timing import policy_timing
from app.rag.untrusted_content import screen_text
from app.retrieval.models import RetrievalHit

_QUERY = re.compile(
    r"(?:[0-9]{4}年(?:以前|之前|以后|之后)发布的)?《(?P<title>[一-鿿]{4,64})》"
    r"(?P<request>[一-鿿]{3,48})[？?]?"
)
_LABEL = r"每(?:户|人|亩)(?P<item>[一-鿿]{2,18}(?:补助|补贴))标准"
_AMOUNT = re.compile(rf"(?P<label>{_LABEL})为[1-9][0-9]{{0,8}}元。")
_DATE = r"(?P<day>[0-9]{4}年[0-9]{1,2}月[0-9]{1,2}日)"
_DEADLINE = re.compile(rf"申请截止日期为{_DATE}。")
_START = re.compile(
    rf"(?:第[一二三四五六七八九十百]{{1,6}}条 ?)?本(?P<kind>办法|规定|细则)自{_DATE}起施行。"
)


def _requests(sentence: str, hit: RetrievalHit) -> tuple[str, tuple[str, ...]] | None:
    if (amount := _AMOUNT.fullmatch(sentence)) and hit.title.endswith(amount["item"] + "办法"):
        return "amount", (amount["label"] + "是多少",)
    if (deadline := _DEADLINE.fullmatch(sentence)) and parse_calendar_date(deadline["day"]):
        return "deadline", ("申请什么时候截止", "申请截止日期是什么时候")
    if (
        (start := _START.fullmatch(sentence))
        and hit.title.endswith(start["kind"])
        and policy_timing(hit).supported
    ):
        return "start", ("什么时候开始适用", "何时施行", "施行日期是什么时候")
    return None


def _independent_sentence(hit: RetrievalHit, request: str) -> str | None:
    # A second occurrence can be a condition or another version. Unknown
    # content anywhere (including outside the visible quote) bars selection.
    seen: set[str] = set()
    selected = None
    for part in hit.content[:-1].split("。"):
        sentence = part.strip() + "。"
        match = _requests(sentence, hit)
        if not match or match[0] in seen:
            return None
        seen.add(match[0])
        if request in match[1]:
            selected = sentence
    return selected


def isolated_quote(query: str, hit: RetrievalHit, visible: str) -> str:
    """Never extend an earlier quote or change a decision on source eligibility."""
    match = _QUERY.fullmatch(query)
    if not match or match["title"] != hit.title:
        return visible
    text = hit.content
    if len(text) > 256 or not text.endswith("。") or text.count("。") not in (2, 3):
        return visible
    original = hit.title + "\n" + text
    screened = screen_text(original.replace("【", "\n").replace("[", "\n"))
    if screened.suspicious or "role_line_prefix" in screened.kinds:
        return visible
    if not inspect_model_output(original, ()).safe:
        return visible
    selected = _independent_sentence(hit, match["request"])
    return selected if selected and selected in visible and selected in text else visible
