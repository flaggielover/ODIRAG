"""Select contiguous original sentences only when the whole passage is accounted for."""

from __future__ import annotations

import re

from app.policy_intelligence.extraction import parse_calendar_date
from app.rag.output_safety import inspect_model_output
from app.rag.timing import policy_timing
from app.rag.untrusted_content import screen_text
from app.retrieval.models import RetrievalHit

_OWNER = r"(?:[0-9]{4}年(?:以前|之前|以后|之后)发布的)?《(?P<title>[一-鿿]{4,64})》"
_ENUMERATION = re.compile(
    _OWNER + r"(?:有哪些[？?]|[，,]?)请列出(?P<fields>[一-鿿、]{2,48})[。？?]?"
)
_SEPARATOR = re.compile(r"以及|和|与|及|、")
_QUERY = re.compile(_OWNER + r"(?P<request>[一-鿿]{3,48})[？?]?")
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


def _safe_source(hit: RetrievalHit) -> bool:
    text = hit.content
    if len(text) > 256 or not text.endswith("。") or text.count("。") not in (2, 3):
        return False
    original = hit.title + "\n" + text
    screened = screen_text(original.replace("【", "\n").replace("[", "\n"))
    if screened.suspicious or "role_line_prefix" in screened.kinds:
        return False
    return inspect_model_output(original, ()).safe


def _passage(hit: RetrievalHit) -> dict[str, tuple[str, tuple[str, ...]]]:
    # Account for every sentence, including content outside the quote window.
    # Repeated fields may describe a new version or a condition on the first.
    facts: dict[str, tuple[str, tuple[str, ...]]] = {}
    if not _safe_source(hit):
        return facts
    for part in hit.content[:-1].split("。"):
        sentence = part.strip() + "。"
        match = _requests(sentence, hit)
        if not match or match[0] in facts:
            return {}
        facts[match[0]] = (sentence, match[1])
    return facts


def enumerated_quote(query: str, hit: RetrievalHit, window: str) -> str | None:
    """Select only a contiguous, fully requested span before date-only cropping."""
    match = _ENUMERATION.fullmatch(query)
    if not match or match["title"] != hit.title:
        return None
    labels = _SEPARATOR.split(match["fields"])
    if not 1 <= len(labels) <= 3 or len(set(labels)) != len(labels):
        return None
    requested = set(labels)
    facts = _passage(hit)
    selected = []
    for name, (sentence, _) in facts.items():
        label = _field_label(name, sentence)
        if label in requested:
            selected.append(sentence)
    if len(selected) != len(requested):
        return None
    # Never join around an omitted clause, even if each component is visible.
    block = "".join(selected)
    return block if block in hit.content and block in window else None


def _field_label(name: str, sentence: str) -> str:
    if name == "amount":
        return "补贴标准" if "补贴标准为" in sentence else "补助标准"
    return "申请截止日期" if name == "deadline" else "施行日期"


def isolated_quote(query: str, hit: RetrievalHit, visible: str) -> str:
    """Never extend an earlier quote or change a decision on source eligibility."""
    match = _QUERY.fullmatch(query)
    if not match or match["title"] != hit.title:
        return visible
    for sentence, requests in _passage(hit).values():
        if match["request"] in requests and sentence in visible and sentence in hit.content:
            return sentence
    return visible
