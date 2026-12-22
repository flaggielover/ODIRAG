"""The one place that writes facts, and the priority of their sources."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from app.policy_intelligence.fact_extraction.candidates import Candidate, FactView
from app.policy_intelligence.models import PolicyFact

# Fields with more than one source, best first; the names are ``PolicyFact.rule``.
# Every other field has one source. Between candidates of equal rank the first
# one offered wins, and a written fact is never replaced by a lower-ranked one.
FIELD_PRIORITY: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "document_number": ("title_paren_number", "header_number"),
        "issuers": (
            "notice_header_issuer",
            "lead_header_issuer",
            "signature_issuer",
            "narrative",
            "issuer_verb",
        ),
    }
)


def _rank(name: str, rule: str) -> int:
    priority = FIELD_PRIORITY.get(name, ())
    return priority.index(rule) if rule in priority else len(priority)


class FactAssembler:
    def __init__(self) -> None:
        self._facts: dict[str, PolicyFact] = {}

    @property
    def view(self) -> FactView:
        return MappingProxyType(self._facts)

    def offer(self, candidate: Candidate) -> None:
        name = candidate.name
        kept = self._facts.get(name)
        if kept is None or _rank(name, candidate.rule) < _rank(name, kept.rule):
            self._facts[name] = candidate.as_fact()

    def facts(self) -> dict[str, PolicyFact]:
        """The assembled facts in the order their fields were first written."""

        return dict(self._facts)
