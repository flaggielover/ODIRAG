"""Boundaries for challenging an original with a later local notice."""

from __future__ import annotations

import re

_BREAK = re.compile(r"[。；;]")
_FOLLOW_UP = re.compile(
    r"(?:该|具体|有关|相关|其他|后续)(?:事项|事宜|安排)(?:将)?另行(?:公布|通知|发布)"
)
_AMOUNT = r"[0-9]{1,9}元"
_DAY = r"[0-9]{4}年[0-9]{1,2}月[0-9]{1,2}日"
_ACTION = r"(?:调整为|变更为|改为|推迟至|延长至)"
_SUBSTITUTION = re.compile(
    rf"[一-鿿]{{2,30}}由(?:{_AMOUNT}{_ACTION}{_AMOUNT}|{_DAY}{_ACTION}{_DAY})"
)


def challenge_sections(text: str) -> list[str]:
    """Split a compact notice without its terminal full stop, for vetoes only.

    A single generic announcement about future arrangements carries no new
    subject or value. Isolate it only after a complete, independently titled
    old-to-new transition. The caller still checks provenance, title, field,
    dates and polarity. Never rewrite evidence, quotations or positive support.
    """
    parts = _BREAK.split(text)
    if len(parts) != 2 or not _FOLLOW_UP.fullmatch(parts[1]):
        return parts
    _, close, body = parts[0].partition("》")
    if close and parts[0].count("《") == 1 and _SUBSTITUTION.fullmatch(body):
        return parts[:1]
    return parts
