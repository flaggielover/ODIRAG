"""Adapter exposing the current production validator through AnswerVerifier."""

from __future__ import annotations

from time import perf_counter

from app.rag.evidence import EvidenceSufficiencyGate
from app.rag.verification.base import VerificationInput, VerificationResult


class LexicalAnswerVerifier:
    """Behaviour-preserving wrapper around ``EvidenceSufficiencyGate.validate_answer``.

    It adds no logic: ``accepted`` and ``decision`` are exactly what the gate
    returns, so switching ChatService to this interface changes nothing.
    """

    def __init__(self, gate: EvidenceSufficiencyGate) -> None:
        self.gate = gate
        self.name = gate.model_name

    async def verify(self, request: VerificationInput) -> VerificationResult:
        started = perf_counter()
        decision = self.gate.validate_answer(
            query=request.query,
            answer=request.answer,
            cited_hits=request.cited_hits,
        )
        return VerificationResult(
            verifier=self.name,
            accepted=decision.sufficient,
            reason=decision.reason,
            decision=decision,
            latency_ms=(perf_counter() - started) * 1000,
        )
