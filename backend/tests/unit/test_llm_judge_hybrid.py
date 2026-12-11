"""LLM judge parsing / budgets and the hybrid escalation policy.

A fake client stands in for a model: these tests cover fail-closed plumbing,
not the quality of any model (none is run in this repository).
"""

from __future__ import annotations

import asyncio

from app.rag.verification import ClaimVerdictLabel, EntailmentScores, VerificationInput
from app.rag.verification.claim_verifier import ClaimRulesVerifier
from app.rag.verification.hybrid import HybridClaimVerifier, HybridPolicy, NLIClaimJudge
from app.rag.verification.llm_judge import (
    JudgeBudget,
    JudgeSession,
    JudgeVerdict,
    LLMClaimJudge,
    build_prompt,
    parse_verdict,
)
from app.retrieval.models import RetrievalHit

EVIDENCE = ("对年度考核优秀的园区给予50万元奖励。",)


class FakeClient:
    model_name = "fake"

    def __init__(self, reply: str, *, delay: float = 0.0) -> None:
        self.reply = reply
        self.delay = delay
        self.prompts: list[str] = []

    async def complete(self, *, system: str, user: str, max_tokens: int) -> str:
        self.prompts.append(user)
        if self.delay:
            await asyncio.sleep(self.delay)
        return self.reply


def test_parse_requires_grounded_quote() -> None:
    good = parse_verdict(
        '{"label": "supported", "evidence": 1, "quote": "给予50万元奖励", "reason": "r"}', EVIDENCE
    )
    assert good.label is ClaimVerdictLabel.SUPPORTED
    invented = parse_verdict(
        '{"label": "supported", "evidence": 1, "quote": "给予80万元奖励"}', EVIDENCE
    )
    assert invented.label is ClaimVerdictLabel.NOT_SUPPORTED
    assert invented.check == "ungrounded_quote"
    out_of_range = parse_verdict(
        '{"label": "contradicted", "evidence": 3, "quote": "给予50万元奖励"}', EVIDENCE
    )
    assert out_of_range.label is ClaimVerdictLabel.NOT_SUPPORTED


def test_parse_fails_closed_on_malformed_output() -> None:
    for raw in ("no json here", "{bad json}", '{"label": "maybe"}', "[1, 2]"):
        verdict = parse_verdict(raw, EVIDENCE)
        assert verdict.label is ClaimVerdictLabel.NOT_SUPPORTED
        assert verdict.check == "judge_error"


def test_prompt_numbers_evidence_and_respects_budget() -> None:
    prompt = build_prompt("园区可获50万元", ["甲" * 5000, "乙" * 5000], max_chars=1000)
    assert prompt is not None
    assert "[1]" in prompt.user and "[2]" in prompt.user
    assert prompt.total_chars <= 1000  # v2: system + user, a hard cap


async def test_budget_and_timeout_fail_closed() -> None:
    reply = '{"label": "supported", "evidence": 1, "quote": "给予50万元奖励"}'
    judge = LLMClaimJudge(FakeClient(reply), JudgeBudget(max_calls=1))
    session = judge.session()  # v2: the budget belongs to one request
    first = await judge.judge("园区可获50万元奖励", EVIDENCE, session)
    second = await judge.judge("园区可获50万元奖励", EVIDENCE, session)
    assert first.label is ClaimVerdictLabel.SUPPORTED
    assert second.check == "budget_exhausted"
    slow = LLMClaimJudge(FakeClient(reply, delay=0.2), JudgeBudget(timeout_s=0.01))
    timed_out = await slow.judge("园区可获50万元奖励", EVIDENCE)
    assert timed_out.label is ClaimVerdictLabel.NOT_SUPPORTED
    assert timed_out.check == "judge_error"


class StubJudge:
    name = "stub"

    def __init__(self, label: ClaimVerdictLabel) -> None:
        self.label = label
        self.claims: list[str] = []

    def session(self) -> JudgeSession:
        return JudgeSession(100)

    async def judge(
        self, claim: str, evidence_texts: object, session: JudgeSession | None = None
    ) -> JudgeVerdict:
        self.claims.append(claim)
        return JudgeVerdict(self.label, "stub", "")


def _request(answer: str) -> VerificationInput:
    hits = (RetrievalHit("c0", "d0", EVIDENCE[0], "文件", "u", 1.0),)
    return VerificationInput("q", answer, hits)


async def test_hybrid_without_judge_equals_rules() -> None:
    for answer in ("考核优秀的园区可获得50万元奖励。", "考核优秀的园区可获得80万元奖励。"):
        rules = ClaimRulesVerifier().verify_sync(_request(answer))
        hybrid = await HybridClaimVerifier().verify(_request(answer))
        assert hybrid.accepted is rules.accepted


async def test_hybrid_rules_veto_and_escalation() -> None:
    approve = StubJudge(ClaimVerdictLabel.SUPPORTED)
    verifier = HybridClaimVerifier(judge=approve)
    contradicted = await verifier.verify(_request("考核优秀的园区可获得80万元奖励。"))
    assert not contradicted.accepted and approve.claims == []  # rules veto, no escalation
    paraphrase = await verifier.verify(_request("评比第一档次的园区能领到奖金。"))
    assert paraphrase.accepted and paraphrase.metadata["escalated"] == 1
    capped = HybridClaimVerifier(judge=approve, policy=HybridPolicy(max_escalations=0))
    result = await capped.verify(_request("评比第一档次的园区能领到奖金。"))
    assert not result.accepted
    assert result.claim_verdicts[0].check.startswith("budget_exhausted")  # v2


async def test_nli_judge_adapter() -> None:
    class Backend:
        name = "toy"

        async def score(self, premise: str, hypothesis: str) -> EntailmentScores:
            hit = "50万元" in premise and "50万元" in hypothesis
            return EntailmentScores(0.9 if hit else 0.1, 0.05, 0.05)

    judge = NLIClaimJudge(Backend())
    assert (await judge.judge("园区获50万元", EVIDENCE)).label is ClaimVerdictLabel.SUPPORTED
    assert (await judge.judge("园区获80万元", EVIDENCE)).label is ClaimVerdictLabel.NOT_SUPPORTED
