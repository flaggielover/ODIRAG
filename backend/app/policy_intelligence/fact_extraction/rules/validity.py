"""How long the subject is valid: its period, a stated expiry, or a nominal window."""

from __future__ import annotations

import re

from app.policy_intelligence.fact_extraction.binding import SubjectBinder
from app.policy_intelligence.fact_extraction.candidates import Candidate, DatedStatement, FactView
from app.policy_intelligence.fact_extraction.context import ExtractionContext
from app.policy_intelligence.fact_extraction.patterns import _VALID_UNTIL, _VALIDITY
from app.policy_intelligence.fact_extraction.resolution import settle
from app.policy_intelligence.fact_extraction.values import (
    add_period_minus_one_day,
    cn_number,
    match_date,
)
from app.policy_intelligence.models import Evidence, FactStatus, PolicyFact


def validity(ctx: ExtractionContext, facts: FactView) -> list[Candidate]:
    binder = SubjectBinder.of(ctx, facts)
    candidates = _period(ctx, binder)
    expiry = settle(
        "expires_on",
        [
            DatedStatement(until, ctx.evidence(match), "valid_until")
            for match in _VALID_UNTIL.finditer(ctx.text)
            if binder.is_subject(match.start()) and (until := match_date(match))
        ],
    )
    if expiry is not None:
        return [*candidates, expiry]
    period = next((item for item in candidates if item.name == "validity_period"), None)
    effective = facts.get("effective_on")
    if effective is not None and period is not None:
        candidates.append(_nominal_window(effective, period))
    return candidates


def _duration(match: re.Match[str]) -> tuple[int, int] | None:
    """(years, months) with months < 12, or None when no number is written or readable."""

    raw_years, raw_months = match.group("y"), match.group("m")
    if not (raw_years or raw_months):
        return None
    years = cn_number(raw_years) if raw_years else 0
    months = cn_number(raw_months) if raw_months else 0
    if years is None or months is None:
        return None
    months += 6 if match.group("half") else 0
    return years + months // 12, months % 12


def _period(ctx: ExtractionContext, binder: SubjectBinder) -> list[Candidate]:
    """The validity period all of the subject's statements agree on, or a conflict."""

    found: list[tuple[tuple[int, int], Evidence]] = [
        (duration, ctx.evidence(match))
        for match in _VALIDITY.finditer(ctx.text)
        if (duration := _duration(match)) is not None and binder.is_subject(match.start())
    ]
    if not found:
        return []
    durations = sorted({duration for duration, _ in found})
    evidence = tuple(item for _, item in found)
    if len(durations) > 1:
        return [
            Candidate(
                "validity_period_conflict",
                [{"years": years, "months": months} for years, months in durations],
                evidence,
                "statements_disagree",
                "the subject's validity periods disagree; none is chosen",
                status=FactStatus.UNKNOWN,
            )
        ]
    years, months = durations[0]
    candidates = [
        Candidate(
            "validity_period",
            {"years": years, "months": months},
            evidence,
            "validity_period",
            attributes={"raw": evidence[0].quote},
        )
    ]
    if months == 0:
        candidates.append(Candidate("validity_years", years, evidence, "validity_years"))
    return candidates


def _nominal_window(effective: PolicyFact, period: Candidate) -> Candidate:
    years, months = period.value["years"], period.value["months"]
    return Candidate(
        "validity_window",
        {
            "from": effective.value,
            "years": years,
            "months": months,
            "nominal_end": add_period_minus_one_day(effective.value, years, months),
        },
        effective.evidence + period.evidence,
        "effective_plus_period",
        "推算：生效日加有效期；原文未写明到期日，期间计算规则亦未写明",
        {"convention": "start day counted (start + period - 1 day); not verified"},
        FactStatus.DERIVED,
    )
