"""文号 bound to the subject."""

from __future__ import annotations

import re

from app.policy_intelligence.fact_extraction.candidates import Candidate, FactView
from app.policy_intelligence.fact_extraction.context import ExtractionContext
from app.policy_intelligence.fact_extraction.patterns import (
    _ANY_TITLE,
    _BRACKET_NUMBER,
    _HEADER_NOTICE,
    _NUMBER,
)
from app.policy_intelligence.fact_extraction.values import normalize_title

_KINDS_WITH_HEADER_NUMBER = frozenset({"administrative_notice", "normative_document", None})


def document_number(ctx: ExtractionContext, facts: FactView) -> list[Candidate]:
    return [found for found in (_title_paren_number(ctx), _header_number(ctx)) if found is not None]


def _title_paren_number(ctx: ExtractionContext) -> Candidate | None:
    """《subject》 with its bracketed 文号, opening the text."""

    text = ctx.text
    head = _ANY_TITLE.match(text, len(text) - len(text.lstrip()))
    if head is None or normalize_title(head.group("t")) not in ctx.mentions:
        return None
    bracket = _BRACKET_NUMBER.match(text[head.end() :])
    number = _NUMBER.search(bracket.group("n")) if bracket else None
    if bracket is None or number is None:
        return None
    evidence = ctx.span(head.start(), head.end() + bracket.end())
    return Candidate("document_number", number.group(0), (evidence,), "title_paren_number")


def _header_number(ctx: ExtractionContext) -> Candidate | None:
    """The first 文号 of the header that stands in a position of its own."""

    if ctx.kind not in _KINDS_WITH_HEADER_NUMBER:
        return None
    for header in _NUMBER.finditer(ctx.text[:200]):
        if _is_own_header(ctx, header):
            return Candidate(
                "document_number", header.group(0), (ctx.evidence(header),), "header_number"
            )
    return None


def _is_own_header(ctx: ExtractionContext, header: re.Match[str]) -> bool:
    """Opening the text, on the line after the title, or right after "关于印发《T》的通知"."""

    text = ctx.text
    before = text[: header.start()]
    if not before.strip() and (header.end() == len(text) or text[header.end()].isspace()):
        return True
    suffix = text[header.end() :].split("\n", 1)[0].strip()
    separate_line = not before.rsplit("\n", 1)[-1].strip() and not suffix
    if separate_line and normalize_title(before) in ctx.mentions:
        return True
    notice = _HEADER_NOTICE.search(before)
    return (
        notice is not None
        and normalize_title(notice.group("t")) in ctx.mentions
        and before[notice.end() :].strip() == "的通知"
    )
