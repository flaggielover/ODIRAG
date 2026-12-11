"""Hybrid claim verification: deterministic rules first, a model only where they are unsure.

Policy ``hybrid-v2`` (``hybrid-v1`` at commit 1fe7e85 is superseded; it was never
run against a model). Changes after review V7-03 are marked v2.

* Citation integrity is decided by the rules and is never escalated (v2): a
  claim whose citation is invalid or that its cited documents do not support
  keeps its verdict, whatever a model would say.
* A rule CONTRADICTED verdict is final, and so is every NOT_SUPPORTED verdict
  with a non-lexical finding (v2: *all* findings of the claim must be
  lexical-only - ``unsupported_content``, ``quantity_absent``,
  ``date_absent`` - not only the first one reported).
* A rule SUPPORTED verdict with claim score >= ``accept_score`` is final.
* Every other factual claim is sent to the judge with only its bound
  evidence: the documents it cites, or all evidence for an uncited claim (v2).
* The judge may upgrade a lexical NOT_SUPPORTED to SUPPORTED and may
  downgrade a weak SUPPORTED. A judge error, a timeout, an exhausted budget,
  or a claim that needed the judge beyond ``max_escalations`` ends as
  NOT_SUPPORTED (v2: conservative; v1 kept the rule verdict).
* The NLI adapter keeps a conflict: entailment and contradiction both above
  their thresholds is NOT_SUPPORTED (``nli_conflict``), not SUPPORTED (v2).
* Without a judge the hybrid is exactly the rule verifier (reported as such,
  never as a model result).
"""

from __future__ import annotations

import asyncio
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
from app.rag.verification.claim_verifier import CitationStatus, ClaimRulesVerifier
from app.rag.verification.llm_judge import JudgeSession, JudgeVerdict
from app.rag.verification.nli import NLIThresholds, build_premises

LEXICAL_ONLY_CHECKS = frozenset({"unsupported_content", "quantity_absent", "date_absent"})
_CITATION_OK = frozenset({CitationStatus.UNCITED, CitationStatus.BOUND})


class ClaimJudge(Protocol):
    name: str

    def session(self) -> JudgeSession:
        """A fresh call budget for one verification request."""
        ...

    async def judge(
        self,
        claim: str,
        evidence_texts: Sequence[str],
        session: JudgeSession | None = None,
    ) -> JudgeVerdict: ...


class NLIClaimJudge:
    """Adapter: an :class:`NLIBackend` over the same evidence windows as the NLI verifier."""

    def __init__(self, backend: NLIBackend, thresholds: NLIThresholds | None = None) -> None:
        self.backend = backend
        self.thresholds = thresholds or NLIThresholds()
        self.name = f"nli-judge:{backend.name}"

    def session(self) -> JudgeSession:
        return JudgeSession(max_calls=1_000_000)  # local model: no call budget

    async def judge(
        self,
        claim: str,
        evidence_texts: Sequence[str],
        session: JudgeSession | None = None,
    ) -> JudgeVerdict:
        premises = build_premises(evidence_texts)
        best_entail, best_contra = 0.0, 0.0
        for premise in premises:
            scores = await self.backend.score(premise, claim)
            best_entail = max(best_entail, scores.entailment)
            best_contra = max(best_contra, scores.contradiction)
        detail = f"entail={best_entail:.3f},contradict={best_contra:.3f}"
        entails = best_entail >= self.thresholds.entailment
        contradicts = best_contra >= self.thresholds.contradiction
        if entails and contradicts:
            # One window entails, another contradicts: keep the conflict (v2).
            return JudgeVerdict(ClaimVerdictLabel.NOT_SUPPORTED, "nli_conflict", detail)
        if entails:
            return JudgeVerdict(ClaimVerdictLabel.SUPPORTED, "nli", detail)
        if contradicts:
            return JudgeVerdict(ClaimVerdictLabel.CONTRADICTED, "nli", detail)
        return JudgeVerdict(ClaimVerdictLabel.NOT_SUPPORTED, "nli", detail)


@dataclass(frozen=True, slots=True)
class HybridPolicy:
    accept_score: float = 0.9
    max_escalations: int = 4
    judge_timeout_s: float = 30.0  # per judge call, on top of the judge's own limits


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
        self.name = f"hybrid-v2({self.rules.name}->{judge.name if judge else 'none'})"

    def _needs_judge(
        self, verdict: ClaimVerdict, score: float, kind: str, status: str, findings: list[str]
    ) -> bool:
        if kind != "factual" or status not in _CITATION_OK:
            return False
        if verdict.label is ClaimVerdictLabel.SUPPORTED:
            return score < self.policy.accept_score
        return (
            verdict.label is ClaimVerdictLabel.NOT_SUPPORTED
            and bool(findings)
            and all(check in LEXICAL_ONLY_CHECKS for check in findings)
        )

    async def _ask(
        self, claim: str, evidence: Sequence[str], session: JudgeSession
    ) -> JudgeVerdict:
        assert self.judge is not None
        try:
            return await asyncio.wait_for(
                self.judge.judge(claim, evidence, session), timeout=self.policy.judge_timeout_s
            )
        except TimeoutError:
            return JudgeVerdict(ClaimVerdictLabel.NOT_SUPPORTED, "judge_timeout", "")
        except Exception as exc:  # fail closed
            return JudgeVerdict(
                ClaimVerdictLabel.NOT_SUPPORTED, "judge_error", f"{type(exc).__name__}"
            )

    async def verify(self, request: VerificationInput) -> VerificationResult:
        started = perf_counter()
        base = self.rules.verify_sync(request)
        texts = request.evidence_texts
        verdicts = list(base.claim_verdicts)
        count = len(verdicts)
        scores: list[float] = list(base.metadata.get("claim_scores", [0.0] * count))
        kinds: list[str] = list(base.metadata.get("claim_kinds", ["factual"] * count))
        statuses: list[str] = list(base.metadata.get("citation_status", ["uncited"] * count))
        findings: list[list[str]] = list(base.metadata.get("claim_findings", [[]] * count))
        cited: list[list[int]] = list(base.metadata.get("claim_citations", [[]] * count))
        escalated = 0
        sent: list[list[int] | None] = [None] * count
        if self.judge is not None:
            session = self.judge.session()  # per request: never shared across requests
            for index, verdict in enumerate(verdicts):
                if not self._needs_judge(
                    verdict, scores[index], kinds[index], statuses[index], findings[index]
                ):
                    continue
                if escalated >= self.policy.max_escalations:
                    verdicts[index] = replace(
                        verdict,
                        label=ClaimVerdictLabel.NOT_SUPPORTED,
                        check=f"budget_exhausted<-{verdict.check}",
                        detail=f"needed the judge beyond {self.policy.max_escalations} calls",
                    )
                    continue
                escalated += 1
                bound = cited[index] or list(range(1, len(texts) + 1))
                sent[index] = bound
                outcome = await self._ask(
                    verdict.claim.text, [texts[i - 1] for i in bound], session
                )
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
            metadata={**base.metadata, "escalated": escalated, "judge_evidence": sent},
        )
