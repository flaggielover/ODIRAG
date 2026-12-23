"""How long the subject is valid: its period, a stated expiry, or a nominal window.

PI-2 (S1): when the subject states both a period and an expiry, the two are compared.
They may differ by a counting convention; beyond ``VALIDITY_MARGIN_DAYS`` they
contradict each other, which is recorded as ``validity_inconsistent``.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

from app.policy_intelligence.fact_extraction.binding import SubjectBinder, SubjectBinding
from app.policy_intelligence.fact_extraction.candidates import Candidate, DatedStatement, FactView
from app.policy_intelligence.fact_extraction.context import ExtractionContext
from app.policy_intelligence.fact_extraction.patterns import (
    _EXTENDED,
    _NOT_EXTENDED,
    _UNREAD_TERM,
    _VALID_UNTIL,
    _VALIDITY,
    _WRITTEN_UNTIL,
)
from app.policy_intelligence.fact_extraction.resolution import settle
from app.policy_intelligence.fact_extraction.terms import TermHolders
from app.policy_intelligence.fact_extraction.values import (
    VALIDITY_MARGIN_DAYS,
    add_period_minus_one_day,
    cn_number,
    match_date,
)
from app.policy_intelligence.models import Evidence, FactStatus, PolicyFact

TERM_NOT_UNDERSTOOD = "term_not_understood"
_OF_A_THING = re.compile(r"\s*(?:以[上下内外])?的(?!\s*$)")  # "有效期三年的许可证"


def validity(ctx: ExtractionContext, facts: FactView) -> list[Candidate]:
    holders = TermHolders(ctx, SubjectBinder.of(ctx, facts))
    own, unattributed, read = _terms(holders)
    candidates = _period(ctx, own[_VALIDITY])
    candidates.extend(_unattributed(ctx, unattributed) or _not_understood(ctx, holders, read))
    candidates.extend(_extended(ctx, holders, read))
    expiry = settle(
        "expires_on",
        [
            DatedStatement(until, ctx.evidence(match), "valid_until")
            for match in own[_VALID_UNTIL]
            if (until := match_date(match))
        ],
    )
    if expiry is not None:
        candidates.append(expiry)
        if expiry.name != "expires_on":  # its own statements already disagree
            return candidates
    known = {item.name: item.as_fact() for item in candidates}
    if (effective := facts.get("effective_on")) is not None:
        known["effective_on"] = effective
    if (derived := derived_validity(known)) is not None:
        candidates.append(derived)
    return candidates


def _terms(
    holders: TermHolders,
) -> tuple[dict[re.Pattern[str], list[re.Match[str]]], list[re.Match[str]], set[int]]:
    """The policy's own terms by pattern, those that may be of something else, and where
    a term with its length or end was read, whoever it belongs to."""

    own: dict[re.Pattern[str], list[re.Match[str]]] = {}
    unattributed: list[re.Match[str]] = []
    read: set[int] = set()
    for pattern in (_VALIDITY, _VALID_UNTIL, _WRITTEN_UNTIL):
        found = own.setdefault(pattern, [])
        for match, holder in holders.owned(pattern):
            if pattern is not _VALIDITY or _duration(match):
                read.add(match.start())
            if holder is SubjectBinding.SELF:
                found.append(match)
            elif holder is SubjectBinding.UNKNOWN:
                unattributed.append(match)
    return own, unattributed, read


def derived_validity(facts: Mapping[str, PolicyFact]) -> Candidate | None:
    """What commencement and period say about the end: a nominal window, or that it
    contradicts the stated expiry. Also applied to records merged from several documents."""

    effective, period = facts.get("effective_on"), facts.get("validity_period")
    if effective is None or period is None:
        return None
    window = _nominal_window(effective, period)
    expiry = facts.get("expires_on")
    if expiry is None:
        return window
    nominal_end = window.value["nominal_end"]
    if abs((expiry.value - nominal_end).days) <= VALIDITY_MARGIN_DAYS:
        return None
    return Candidate(
        "validity_inconsistent",
        {"nominal_end": nominal_end, "expires_on": expiry.value},
        (*window.evidence, *expiry.evidence),
        "period_contradicts_expiry",
        "commencement plus period and the stated expiry give different ends; none is chosen",
        window.attributes,
        FactStatus.UNKNOWN,
    )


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


def _unattributed(ctx: ExtractionContext, found: list[re.Match[str]]) -> list[Candidate]:
    """WP-POL (V3): a term that may be the policy's or that of something else."""

    stated = [match for match in found if match.re is not _VALIDITY or _duration(match)]
    if not stated:
        return []
    return [
        Candidate(
            "validity_unattributed",
            True,
            tuple(dict.fromkeys(ctx.evidence(match) for match in stated)),
            "term_without_clear_holder",
            "a term is stated, but not clearly for this policy; it is not used",
            status=FactStatus.UNKNOWN,
        )
    ]


def _not_understood(
    ctx: ExtractionContext, holders: TermHolders, read: set[int]
) -> list[Candidate]:
    """WP-POL (V2, V4): a term of the policy whose length is not given in words that are read.

    "有效期不超过六年", "执行期限延长两年": saying that the policy states no term would be
    wrong, and so would be any length. The end stays open.
    """

    found = [
        match
        for match in _UNREAD_TERM.finditer(ctx.text)
        if match.start() not in read
        and not _OF_A_THING.match(ctx.text, match.end())
        and holders.of(match.start()) is SubjectBinding.SELF
    ]
    if not found:
        return []
    return [
        Candidate(
            "validity_unattributed",
            True,
            tuple(dict.fromkeys(ctx.evidence(match) for match in found)),
            TERM_NOT_UNDERSTOOD,
            "the policy states a term, but not in words that give its length; it is not used",
            status=FactStatus.UNKNOWN,
        )
    ]


def _extended(ctx: ExtractionContext, holders: TermHolders, read: set[int]) -> list[Candidate]:
    """WP-POL (V2): the policy's own term goes on after its first end.

    "有效期三年" and then "期满后延长两年": the three years are not the end. A permission
    ("可以延长") extends nothing.
    """

    found = []
    for match in _EXTENDED.finditer(ctx.text):
        near = max(0, match.start() - 40)
        clause = max(near, *(ctx.text.rfind(m, near, match.start()) + 1 for m in "，,。；;\n"))
        if (
            match.start() in read
            or _NOT_EXTENDED.search(ctx.text, clause, match.end())
            or holders.of(match.start()) is not SubjectBinding.SELF
        ):
            continue
        found.append(ctx.evidence(match))
    if not found:
        return []
    return [
        Candidate(
            "validity_extended",
            True,
            tuple(dict.fromkeys(found)),
            "term_extended",
            "the policy's term is extended; the day on which it then ends is not derived",
            status=FactStatus.UNKNOWN,
        )
    ]


def _period(ctx: ExtractionContext, own: list[re.Match[str]]) -> list[Candidate]:
    """The validity period all of the subject's statements agree on, or a conflict."""

    found: list[tuple[tuple[int, int], Evidence]] = [
        (duration, ctx.evidence(match))
        for match in own
        if (duration := _duration(match)) is not None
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


def _nominal_window(effective: PolicyFact, period: PolicyFact) -> Candidate:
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
