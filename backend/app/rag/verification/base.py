"""Replaceable answer-verification strategy interfaces.

The production verifier today is the lexical validator in
``app.rag.evidence``. These interfaces let alternative verifiers (claim-level
rules, NLI models) run side by side in shadow mode and be compared offline
before any of them is allowed to decide production answers.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol, runtime_checkable

from app.rag.evidence import EvidenceSufficiencyDecision
from app.retrieval import RetrievalHit


class ClaimVerdictLabel(StrEnum):
    """Three-way support label, aligned with NLI entail / neutral / contradict."""

    SUPPORTED = "supported"
    NOT_SUPPORTED = "not_supported"
    CONTRADICTED = "contradicted"


@dataclass(frozen=True, slots=True)
class Claim:
    index: int
    text: str


@dataclass(frozen=True, slots=True)
class ClaimVerdict:
    claim: Claim
    label: ClaimVerdictLabel
    check: str
    detail: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "claim_index": self.claim.index,
            "claim": self.claim.text[:200],
            "label": self.label.value,
            "check": self.check,
            "detail": self.detail[:200] if self.detail else None,
        }


@dataclass(frozen=True, slots=True)
class VerificationInput:
    query: str
    answer: str
    cited_hits: Sequence[RetrievalHit]

    @property
    def evidence_texts(self) -> tuple[str, ...]:
        return tuple(f"{hit.title}\n{hit.content}" for hit in self.cited_hits)


@dataclass(frozen=True, slots=True)
class VerificationResult:
    verifier: str
    accepted: bool
    reason: str
    claim_verdicts: tuple[ClaimVerdict, ...] = ()
    # Present for verifiers that reproduce the legacy decision object.
    decision: EvidenceSufficiencyDecision | None = None
    latency_ms: float = 0.0
    error: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "verifier": self.verifier,
            "accepted": self.accepted,
            "reason": self.reason,
            "claims": [verdict.as_dict() for verdict in self.claim_verdicts[:20]],
            "latency_ms": round(self.latency_ms, 3),
            "error": self.error,
            "metadata": dict(self.metadata),
        }


@runtime_checkable
class AnswerVerifier(Protocol):
    """Decides whether a generated answer is supported by its cited evidence."""

    name: str

    async def verify(self, request: VerificationInput) -> VerificationResult: ...


class ClaimCheck(Protocol):
    """One targeted check over a single claim.

    Returns ``None`` when the check does not apply to the claim (for example a
    numeric check on a claim without numbers). A check must never return
    SUPPORTED merely because it found nothing wrong: absence of a detected
    error is not evidence of support.
    """

    name: str

    def check(self, claim: Claim, evidence_texts: Sequence[str]) -> ClaimVerdict | None: ...


@dataclass(frozen=True, slots=True)
class EntailmentScores:
    entailment: float
    neutral: float
    contradiction: float


class NLIBackend(Protocol):
    """Premise/hypothesis entailment model (e.g. a MiniCheck/AlignScore-style
    checker). No implementation ships in Phase 1: it requires a model, a
    serving decision and a labelled verification set (docs/v2/BLOCKERS.md)."""

    name: str

    async def score(self, premise: str, hypothesis: str) -> EntailmentScores: ...
