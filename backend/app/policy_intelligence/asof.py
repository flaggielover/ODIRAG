"""Parse the point in time a question asks about.

``parse_as_of`` recognises

* explicit dates: "截至2024年11月1日", "2024年11月1日时", "在2024-11-01";
* months: "2024年11月" -> the whole month (start and end differ, so a status
  that changes inside the month is reported as uncertain by the caller);
* "现在/目前/当前/现行/今天": the caller's reference date, which must be
  passed in; without it the as-of date stays unknown instead of guessing.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date
from enum import StrEnum

_FULL = re.compile(
    r"(?P<prefix>截至|截止到?|到|在|于)?\s*(?P<y>\d{4})\s*(?:年|-|/|\.)\s*(?P<m>\d{1,2})\s*"
    r"(?:月|-|/|\.)\s*(?P<d>\d{1,2})\s*日?"
)
_MONTH = re.compile(r"(?P<y>\d{4})\s*年\s*(?P<m>\d{1,2})\s*月(?!\s*\d{1,2}\s*日)")
_NOW = re.compile(r"现在|目前|当前|现行|今天|眼下|如今")


class AsOfKind(StrEnum):
    DATE = "date"
    MONTH = "month"
    NOW = "now"
    NONE = "none"


@dataclass(frozen=True, slots=True)
class AsOf:
    kind: AsOfKind
    start: date | None
    end: date | None
    quote: str | None = None
    note: str | None = None

    @property
    def exact(self) -> date | None:
        return self.start if self.start is not None and self.start == self.end else None


def parse_as_of(question: str, *, reference: date | None = None) -> AsOf:
    match: re.Match[str] | None
    dated: list[tuple[re.Match[str], date]] = []
    for match in _FULL.finditer(question):
        try:
            day = date(int(match.group("y")), int(match.group("m")), int(match.group("d")))
        except ValueError:
            continue
        dated.append((match, day))
    if dated:
        # "截至/在/到 DATE" marks the as-of point; otherwise the first date is used
        prefixed = [item for item in dated if item[0].group("prefix")]
        match, day = (prefixed or dated)[0]
        note = None if len(dated) == 1 else "问题中有多个日期"
        return AsOf(AsOfKind.DATE, day, day, match.group(0).strip(), note)
    if match := _MONTH.search(question):
        year, month = int(match.group("y")), int(match.group("m"))
        if 1 <= month <= 12:
            last = calendar.monthrange(year, month)[1]
            return AsOf(
                AsOfKind.MONTH,
                date(year, month, 1),
                date(year, month, last),
                match.group(0),
                "只给出月份：月初与月末状态不同时须说明不确定",
            )
    if match := _NOW.search(question):
        if reference is None:
            return AsOf(AsOfKind.NOW, None, None, match.group(0), "未提供参考日期，无法确定“现在”")
        return AsOf(AsOfKind.NOW, reference, reference, match.group(0))
    return AsOf(AsOfKind.NONE, None, None)
