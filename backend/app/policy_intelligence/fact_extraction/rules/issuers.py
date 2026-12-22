"""Issuing bodies, the signature date and the web page's publication time.

``issuers`` has five sources; ``assembly.FIELD_PRIORITY`` ranks them. The fourth
one, the body of a narrated event, is read in ``rules/events.py``.
"""

from __future__ import annotations

from app.policy_intelligence.fact_extraction.bodies import issuer_prefix, split_issuers
from app.policy_intelligence.fact_extraction.candidates import Candidate, FactView
from app.policy_intelligence.fact_extraction.context import ExtractionContext
from app.policy_intelligence.fact_extraction.patterns import (
    _HEADER_NOTICE,
    _ISSUER_VERB,
    _LEAD_NOTICE,
    _PAGE_PUBLISHED,
    _SIGNATURE_DATE,
)
from app.policy_intelligence.fact_extraction.values import match_date, normalize_title


def headers_and_signature(ctx: ExtractionContext, facts: FactView) -> list[Candidate]:
    return [*_notice_header(ctx), *_lead_header(ctx), *_signature(ctx)]


def issuer_verb_and_page(ctx: ExtractionContext, facts: FactView) -> list[Candidate]:
    return [*_issuer_verb(ctx), *_page_published(ctx)]


def _notice_header(ctx: ExtractionContext) -> list[Candidate]:
    """ "X关于印发《subject》": only the first such header is read."""

    for match in _HEADER_NOTICE.finditer(ctx.text[:600]):
        if normalize_title(match.group("t")) in ctx.mentions:
            found = issuer_prefix(ctx.text, match.start())
            if found is None:
                return []
            begin, issuers = found
            evidence = ctx.evidence(match, begin)
            return [Candidate("issuers", issuers, (evidence,), "notice_header_issuer")]
    return []


def _lead_header(ctx: ExtractionContext) -> list[Candidate]:
    match = _LEAD_NOTICE.search(ctx.text, 0, 240)
    found = issuer_prefix(ctx.text, match.start()) if match else None
    if match is None or found is None:
        return []
    begin, issuers = found
    if ctx.text[:begin].strip():  # only a text that opens with "X关于…"
        return []
    return [Candidate("issuers", issuers, (ctx.evidence(match, begin),), "lead_header_issuer")]


def _signature(ctx: ExtractionContext) -> list[Candidate]:
    """The last signature block: its bodies and the 成文日期."""

    signatures = [
        (found, match)
        for match in _SIGNATURE_DATE.finditer(ctx.text)
        if (found := issuer_prefix(ctx.text, match.start())) is not None
    ]
    if not signatures or ctx.kind == "interpretation":
        return []
    (begin, issuers), last = signatures[-1]
    signed = match_date(last)
    if signed is None:
        return []
    evidence = (ctx.evidence(last, begin),)
    return [
        Candidate(
            "signed_on",
            signed,
            evidence,
            "signature_date",
            "成文日期 in the signature block; not the 印发, 发布 or 公布 date",
            {"event": "成文"},
        ),
        Candidate("issuers", issuers, evidence, "signature_issuer"),
    ]


def _issuer_verb(ctx: ExtractionContext) -> list[Candidate]:
    """ "X印发/制定/出台了《subject》": only the first such statement is read."""

    for match in _ISSUER_VERB.finditer(ctx.text):
        if normalize_title(match.group("t")) in ctx.mentions:
            issuers = split_issuers(match.group("issuer"))
            if not issuers:
                return []
            return [Candidate("issuers", issuers, (ctx.evidence(match),), "issuer_verb")]
    return []


def _page_published(ctx: ExtractionContext) -> list[Candidate]:
    match = _PAGE_PUBLISHED.search(ctx.text)
    published = match_date(match) if match else None
    if match is None or published is None:
        return []
    return [
        Candidate(
            "page_published",
            published,
            (ctx.evidence(match),),
            "page_header",
            "publication time of the web page, not the issue date of the policy",
        )
    ]
