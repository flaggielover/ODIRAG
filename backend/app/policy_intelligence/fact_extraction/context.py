"""One document as the rules see it. Immutable: rules share it but cannot change it."""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.policy_intelligence.fact_extraction.patterns import (
    _CONDITION_CUE,
    _DRAFT,
    _NUMBER,
    _PROPOSED_CUE,
    _REPEAL,
)
from app.policy_intelligence.fact_extraction.subject import resolve_subject
from app.policy_intelligence.fact_extraction.values import normalize_title
from app.policy_intelligence.identity import document_number_key
from app.policy_intelligence.models import EffectModality, Evidence

_SENTENCE_MARKS = "。；！？\n"
# A line break alone does not end a sentence: "《乙办法》\n自…起施行"
# is one statement about 乙办法 (round 7).
_HARD_SENTENCE_MARKS = "。；！？"


@dataclass(frozen=True, slots=True)
class ExtractionContext:
    document_id: str
    text: str
    title: str
    kind: str | None
    subject: str
    mentions: frozenset[str]  # normalised subject title and its short names
    draft: bool
    repealed_numbers: frozenset[str]  # 文号 keys of the documents this text repeals

    @classmethod
    def build(
        cls, document_id: str, text: str, *, title: str, kind: str | None
    ) -> ExtractionContext:
        subject, aliases = resolve_subject(text, title)
        return cls(
            document_id=document_id,
            text=text,
            title=title,
            kind=kind,
            subject=subject,
            mentions=frozenset({normalize_title(subject), *aliases}),
            draft=bool(_DRAFT.search(title or "") or _DRAFT.search(text[:120])),
            repealed_numbers=frozenset(
                key
                for found in _REPEAL.finditer(text)
                if (paren := _NUMBER.search(found.group("paren") or ""))
                and (key := document_number_key(paren.group(0)))
            ),
        )

    # --- evidence ---------------------------------------------------------- #
    def span(self, start: int, end: int) -> Evidence:
        return Evidence(self.document_id, start, end, self.text[start:end])

    def evidence(self, match: re.Match[str], start: int | None = None) -> Evidence:
        """The matched text, optionally from an earlier ``start``."""

        return self.span(match.start() if start is None else start, match.end())

    # --- sentences --------------------------------------------------------- #
    def sentence_start(self, position: int) -> int:
        return max(self.text.rfind(mark, 0, position) for mark in _SENTENCE_MARKS) + 1

    def hard_sentence_start(self, position: int) -> int:
        return max(self.text.rfind(mark, 0, position) for mark in _HARD_SENTENCE_MARKS) + 1

    def sentence_end(self, position: int) -> int:
        """Offset after the mark that closes the sentence, or the end of the text."""

        ends = [
            found for mark in _SENTENCE_MARKS if (found := self.text.find(mark, position)) != -1
        ]
        return min(ends) + 1 if ends else len(self.text)

    # --- modality ---------------------------------------------------------- #
    def modality(self, position: int) -> tuple[EffectModality, str | None]:
        """How the effect statement ending at ``position`` is worded, and its condition."""

        clause = self.text[self.sentence_start(position) : position]
        if self.draft or _PROPOSED_CUE.search(clause):
            return EffectModality.PROPOSED, None
        if condition := _CONDITION_CUE.search(clause):
            return EffectModality.CONDITIONAL, condition.group("c")
        return EffectModality.DEFINITE, None
