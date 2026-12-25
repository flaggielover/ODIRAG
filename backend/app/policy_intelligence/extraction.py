"""Rule-based extraction of policy facts and relations with evidence spans.

``PolicyFactExtractor.extract`` reads one document (a notice, a normative
document or an interpretation page) and returns a :class:`PolicyRecord` for
its *subject policy* (``policy-facts-v2``):

subject          the policy the text is about: the 《title》 introduced with
                 "以下简称", else the 《title》 in the page title, else the title
document_number  文号 bound to the subject (header of a notice, or 《subject》 + 文号 in brackets)
issuers          header "X关于…的通知", signature "X 2025年6月13日", or
                 "X印发/制定/出台了《subject》"
signed_on        the date of the signature block (成文日期)
issued_on        "DATE X印发/颁布/出台《subject》" (印发)
released_on      "DATE X发布《subject》" (发布)
promulgated_on   "DATE X公布《subject》" (公布)
page_published   the "发布时间" header of a web page - never used as any of the above
effective_on     a definite "自DATE起施行/实施/执行" about the subject;
                 "自印发/发布/公布之日起施行" -> derived only from a stated date of the
                 *same* event (never from the signature date)
proposed_effective_on / conditional_effective_on
                 "拟自…"/drafts and "经…批准后/待…后 自…" - never treated as in effect
validity_period  "有效期N年M个月" with full units; ``validity_years`` only for whole years
expires_on       "有效期至DATE" (stated); a window derived from effective date and period
                 is ``validity_window`` with its counting convention, never an exact date
admin_level      from the issuers' names (national / provincial / municipal)
jurisdiction     region named by the issuers or the 文号 prefix (derived)
interpreter      "由X(负责)解释"
scope            "适用于X"; ``scope_exclusions`` from "不适用于X" / "X不适用本办法" / "X除外"
precedence_rule  "与…不一致的 ... 以X为准" (governs provisions, never metadata)
relations        repeals (modelled: modality act/reported/conditional, whole/partial,
                 own date, condition, transition clauses), based_on, revises, legal_basis

A date, period or scope is bound only to a self-reference, an identified subject
title, or a topic-free clause of the policy. References to an attachment, an
earlier version, or another document cannot supply its facts. An unresolved
anaphor or a numbered namesake of an unnumbered subject is not a self-reference.

This module is the public entry. The rules, their order and the priority of
their sources live in :mod:`app.policy_intelligence.fact_extraction` (PI-1).
"""

from __future__ import annotations

from app.policy_intelligence.fact_extraction.bodies import jurisdiction
from app.policy_intelligence.fact_extraction.context import ExtractionContext
from app.policy_intelligence.fact_extraction.patterns import (
    CJK,
    DATE,
    DOCUMENT_NUMBER,
    ISO,
    date_pattern,
)
from app.policy_intelligence.fact_extraction.rules.relations import relation_key, relations
from app.policy_intelligence.fact_extraction.stages import assemble_facts
from app.policy_intelligence.fact_extraction.values import (
    add_period,
    add_period_minus_one_day,
    add_years_minus_one_day,
    cn_number,
    normalize_title,
    parse_calendar_date,
)
from app.policy_intelligence.models import PolicyRecord

__all__ = [
    "CJK",
    "DATE",
    "DOCUMENT_NUMBER",
    "ISO",
    "PolicyFactExtractor",
    "add_period",
    "add_period_minus_one_day",
    "add_years_minus_one_day",
    "cn_number",
    "date_pattern",
    "jurisdiction",
    "normalize_title",
    "parse_calendar_date",
    "relation_key",
]


class PolicyFactExtractor:
    name = "policy-facts-v2"

    def extract(
        self, document_id: str, text: str, *, title: str = "", kind: str | None = None
    ) -> PolicyRecord:
        ctx = ExtractionContext.build(document_id, text, title=title, kind=kind)
        facts = assemble_facts(ctx)
        return PolicyRecord(document_id, ctx.subject, facts, relations(ctx, facts), context=ctx)
