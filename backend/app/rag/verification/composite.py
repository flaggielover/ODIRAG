"""Composite verifier: a support verifier plus targeted claim error checks."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from time import perf_counter
from typing import Protocol

from app.rag.verification.base import (
    AnswerVerifier,
    Claim,
    ClaimVerdict,
    ClaimVerdictLabel,
    VerificationInput,
    VerificationResult,
)
from app.rag.verification.rules import DEFAULT_RULE_CHECKS, split_claims


class _QueryAwareCheck(Protocol):
    name: str

    def check(
        self, claim: Claim, evidence_texts: Sequence[str], query: str = ""
    ) -> ClaimVerdict | None: ...


class CompositeAnswerVerifier:
    """Accept only if the base verifier accepts and no claim check flags an error.

    Strictly more conservative than ``base``: it can turn an accept into a
    reject, never the reverse.
    """

    def __init__(
        self,
        base: AnswerVerifier,
        checks: Sequence[_QueryAwareCheck] = DEFAULT_RULE_CHECKS,
        *,
        name: str = "lexical+rules-v0",
    ) -> None:
        self.base = base
        self.checks = tuple(checks)
        self.name = name

    async def verify(self, request: VerificationInput) -> VerificationResult:
        started = perf_counter()
        base_result = await self.base.verify(request)
        # The claim checks are synchronous CPU work. Running them in a worker
        # thread keeps the event loop serving other requests and lets the
        # caller's timeout (shadow mode) actually bound the added latency.
        verdicts = await asyncio.to_thread(self._check_claims, request)
        contradicted = [v for v in verdicts if v.label is ClaimVerdictLabel.CONTRADICTED]
        unsupported = [v for v in verdicts if v.label is ClaimVerdictLabel.NOT_SUPPORTED]
        if not base_result.accepted:
            accepted, reason = False, base_result.reason
        elif contradicted:
            accepted, reason = False, f"claim_contradicted:{contradicted[0].check}"
        elif unsupported:
            accepted, reason = False, f"claim_not_supported:{unsupported[0].check}"
        else:
            accepted, reason = True, base_result.reason
        return VerificationResult(
            verifier=self.name,
            accepted=accepted,
            reason=reason,
            claim_verdicts=tuple(verdicts),
            latency_ms=(perf_counter() - started) * 1000,
            metadata={"base_verifier": base_result.verifier, "base_reason": base_result.reason},
        )

    def _check_claims(self, request: VerificationInput) -> list[ClaimVerdict]:
        evidence = request.evidence_texts
        verdicts: list[ClaimVerdict] = []
        for claim in split_claims(request.answer):
            for check in self.checks:
                verdict = check.check(claim, evidence, request.query)
                if verdict is not None:
                    verdicts.append(verdict)
        return verdicts
