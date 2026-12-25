"""Binding a clause to its subject: the policy itself, another document, or unknown.

A date, period or scope counts only when its clause is bound to the subject. The
binder is built from the context and the subject's own 文号, which is known once the
``document_number`` stage has run; it keeps no other state.
"""

from __future__ import annotations

import re
from enum import Enum, auto
from typing import Literal

from app.policy_intelligence.fact_extraction.candidates import FactView
from app.policy_intelligence.fact_extraction.context import ExtractionContext
from app.policy_intelligence.fact_extraction.patterns import (
    _ANAPHOR,
    _ANY_TITLE,
    _ARTICLE_ALONE,
    _ATTACHMENT,
    _BRACKET_NUMBER,
    _BRACKETED,
    _CLAUSE_EDGE,
    _CLAUSE_NOISE,
    _EFFECT_END,
    _EXPLICIT_SELF,
    _FORMER_BEFORE,
    _NUMBER,
    _OTHER_DOCUMENT,
    _SELF_REFERENCE,
    _SELF_START,
)
from app.policy_intelligence.fact_extraction.values import normalize_title
from app.policy_intelligence.identity import document_number_key

# a title or brackets opened here may still be open: marks inside them end no clause
_MAY_BE_INSIDE = re.compile(r"[《（(]")


class SubjectBinding(Enum):
    SELF = auto()
    OTHER = auto()
    UNKNOWN = auto()


def _cited_number(after: str) -> re.Match[str] | None:
    """The 文号 written right after a title, in brackets or bare."""

    if bracket := _BRACKET_NUMBER.match(after):
        return _NUMBER.search(bracket.group("n"))
    return _NUMBER.match(after.lstrip())


class SubjectBinder:
    def __init__(self, ctx: ExtractionContext, own_number: str | None) -> None:
        self._ctx = ctx
        self._own_key = document_number_key(own_number)
        self._referred: dict[int, tuple[int, SubjectBinding]] = {}

    @classmethod
    def of(cls, ctx: ExtractionContext, facts: FactView) -> SubjectBinder:
        number = facts.get("document_number")
        return cls(ctx, None if number is None else number.value)

    def is_subject(self, position: int) -> bool:
        return self.clause(position) is SubjectBinding.SELF

    def is_plainly_subject(self, position: int) -> bool:
        """``is_subject``, when nothing but the policy is named right before the statement.

        "申报工作自…起执行", "《甲办法》核发的许可证有效期至…" and "第五条自…起施行" are not
        statements about the policy as a whole.
        """

        _, segment = self._clauses(self._ctx.hard_sentence_start(position), position)[-1]
        segment = _ANY_TITLE.sub("", _BRACKETED.sub("", segment)).lstrip()
        bare = _CLAUSE_NOISE.sub("", _CLAUSE_NOISE.sub("", segment))
        plain = (
            _SELF_REFERENCE.match(bare)
            or _EXPLICIT_SELF.search(bare)
            or _EFFECT_END.search(bare)
            or bare.endswith("的通知")
            or normalize_title(bare) in self._ctx.mentions
        )
        return bool(plain) and not _ARTICLE_ALONE.search(segment) and self.is_subject(position)

    def clause(self, position: int) -> SubjectBinding:
        """Bind a clause to the nearest topic, retaining unresolved references."""

        start = self._ctx.hard_sentence_start(position)
        for begin, segment in reversed(self._clauses(start, position)):
            topic = self._topic(segment)
            if topic == "anaphor":
                return self._referent(begin)
            if topic is not None:
                return topic
        # A policy's own bare clauses can omit a subject. This fallback
        # is reached only when there was no title, topic or anaphor.
        return SubjectBinding.SELF

    def title(self, before: str, title: re.Match[str], after: str) -> SubjectBinding:
        """Bind one 《title》 by its name, the words before it and the 文号 after it."""

        if (
            normalize_title(title.group("t")) not in self._ctx.mentions
            or _FORMER_BEFORE.search(before)
            or _ATTACHMENT.match(before.lstrip())
        ):
            return SubjectBinding.OTHER
        found = _cited_number(after)
        key = document_number_key(found.group(0)) if found else None
        if key is None:
            return SubjectBinding.SELF
        if key in self._ctx.repealed_numbers:
            return SubjectBinding.OTHER
        if key == self._own_key:
            return SubjectBinding.SELF
        return SubjectBinding.UNKNOWN if self._own_key is None else SubjectBinding.OTHER

    def _referent(self, position: int) -> SubjectBinding:
        """Look for an antecedent in this sentence or the preceding one."""

        start = self._ctx.hard_sentence_start(position)
        # what stands before an earlier reference in the sentence has been looked through
        floor, found = self._referred.get(start, (position + 1, SubjectBinding.UNKNOWN))
        if floor > position:
            floor = self._ctx.hard_sentence_start(start - 1) if start > 0 else 0
            found = SubjectBinding.UNKNOWN
        for _, segment in reversed(self._clauses(floor, position)):
            topic = self._topic(segment)
            if isinstance(topic, SubjectBinding):
                found = topic
                break
        if not _MAY_BE_INSIDE.search(self._ctx.text, max(0, position - 82), position):
            self._referred[start] = (position, found)
        return found

    def _topic(self, segment: str) -> SubjectBinding | Literal["anaphor"] | None:
        """Return the named topic, an anaphor, or None for no topic."""

        titles = list(_ANY_TITLE.finditer(segment))
        if titles:
            last = titles[-1]
            binding = self.title(segment[: last.start()], last, segment[last.end() :])
            if binding is not SubjectBinding.SELF:
                return binding
            segment = segment[last.end() :]
        rest = _BRACKETED.sub("", segment)
        rest = _CLAUSE_NOISE.sub("", _CLAUSE_NOISE.sub("", rest))
        if _ATTACHMENT.match(rest):
            return SubjectBinding.OTHER
        if not titles and _ANAPHOR.match(rest):
            return "anaphor"
        if _EXPLICIT_SELF.search(rest) or _SELF_START.match(rest):
            return SubjectBinding.SELF
        if rest and _SELF_REFERENCE.match(rest):
            return SubjectBinding.SELF
        if (titles and rest == "的通知") or normalize_title(rest) in self._ctx.mentions:
            return SubjectBinding.SELF
        if _OTHER_DOCUMENT.match(rest):
            return SubjectBinding.OTHER
        return SubjectBinding.SELF if titles else None

    def _clauses(self, start: int, end: int) -> list[tuple[int, str]]:
        text = self._ctx.text
        parts = []
        for match in _CLAUSE_EDGE.finditer(text, start, end):
            if match.lastgroup == "edge":
                parts.append((start, text[start : match.start()]))
                start = match.end()
        parts.append((start, text[start:end]))
        return parts
