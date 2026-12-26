"""Offline page decisions for already classified slots. Never authorize release."""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import asdict, dataclass
from typing import Literal

READABLE = {"native", "ocr"}
MISSING = {"unread", "low-page", "low-word", "amount", "reference", "empty", "timeout"}
INTENTS = {
    "quote",
    "amount",
    "deadline",
    "current",
    "sum",
    "cross-page",
    "negative",
    "complete",
}
Decision = Literal["abort", "refuse", "normal", "excerpt"]


@dataclass(frozen=True)
class Page:
    number: int
    state: str
    text: str
    mean: float | None = None
    word: float | None = None
    fields_checked: bool | None = None


@dataclass(frozen=True)
class Report:
    original: str
    job: str
    version: str
    pages: tuple[Page, ...]


@dataclass(frozen=True)
class Source:
    """Independent dispatch record and existing parser preflight result."""

    original: str
    job: str
    page_count: int
    intact: bool
    within_budget: bool
    receipt: str


@dataclass(frozen=True)
class Trust:
    """External active receipt and independently loaded index generations."""

    active: str
    lexical: str
    vector: str
    authorized: bool
    evidence_ok: bool


@dataclass(frozen=True)
class Request:
    page: int
    intent: str
    trial: bool
    can_warn: bool


@dataclass(frozen=True)
class Quote:
    snapshot: str
    page: int
    start: int
    text: str


@dataclass(frozen=True)
class Audit:
    """Private to the offline comparator, never returned as a user message."""

    status: str
    readable: tuple[int, ...]
    missing: tuple[int, ...]
    decision: Decision
    cited: tuple[int, ...]
    notice: tuple[int, ...]


@dataclass(frozen=True)
class Visible:
    text: str
    missing: tuple[int, ...]
    citation: Quote | None


@dataclass(frozen=True)
class Result:
    audit: Audit
    visible: Visible
    release_authorized: Literal[False] = False


def fingerprint(report: Report) -> str:
    data = json.dumps(
        asdict(report),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(data.encode()).hexdigest()


def _score(value: float | None) -> bool:
    return (
        type(value) in (int, float)
        and value is not None
        and 0.85 <= value <= 1
        and math.isfinite(value)
    )


def _valid_page(page: Page, n: int) -> bool:
    if type(page.number) is not int or page.number != n:
        return False
    if type(page.text) is not str or type(page.state) is not str:
        return False
    if "\f" in page.text or "\x00" in page.text:
        return False
    if page.state == "ocr":
        return (
            bool(page.text.strip())
            and _score(page.mean)
            and _score(page.word)
            and page.mean is not None
            and page.word is not None
            and page.word <= page.mean
            and page.fields_checked is True
        )
    if any(v is not None for v in (page.mean, page.word, page.fields_checked)):
        return False
    if page.state == "native":
        return bool(page.text.strip())
    return (page.state == "blank" or page.state in MISSING) and page.text == ""


def _intact(source: Source, report: Report) -> bool:
    if source.intact is not True or source.within_budget is not True:
        return False
    if type(source.page_count) is not int or not 1 <= source.page_count <= 50:
        return False
    if source.original != report.original or source.job != report.job:
        return False
    if not all(
        isinstance(x, str) and re.fullmatch("[0-9a-f]{64}", x)
        for x in (report.original, report.job, report.version)
    ):
        return False
    return (
        isinstance(report.pages, tuple)
        and len(report.pages) == source.page_count
        and all(
            isinstance(p, Page) and _valid_page(p, n)
            for n, p in enumerate(report.pages, 1)
        )
    )


def _bound(
    request: Request, quote: Quote, report: Report, readable: tuple[int, ...]
) -> bool:
    if type(request.page) is not int or request.page not in readable:
        return False
    if type(quote.page) is not int or quote.page != request.page:
        return False
    if type(quote.start) is not int or quote.start < 0:
        return False
    text = report.pages[request.page - 1].text
    return (
        type(quote.text) is str
        and bool(quote.text.strip())
        and text.startswith(quote.text, quote.start)
    )


def _render(
    status: str,
    readable: tuple[int, ...],
    missing: tuple[int, ...],
    action: Decision = "refuse",
    notice: tuple[int, ...] = (),
    citation: Quote | None = None,
) -> Result:
    cited = (citation.page,) if citation else ()
    record = Audit(status, readable, missing, action, cited, notice)
    warning = (
        "附件不完整，第" + "、".join(map(str, notice)) + "页未核实。" if notice else ""
    )
    if citation is None:
        text = warning + "无法提供已核实的答复。"
    elif action == "excerpt":
        text = (
            f"{warning}仅摘录第{citation.page}页原文，不能确认现行结论。{citation.text}"
        )
    else:
        # 'normal' only mirrors the supplied upstream evidence decision.
        text = citation.text
    return Result(record, Visible(text, notice, citation))


def _status(readable: tuple[int, ...], missing: tuple[int, ...]) -> str:
    if not readable:
        return "failed"
    return "partial" if missing else "complete"


def _eligible(
    trust: Trust,
    request: Request,
    quote: Quote,
    report: Report,
    readable: tuple[int, ...],
) -> bool:
    if type(request.trial) is not bool or type(request.intent) is not str:
        return False
    return (
        trust.evidence_ok is True
        and request.intent in INTENTS
        and _bound(request, quote, report, readable)
    )


def decide(
    source: Source, report: Report, trust: Trust | None, request: Request, quote: Quote
) -> Result:
    """One already authorized candidate at most. Only visible can be displayed."""
    if not _intact(source, report):
        return _render("invalid", (), ())
    try:
        if fingerprint(report) != source.receipt:
            return _render("invalid", (), ())
    except UnicodeError:
        return _render("invalid", (), ())
    readable = tuple(p.number for p in report.pages if p.state in READABLE)
    missing = tuple(p.number for p in report.pages if p.state in MISSING)
    status = _status(readable, missing)
    if trust is None:
        return _render(status, readable, missing, "abort")
    if trust.authorized is not True:
        return _render(status, readable, missing)
    if not (
        source.receipt
        == trust.active
        == trust.lexical
        == trust.vector
        == quote.snapshot
    ):
        return _render(status, readable, missing)
    valid = _eligible(trust, request, quote, report, readable)
    if status == "complete" and valid:
        return _render(status, readable, missing, "normal", citation=quote)
    if request.trial is not True or request.can_warn is not True:
        return _render(status, readable, missing)
    if valid and request.intent == "quote":
        return _render(status, readable, missing, "excerpt", missing, quote)
    return _render(status, readable, missing, notice=missing)
