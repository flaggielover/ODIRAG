"""Effect and expiry dates written in ways the strict patterns do not read.

PI-2 (S1, S2). "自2026年一月1日起施行", "有效期至2022年12月" or "有效期至新规定出台之日"
say something about the subject; dropping them made a disagreement between documents
look like agreement, and a stated expiry look like none. Each one is kept in
``effective_on_written`` or ``expires_on_written`` with the days it may mean, and
``merge`` weighs it against what the strict rules read.

They are separate facts on purpose: ``effective_on`` keeps its meaning for callers that
read a single record (``rag/timing.py``).
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from app.policy_intelligence.fact_extraction.binding import SubjectBinder
from app.policy_intelligence.fact_extraction.candidates import Candidate, FactView
from app.policy_intelligence.fact_extraction.context import ExtractionContext
from app.policy_intelligence.fact_extraction.patterns import (
    _EFFECTIVE,
    _VALID_UNTIL,
    _WRITTEN_EFFECTIVE,
    _WRITTEN_UNTIL,
)
from app.policy_intelligence.fact_extraction.values import match_date, read_written_date
from app.policy_intelligence.models import EffectModality


def written_dates(ctx: ExtractionContext, facts: FactView) -> list[Candidate]:
    binder = SubjectBinder.of(ctx, facts)
    effective = [
        match
        for match in _unread(ctx, binder, _EFFECTIVE, _WRITTEN_EFFECTIVE)
        if ctx.modality(match.end())[0] is EffectModality.DEFINITE
    ]
    until = list(_unread(ctx, binder, _VALID_UNTIL, _WRITTEN_UNTIL))
    return [
        _candidate(ctx, name, found)
        for name, found in (
            ("effective_on_written", effective),
            ("expires_on_written", until),
        )
        if found
    ]


def _unread(
    ctx: ExtractionContext,
    binder: SubjectBinder,
    strict: re.Pattern[str],
    written: re.Pattern[str],
) -> Iterator[re.Match[str]]:
    """The subject's statements that the strict pattern does not turn into a date."""

    read = {match.end() for match in strict.finditer(ctx.text) if match_date(match) is not None}
    for match in written.finditer(ctx.text):
        if match.end() not in read and binder.is_plainly_subject(match.start()):
            yield match


def _candidate(ctx: ExtractionContext, name: str, found: list[re.Match[str]]) -> Candidate:
    values = []
    for match in found:
        text = next(value for value in (match.group("when"), match.group("other")) if value)
        earliest, latest = read_written_date(text)
        values.append({"text": text, "earliest": earliest, "latest": latest})
    return Candidate(
        name,
        values,
        tuple(ctx.evidence(match) for match in found),
        "written_date",
        "not in the strict date notation; the days it may mean, none when it cannot be read",
    )
