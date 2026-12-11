"""Hybrid claim verification: deterministic rules first, a model only where they are unsure.

Policy (``hybrid-v1``):

* a rule CONTRADICTED verdict is final (rules veto; they are the
  high-precision layer and a model may not overrule a value mismatch);
* a rule SUPPORTED verdict with claim score >= ``accept_score`` is final;
* every other factual claim - weakly covered support, or lack of support for
  lexical reasons only (``unsupported_content``, ``quantity_absent``,
  ``date_absent``) - is escalated to the second-stage judge (NLI or LLM) while
  the per-answer escalation budget lasts;
* the judge may upgrade a lexical NOT_SUPPORTED to SUPPORTED and may downgrade
  a weak SUPPORTED; claims left unjudged keep the rule verdict;
* without a judge the hybrid is exactly the rule verifier (reported as such,
  never as a model result).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from time import perf_counter
from typing import Protocol

from app.rag.verification.base import (
    ClaimVerdict,
    ClaimVerdictLabel,
    NLIBackend,
    VerificationInput,
    VerificationResult,
)
from app.rag.verification.claim_verifier import ClaimRulesVerifier
from app.rag.verification.llm_judge import JudgeVerdict
from app.rag.verification.nli import NLIThresholds, build_premises

LEXICAL_ONLY_CHECKS = frozenset({"unsupported_content", "quantity_absent", "date_absent"})


class ClaimJudge(Protocol):
    name: str

    async def judge(self, claim: str, evidence_texts: Sequence[str]) -> JudgeVerdict: ...


class NLIClaimJudge:
    """Adapter: an :class:`NLIBackend` over the same evidence windows as the NLI verifier."""

    def __init__(self, backend: NLIBackend, thresholds: NLIThresholds | None = None) -> None:
        self.backend = backend
        self.thresholds = thresholds or NLIThresholds()
        self.name = f"nli-judge:{backend.name}"

    async def judge(self, claim: str, evidence_texts: Sequence[str]) -> JudgeVerdict:
        premises = build_premises(evidence_texts)
        best_entail, best_contra = 0.0, 0.0
        for premise in premises:
            scores = await self.backend.score(premise, claim)
            best_entail = max(best_entail, scores.entailment)
            best_contra = max(best_contra, scores.contradiction)
        detail = f"entail={best_entail:.3f},contradict={best_contra:.3f}"
        if best_entail >= self.thresholds.entailment:
            return JudgeVerdict(ClaimVerdictLabel.SUPPORTED, "nli", detail)
        if best_contra >= self.thresholds.contradiction:
            return JudgeVerdict(ClaimVerdictLabel.CONTRADICTED, "nli", detail)
        return JudgeVerdict(ClaimVerdictLabel.NOT_SUPPORTED, "nli", detail)


@dataclass(frozen=True, slots=True)
class HybridPolicy:
    accept_score: float = 0.9
    max_escalations: int = 4


class HybridClaimVerifier:
    def __init__(
        self,
        rules: ClaimRulesVerifier | None = None,
        judge: ClaimJudge | None = None,
        policy: HybridPolicy | None = None,
    ) -> None:
        self.rules = rules or ClaimRulesVerifier()
        self.judge = judge
        self.policy = policy or HybridPolicy()
        self.name = f"hybrid-v1({self.rules.name}->{judge.name if judge else 'none'})"

    def _escalate(self, verdict: ClaimVerdict, score: float, kind: str) -> bool:
        if kind != "factual":
            return False
        if verdict.label is ClaimVerdictLabel.SUPPORTED:
            return score < self.policy.accept_score
        return verdict.label is ClaimVerdictLabel.NOT_SUPPORTED and (
            verdict.check in LEXICAL_ONLY_CHECKS
        )

    async def verify(self, request: VerificationInput) -> VerificationResult:
        started = perf_counter()
        base = self.rules.verify_sync(request)
        scores: list[float] = list(base.metadata.get("claim_scores", []))
        kinds: list[str] = list(base.metadata.get("claim_kinds", []))
        verdicts = list(base.claim_verdicts)
        escalated = 0
        if self.judge is not None:
            for index, verdict in enumerate(verdicts):
                if escalated >= self.policy.max_escalations:
                    break
                if not self._escalate(verdict, scores[index], kinds[index]):
                    continue
                escalated += 1
                outcome = await self.judge.judge(verdict.claim.text, request.evidence_texts)
                verdicts[index] = replace(
                    verdict,
                    label=outcome.label,
                    check=f"{outcome.check}<-{verdict.check}",
                    detail=outcome.detail,
                )
        checked = [v for v, kind in zip(verdicts, kinds, strict=True) if kind != "meta"]
        failing = [v for v in checked if v.label is not ClaimVerdictLabel.SUPPORTED]
        if not checked:
            accepted, reason = False, "no_checkable_claims"
        elif failing:
            accepted, reason = False, f"claim_{failing[0].label.value}:{failing[0].check}"
        else:
            accepted, reason = True, "all_claims_supported"
        return VerificationResult(
            verifier=self.name,
            accepted=accepted,
            reason=reason,
            claim_verdicts=tuple(verdicts),
            latency_ms=(perf_counter() - started) * 1000,
            metadata={**base.metadata, "escalated": escalated},
        )
