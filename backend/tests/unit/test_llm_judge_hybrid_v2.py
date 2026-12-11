"""hybrid-v2 / llm-judge-v2 regression tests for review findings V7-03 and V7-04.

Fake clients and stub judges stand in for models: no model is run and no API
is called. The tests cover the fail-closed plumbing only.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence

from app.rag.verification import ClaimVerdictLabel, EntailmentScores, VerificationInput
from app.rag.verification.hybrid import HybridClaimVerifier, HybridPolicy, NLIClaimJudge
from app.rag.verification.llm_judge import (
    SYSTEM_PROMPT,
    JudgeBudget,
    JudgeSession,
    JudgeVerdict,
    LLMClaimJudge,
    build_prompt,
    parse_verdict,
)
from app.retrieval.models import RetrievalHit

SUPPORTED = '{"label": "supported", "evidence": 1, "quote": "给予补助", "reason": "r"}'


class FakeClient:
    model_name = "fake"

    def __init__(self, reply: str = SUPPORTED, *, delay: float = 0.0) -> None:
        self.reply = reply
        self.delay = delay
        self.requests: list[tuple[str, str]] = []

    async def complete(self, *, system: str, user: str, max_tokens: int) -> str:
        self.requests.append((system, user))
        if self.delay:
            await asyncio.sleep(self.delay)
        return self.reply


class RecordingJudge:
    """Approves everything and records the evidence it was given."""

    name = "recording"

    def __init__(self, label: ClaimVerdictLabel = ClaimVerdictLabel.SUPPORTED) -> None:
        self.label = label
        self.calls: list[tuple[str, tuple[str, ...]]] = []

    def session(self) -> JudgeSession:
        return JudgeSession(100)

    async def judge(
        self, claim: str, evidence_texts: Sequence[str], session: JudgeSession | None = None
    ) -> JudgeVerdict:
        self.calls.append((claim, tuple(evidence_texts)))
        return JudgeVerdict(self.label, "recording", "")


def _request(answer: str, *evidence: str) -> VerificationInput:
    hits = tuple(
        RetrievalHit(f"c{i}", f"d{i}", text, "文件", "https://example.gov/x", 1.0)
        for i, text in enumerate(evidence)
    )
    return VerificationInput("问题", answer, hits)


# --------------------------------------------------------------------------- #
# V7-03 hybrid
# --------------------------------------------------------------------------- #
async def test_invalid_citation_is_never_escalated() -> None:
    judge = RecordingJudge()
    result = await HybridClaimVerifier(judge=judge).verify(
        _request("企业可获得20万元补助[99]。", "对企业给予补助。")
    )
    assert not result.accepted and judge.calls == []
    assert result.claim_verdicts[0].check == "citation_invalid"


async def test_unbound_citation_is_never_escalated() -> None:
    judge = RecordingJudge()
    result = await HybridClaimVerifier(judge=judge).verify(
        _request("企业可获得20万元补助[2]。", "对企业给予20万元补助。", "申报材料须加盖公章。")
    )
    assert not result.accepted and judge.calls == []
    assert result.metadata["citation_status"] == ["unbound"]


async def test_judge_sees_only_the_cited_evidence() -> None:
    judge = RecordingJudge()
    first, second = "办法由市财政局负责解释。", "对年度考核优秀的园区给予50万元奖励。"
    await HybridClaimVerifier(judge=judge).verify(
        _request("评比第一档次的园区能领到奖金[2]。", first, second)
    )
    assert len(judge.calls) == 1
    assert all(first not in text for text in judge.calls[0][1])
    assert any(second in text for text in judge.calls[0][1])


async def test_uncited_claim_gets_all_evidence() -> None:
    judge = RecordingJudge()
    first, second = "办法由市财政局负责解释。", "对年度考核优秀的园区给予50万元奖励。"
    await HybridClaimVerifier(judge=judge).verify(
        _request("评比第一档次的园区能领到奖金。", first, second)
    )
    assert len(judge.calls[0][1]) == 2


async def test_non_lexical_finding_behind_a_lexical_one_is_not_escalated() -> None:
    judge = RecordingJudge()
    evidence = "在本市缴纳社保且完成就业登记的毕业生可申请补贴。"
    result = await HybridClaimVerifier(judge=judge).verify(
        _request("在本市缴纳社保的应届毕业生可申请创业补贴。", evidence)
    )
    findings = result.metadata["claim_findings"][0]
    assert "condition_dropped" in findings
    assert judge.calls == [] and not result.accepted


async def test_rule_contradiction_is_never_overridden() -> None:
    judge = RecordingJudge()
    result = await HybridClaimVerifier(judge=judge).verify(
        _request("园区可获得80万元奖励。", "对年度考核优秀的园区给予50万元奖励。")
    )
    assert judge.calls == [] and not result.accepted


class FailingJudge(RecordingJudge):
    async def judge(
        self, claim: str, evidence_texts: Sequence[str], session: JudgeSession | None = None
    ) -> JudgeVerdict:
        raise RuntimeError("backend down")


class SlowJudge(RecordingJudge):
    async def judge(
        self, claim: str, evidence_texts: Sequence[str], session: JudgeSession | None = None
    ) -> JudgeVerdict:
        await asyncio.sleep(1)
        return JudgeVerdict(ClaimVerdictLabel.SUPPORTED, "slow", "")


async def test_judge_error_timeout_and_budget_are_conservative() -> None:
    weak = _request("评比第一档次的园区能领到奖金。", "对年度考核优秀的园区给予50万元奖励。")
    error = await HybridClaimVerifier(judge=FailingJudge()).verify(weak)
    assert not error.accepted and error.claim_verdicts[0].check.startswith("judge_error")
    slow = HybridClaimVerifier(judge=SlowJudge(), policy=HybridPolicy(judge_timeout_s=0.01))
    timed_out = await slow.verify(weak)
    assert not timed_out.accepted
    assert timed_out.claim_verdicts[0].check.startswith("judge_timeout")
    none_left = HybridClaimVerifier(judge=RecordingJudge(), policy=HybridPolicy(max_escalations=0))
    exhausted = await none_left.verify(weak)
    assert not exhausted.accepted
    assert exhausted.claim_verdicts[0].check.startswith("budget_exhausted")


async def test_nli_conflict_is_kept() -> None:
    class Conflicted:
        name = "toy"

        async def score(self, premise: str, hypothesis: str) -> EntailmentScores:
            if "甲" in premise:
                return EntailmentScores(0.9, 0.05, 0.05)
            return EntailmentScores(0.05, 0.05, 0.9)

    verdict = await NLIClaimJudge(Conflicted()).judge("园区获50万元", ["甲文件。", "乙文件。"])
    assert verdict.label is ClaimVerdictLabel.NOT_SUPPORTED and verdict.check == "nli_conflict"


# --------------------------------------------------------------------------- #
# V7-04 LLM judge
# --------------------------------------------------------------------------- #
def test_request_cap_covers_system_and_user_prompt() -> None:
    for count in (1, 2, 30, 120, 300):
        prompt = build_prompt("陈述" * 10, ["证据内容" * 200] * count, 6000)
        assert prompt is not None and prompt.total_chars <= 6000
    many = build_prompt("陈述", ["证据内容" * 200] * 300, 6000)
    assert many is not None and many.left_out  # items that do not fit are recorded
    assert all(many.excerpts[i - 1] == "" for i in many.left_out)


async def test_claim_too_long_for_the_cap_is_not_sent() -> None:
    client = FakeClient()
    judge = LLMClaimJudge(client, JudgeBudget(max_prompt_chars=len(SYSTEM_PROMPT) + 50))
    verdict = await judge.judge("陈述" * 100, ["对企业给予补助。"])
    assert verdict.check == "judge_error" and client.requests == []


async def test_requests_sent_to_the_client_respect_the_cap() -> None:
    client = FakeClient()
    judge = LLMClaimJudge(client, JudgeBudget(max_prompt_chars=1500))
    await judge.judge("企业可获得补助", ["对企业给予补助。" * 300] * 9)
    (system, user) = client.requests[0]
    assert len(system) + len(user) <= 1500


def test_bool_evidence_index_is_rejected() -> None:
    verdict = parse_verdict(
        '{"label": "supported", "evidence": true, "quote": "给予补助", "reason": "r"}',
        ("对企业给予补助。",),
    )
    assert verdict.label is ClaimVerdictLabel.NOT_SUPPORTED and verdict.check == "ungrounded_quote"


def test_quote_must_be_in_the_text_that_was_sent() -> None:
    evidence = ["开头" * 400 + "尾部才有的给予补助五十万元", "其他" * 400]
    prompt = build_prompt("陈述", evidence, 1200)
    assert prompt is not None and "尾部才有的" not in prompt.user
    reply = '{"label": "supported", "evidence": 1, "quote": "尾部才有的给予补助五十万元"}'
    assert parse_verdict(reply, prompt.excerpts).check == "ungrounded_quote"
    left_out = build_prompt("陈述", ["甲" * 100] + ["乙给予补助" * 100] * 80, 1200)
    assert left_out is not None and left_out.left_out
    number = left_out.left_out[0]
    reply = f'{{"label": "supported", "evidence": {number}, "quote": "乙给予补助"}}'
    assert parse_verdict(reply, left_out.excerpts).check == "ungrounded_quote"


async def test_budget_is_isolated_per_request() -> None:
    client = FakeClient('{"label": "not_supported"}')
    judge = LLMClaimJudge(client, JudgeBudget(max_calls=1))
    verifier = HybridClaimVerifier(judge=judge, policy=HybridPolicy(max_escalations=4))
    checks = []
    for _ in range(3):
        result = await verifier.verify(_request("企业可获得20万元补助。", "对企业给予补助。"))
        checks.append(result.claim_verdicts[0].check)
    assert checks == ["llm_judge<-quantity_absent"] * 3
    assert len(client.requests) == 3
