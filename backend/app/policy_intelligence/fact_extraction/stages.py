"""The extraction stages in order, with the facts each one reads and writes.

The order matters only through ``reads``: a stage must run after every stage that
writes what it reads (checked by tests/unit/test_policy_extraction_structure.py,
together with the declarations themselves). Which source wins a field is decided
by ``assembly.FIELD_PRIORITY``, not by this order.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from app.policy_intelligence.fact_extraction.assembly import FactAssembler
from app.policy_intelligence.fact_extraction.candidates import Candidate, FactView
from app.policy_intelligence.fact_extraction.context import ExtractionContext
from app.policy_intelligence.fact_extraction.rules.attributes import attributes
from app.policy_intelligence.fact_extraction.rules.effect import effective_dates
from app.policy_intelligence.fact_extraction.rules.events import narrated_events
from app.policy_intelligence.fact_extraction.rules.identity import document_number
from app.policy_intelligence.fact_extraction.rules.issuers import (
    headers_and_signature,
    issuer_verb_and_page,
)
from app.policy_intelligence.fact_extraction.rules.relations import revised_version
from app.policy_intelligence.fact_extraction.rules.validity import validity
from app.policy_intelligence.fact_extraction.rules.written import written_dates
from app.policy_intelligence.models import PolicyFact

Rule = Callable[[ExtractionContext, FactView], list[Candidate]]


@dataclass(frozen=True, slots=True)
class Stage:
    name: str
    rule: Rule
    writes: frozenset[str]
    reads: frozenset[str] = frozenset()


EVENT_FIELDS = ("issued_on", "released_on", "promulgated_on")

STAGES: tuple[Stage, ...] = (
    Stage("document_number", document_number, writes=frozenset({"document_number"})),
    Stage(
        "headers_and_signature", headers_and_signature, writes=frozenset({"issuers", "signed_on"})
    ),
    Stage(
        "narrated_events",
        narrated_events,
        reads=frozenset({"document_number"}),
        writes=frozenset(
            {
                "issuers",
                *EVENT_FIELDS,
                *(f"{name}_conflict" for name in EVENT_FIELDS),
                *(f"{name}_subject_unresolved" for name in EVENT_FIELDS),
            }
        ),
    ),
    Stage(
        "issuer_verb_and_page",
        issuer_verb_and_page,
        writes=frozenset({"issuers", "page_published"}),
    ),
    Stage(
        "effective_dates",
        effective_dates,
        reads=frozenset({"document_number", *EVENT_FIELDS}),
        writes=frozenset(
            {
                "effective_on",
                "effective_on_conflict",
                "proposed_effective_on",
                "conditional_effective_on",
                "effective_rule",
            }
        ),
    ),
    Stage(
        "validity",
        validity,
        reads=frozenset({"document_number", "effective_on"}),
        writes=frozenset(
            {
                "validity_period",
                "validity_years",
                "validity_period_conflict",
                "expires_on",
                "expires_on_conflict",
                "validity_window",
                "validity_inconsistent",
                "validity_unattributed",
                "validity_extended",
            }
        ),
    ),
    Stage(
        "written_dates",
        written_dates,
        reads=frozenset({"document_number"}),
        writes=frozenset({"effective_on_written", "expires_on_written"}),
    ),
    Stage(
        "attributes",
        attributes,
        reads=frozenset({"document_number", "issuers"}),
        writes=frozenset(
            {
                "admin_level",
                "jurisdiction",
                "interpreter",
                "scope",
                "scope_exclusions",
                "precedence_rule",
            }
        ),
    ),
    Stage(
        "revised_version",
        revised_version,
        reads=frozenset({"document_number"}),
        writes=frozenset({"revised_version"}),
    ),
)


def assemble_facts(ctx: ExtractionContext) -> dict[str, PolicyFact]:
    assembler = FactAssembler()
    for stage in STAGES:
        for candidate in stage.rule(ctx, assembler.view):
            assembler.offer(candidate)
    return assembler.facts()
