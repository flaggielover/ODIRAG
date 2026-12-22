"""Reading titles, calendar dates, numerals and periods. No document state."""

from __future__ import annotations

import calendar
import re
from datetime import date

from app.policy_intelligence.fact_extraction.patterns import (
    _CN_DIGIT,
    _CN_DIGITS,
    _WRITTEN_DATE,
    date_pattern,
)

# A nominal end (commencement + 有效期) depends on a counting convention and on which
# date the period runs from; dates this close to it are not decided.
VALIDITY_MARGIN_DAYS = 15
# the groups of ``patterns.written_day`` in use
WRITTEN_GROUPS = ("w", "wr", "wp", "wq")


def normalize_title(title: str) -> str:
    text = re.sub(r"\s+", "", title.strip("《》"))
    return text.replace("(", "（").replace(")", "）").replace("—", "-").replace("－", "-")


_CN_VALUE = {ch: (0 if ch in "〇零" else "一二三四五六七八九".index(ch) + 1) for ch in _CN_DIGIT}


def _cn_small(text: str) -> int:
    """一 .. 三十一 written with 十."""

    if "十" not in text:
        return _CN_VALUE.get(text, 0)
    tens, _, ones = text.partition("十")
    return (_CN_VALUE[tens] if tens else 1) * 10 + (_CN_VALUE[ones] if ones else 0)


_WRITTEN_PARTS = re.compile(r"([〇○◯零一二三四五六七八九]{4}|\d{4})[年\-./／．](.*)")


def _numeral(text: str) -> int:
    if text.isdigit():
        return int(text)
    return 1 if text in {"元", "正"} else _cn_small(text)


def read_written_date(text: str) -> tuple[date | None, date | None]:
    """The first and last day a written date may mean; no days when it names none.

    "2026年一月1日" is one day, "2022年12月" a month, "2022年底" its December, "2022年"
    and other parts of a year the year. An impossible date (2月30日) and a text without a
    date ("新规定出台之日") give ``(None, None)``.
    """

    compact = re.sub(r"\s+", "", text)
    parts = _WRITTEN_PARTS.fullmatch(compact)
    if parts is None or re.fullmatch(_WRITTEN_DATE, compact) is None:
        return None, None
    year = int("".join(ch if ch.isdigit() else str(_CN_VALUE.get(ch, 0)) for ch in parts[1]))
    if re.fullmatch(r"年?[底末]", parts[2]):
        return date(year, 12, 1), date(year, 12, 31)
    rest = re.sub(r"第?.季度$", "", parts[2])
    fields = re.findall(r"\d+|[元正]|[一二三四五六七八九十]+", rest)
    try:
        numbers = [_numeral(field) for field in fields]
        month = numbers[0] if numbers else None
        day = numbers[1] if len(numbers) > 1 else None
        first = date(year, 1 if month is None else month, 1 if day is None else day)
    except (ValueError, KeyError):
        return None, None
    if day is not None:
        return first, first
    last_month = 12 if month is None else month
    return first, date(year, last_month, calendar.monthrange(year, last_month)[1])


def match_date(match: re.Match[str]) -> date | None:
    groups = {name: value for name, value in match.groupdict().items() if value is not None}
    if written := next((groups[name] for name in WRITTEN_GROUPS if name in groups), None):
        return read_written_date(written)[0]
    try:
        for name, value in groups.items():
            kind = re.match(r"(c|i)?y(\w*)$", name)
            if kind is None:
                continue
            prefix, tag = kind.group(1) or "", kind.group(2)
            month, day = groups[f"{prefix}m{tag}"], groups[f"{prefix}d{tag}"]
            if prefix == "c":
                year = int("".join(str(_CN_VALUE[ch]) for ch in value))
                return date(year, _cn_small(month), _cn_small(day))
            return date(int(value), int(month), int(day))
    except (ValueError, KeyError):
        return None
    return None


def parse_calendar_date(value: str) -> date | None:
    """Parse one explicit calendar date with the same rules as policy extraction."""
    match = re.fullmatch(date_pattern(iso=True), value.strip())
    return match_date(match) if match else None


def add_years_minus_one_day(start: date, years: int) -> date:
    """``start`` plus ``years`` years minus one day (one counting convention)."""

    return add_period_minus_one_day(start, years, 0)


def add_period(start: date, years: int, months: int) -> date:
    """``start`` moved by ``years`` years and ``months`` months (day clipped to month end)."""

    total = start.month - 1 + months + 12 * years
    year, month = start.year + total // 12, total % 12 + 1
    return date(year, month, min(start.day, calendar.monthrange(year, month)[1]))


def add_period_minus_one_day(start: date, years: int, months: int) -> date:
    """Nominal last day of a period that counts the start day (start + period - 1 day).

    This is one counting convention, not a rule stated by the documents; callers
    must treat dates near it as uncertain (see ``VALIDITY_MARGIN_DAYS``).
    """

    return date.fromordinal(add_period(start, years, months).toordinal() - 1)


def cn_number(text: str) -> int | None:
    """1-99 written in Arabic or Chinese numerals (十二, 二十, 两)."""

    if text.isdigit():
        return int(text)
    values = {**_CN_DIGITS, "十": 10}
    if any(ch not in values for ch in text):
        return None
    if "十" not in text:
        return values[text] if len(text) == 1 else None
    tens, _, ones = text.partition("十")
    if len(tens) > 1 or len(ones) > 1:
        return None
    return (values[tens] if tens else 1) * 10 + (values[ones] if ones else 0)
