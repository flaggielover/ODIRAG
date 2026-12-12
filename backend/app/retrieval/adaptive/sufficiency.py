"""Retrieval sufficiency estimation by key-term coverage.

A sub-query's key terms are the CJK character bigrams and alphanumeric tokens
of its keyword form, minus generic policy words. Sufficiency is the share of
key terms found in the top hits. It is a *stopping signal* for iterative
retrieval, not an answerability decision: the production evidence gate and
answer verifier still decide whether an answer is given.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from app.retrieval.adaptive.planning import keyword_form
from app.retrieval.models import RetrievalHit

_GENERIC = frozenset(
    {
        "文件",
        "政策",
        "规定",
        "办法",
        "通知",
        "有关",
        "相关",
        "要求",
        "这个",
        "那个",
        "这份",
        "那份",
        "现在",
        "目前",
        "一下",
        "知道",
        "问题",
    }
)


def key_terms(query: str) -> list[str]:
    text = keyword_form(query)
    terms: list[str] = []
    for run in re.findall(r"[一-鿿]+", text):
        terms.extend(run[index : index + 2] for index in range(len(run) - 1))
    terms.extend(token.lower() for token in re.findall(r"[A-Za-z0-9]{2,}", text))
    return [term for term in dict.fromkeys(terms) if term not in _GENERIC]


@dataclass(frozen=True, slots=True)
class SufficiencyEstimate:
    score: float
    sufficient: bool
    covered: tuple[str, ...]
    missing: tuple[str, ...]


class TermCoverageEstimator:
    name = "term-coverage-v1"

    def __init__(self, *, threshold: float = 0.6, top_n: int = 3) -> None:
        if not 0 < threshold <= 1 or top_n <= 0:
            raise ValueError("threshold must be in (0, 1] and top_n positive")
        self.threshold = threshold
        self.top_n = top_n

    def estimate(self, query: str, hits: Sequence[RetrievalHit]) -> SufficiencyEstimate:
        terms = key_terms(query)
        if not terms:
            return SufficiencyEstimate(1.0 if hits else 0.0, bool(hits), (), ())
        text = "\n".join(f"{hit.title}\n{hit.content}" for hit in hits[: self.top_n]).lower()
        covered = tuple(term for term in terms if term in text)
        missing = tuple(term for term in terms if term not in text)
        score = len(covered) / len(terms)
        return SufficiencyEstimate(round(score, 4), score >= self.threshold, covered, missing)
