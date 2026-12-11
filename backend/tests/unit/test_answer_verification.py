"""Verifier abstraction, offline prototype checks and shadow mode.

Synthetic passages below come from scripts/audit/probe_answer_validator.py
(the audit's dev probe). They are regression fixtures, not evaluation data.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from app.config import Settings
from app.llm import AnswerResult
from app.rag.evidence import EvidenceSufficiencyGate
from app.rag.verification import (
    Claim,
    ClaimVerdictLabel,
    CompositeAnswerVerifier,
    LexicalAnswerVerifier,
    VerificationInput,
    VerificationResult,
)
from app.rag.verification.rules import (
    ActorBindingCheck,
    NegationPolarityCheck,
    NumericConsistencyCheck,
    numeric_mentions,
    parse_chinese_number,
    split_claims,
)
from app.retrieval.models import RetrievalHit
from tests.unit.test_chat_grounding import _service

REPO = Path(__file__).resolve().parents[3]
QUERY_1 = "四川省科技型中小企业评价工作由谁负责，有什么要求？"
EVIDENCE_1 = (
    "评价机构应当在2025年6月30日前完成材料审核。企业不得重复申报，对弄虚作假的企业，"
    "三年内不得参与评价。省科技厅负责组织实施，各市（州）科技局负责初审。"
)


TITLE_1 = "四川省科技型中小企业评价工作通知"


def _hit(content: str = EVIDENCE_1, title: str = TITLE_1) -> RetrievalHit:
    return RetrievalHit(
        "c1",
        "d1",
        content,
        title,
        "https://example.gov.cn/1",
        0.9,
        metadata={"official_status": "official"},
    )


def _verify(verifier, answer: str, query: str = QUERY_1, hit: RetrievalHit | None = None):
    return asyncio.run(verifier.verify(VerificationInput(query, answer, (hit or _hit(),))))


# --------------------------------------------------------------------------- #
# Behaviour preservation
# --------------------------------------------------------------------------- #
def _challenge_items() -> list[dict[str, str]]:
    path = REPO / "data" / "evaluation" / "v2" / "verifier_challenge_v0.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_lexical_verifier_reproduces_gate_decisions_exactly() -> None:
    gate = EvidenceSufficiencyGate()
    verifier = LexicalAnswerVerifier(gate)
    items = _challenge_items()
    assert len(items) == 60
    for item in items:
        hit = _hit(item["evidence"], item["title"])
        expected = gate.validate_answer(
            query=item["query"], answer=item["answer"], cited_hits=[hit]
        )
        result = _verify(verifier, item["answer"], item["query"], hit)
        assert result.decision == expected
        assert result.accepted is expected.sufficient
        assert result.reason == expected.reason
        assert result.verifier == "lexical-constraint-v1"


# --------------------------------------------------------------------------- #
# Known lexical-validator defects (audit E-02). strict xfail: if the lexical
# validator is ever fixed these start passing and the suite fails, forcing the
# expectation to be updated deliberately.
# --------------------------------------------------------------------------- #
LEXICAL_FALSE_ACCEPTS = {
    "negation_flip": "省科技厅负责组织实施，各市（州）科技局负责初审；企业可以重复申报。",
    "role_swap": "各市（州）科技局负责组织实施，省科技厅负责初审；企业不得重复申报。",
    "number_change": "对弄虚作假的企业，五年内不得参与评价，省科技厅负责组织实施。",
    "unsupported_addition": "省科技厅负责组织实施，并对通过评价的企业给予一次性奖励。",
}


@pytest.mark.parametrize("answer", LEXICAL_FALSE_ACCEPTS.values(), ids=LEXICAL_FALSE_ACCEPTS)
@pytest.mark.xfail(strict=True, reason="lexical validator false accept (audit E-02)")
def test_lexical_validator_rejects_unfaithful_answer(answer: str) -> None:
    result = _verify(LexicalAnswerVerifier(EvidenceSufficiencyGate()), answer)
    assert not result.accepted


@pytest.mark.xfail(strict=True, reason="lexical validator false reject of a paraphrase (E-02)")
def test_lexical_validator_accepts_faithful_paraphrase() -> None:
    answer = "该项工作由省级科技主管部门牵头，市州科技部门先行审查；同一家公司只能提交一次申请。"
    result = _verify(LexicalAnswerVerifier(EvidenceSufficiencyGate()), answer)
    assert result.accepted


@pytest.mark.asyncio
@pytest.mark.xfail(strict=True, reason="Chinese-numeral value not checked by lexical validator")
async def test_lexical_pipeline_rejects_chinese_numeral_fabrication() -> None:
    # Found while writing the Phase 1 trace tests: the full chat pipeline
    # accepts a fabricated amount written in Chinese numerals.
    service = await _service(
        AnswerResult(answer="月球基地将提供三千亿元补助。", cited_chunk_ids=["chunk-1"])
    )
    answer = await service.answer("软件企业有哪些研发支持措施？")
    assert answer.refusal


# --------------------------------------------------------------------------- #
# Prototype checks (rules-v0)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("十", 10),
        ("十五", 15),
        ("两", 2),
        ("一百二十", 120),
        ("两千", 2000),
        ("五百万", 5_000_000),
        ("三千亿", 300_000_000_000),
        ("三亿五千万", 350_000_000),
        ("一万零五", 10_005),
        ("一点五", 1.5),
        ("万", None),
        ("百", None),
        ("abc", None),
        ("", None),
    ],
)
def test_parse_chinese_number(text: str, value: float | None) -> None:
    assert parse_chinese_number(text) == value


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("贴息1.5个百分点，期限不超过2年", [(1.5, "pct_point"), (2, "duration_year")]),
        ("补贴一个半百分点的利息，最长补两年", [(1.5, "pct_point"), (2, "duration_year")]),
        ("单个项目最多补五百万元", [(5_000_000, "cny")]),
        ("500万元", [(5_000_000, "cny")]),
        ("百分之五", [(5, "pct")]),
        ("百分之百", [(100, "pct")]),
        ("六成", [(60, "pct")]),
        ("2025年9月30日前", [(2025, "calendar_year"), (9, "month"), (30, "day")]),
        ("每千瓦给予200元", [(200, "cny")]),
        ("第3条规定", []),
        ("完成验收", []),
    ],
)
def test_numeric_mentions(text: str, expected: list[tuple[float, str]]) -> None:
    assert [(mention.value, mention.unit) for mention in numeric_mentions(text)] == expected


def test_numeric_check_accepts_equivalent_surface_forms() -> None:
    evidence = ["中央财政按贷款本金给予1.5个百分点的贴息，贴息期限不超过2年。"]
    claim = Claim(0, "财政按本金补贴一个半百分点的利息，最长补两年")
    assert NumericConsistencyCheck().check(claim, evidence) is None


def test_numeric_check_flags_changed_and_invented_values() -> None:
    check = NumericConsistencyCheck()
    changed = check.check(Claim(0, "五年内不得参与评价"), [EVIDENCE_1])
    assert changed is not None and changed.label is ClaimVerdictLabel.CONTRADICTED
    invented = check.check(Claim(0, "补助三千亿元"), [EVIDENCE_1])
    assert invented is not None and invented.label is ClaimVerdictLabel.NOT_SUPPORTED
    # Values echoed from the question are not fabrications.
    assert check.check(Claim(0, "2025年以后的政策"), [EVIDENCE_1], "2025年以后有哪些政策") is None


def test_negation_check_flags_polarity_flip_only_on_matching_clause() -> None:
    check = NegationPolarityCheck()
    flipped = check.check(Claim(0, "企业可以重复申报"), [EVIDENCE_1])
    assert flipped is not None and flipped.label is ClaimVerdictLabel.CONTRADICTED
    assert check.check(Claim(0, "企业不得重复申报"), [EVIDENCE_1]) is None
    # Bound expressions (不超过) are not negations.
    bound = ["贴息期限不超过2年。"]
    assert check.check(Claim(0, "贴息期限不超过2年"), bound) is None
    # Unrelated clauses are not compared.
    assert check.check(Claim(0, "企业可以申请贷款贴息"), [EVIDENCE_1]) is None


def test_actor_binding_check_flags_role_swap() -> None:
    check = ActorBindingCheck()
    swapped = check.check(Claim(0, "各市（州）科技局负责组织实施，省科技厅负责初审"), [EVIDENCE_1])
    assert swapped is not None and swapped.label is ClaimVerdictLabel.CONTRADICTED
    faithful = Claim(0, "省科技厅负责组织实施，各市（州）科技局负责初审")
    assert check.check(faithful, [EVIDENCE_1]) is None


def test_split_claims_drops_inline_citation_notes() -> None:
    claims = split_claims(
        "企业不得重复申报（依据：12345678-1234-1234-1234-123456789abc）。省科技厅负责组织实施；"
    )
    assert [claim.text for claim in claims] == ["企业不得重复申报", "省科技厅负责组织实施"]


@pytest.mark.parametrize(
    ("name", "answer"),
    [
        (name, answer)
        for name, answer in LEXICAL_FALSE_ACCEPTS.items()
        if name != "unsupported_addition"
    ],
)
def test_composite_rejects_lexical_false_accepts(name: str, answer: str) -> None:
    gate = EvidenceSufficiencyGate()
    composite = CompositeAnswerVerifier(LexicalAnswerVerifier(gate))
    result = _verify(composite, answer)
    assert not result.accepted, name
    assert result.reason.startswith(("claim_contradicted:", "claim_not_supported:"))
    assert result.metadata["base_reason"] == "answer_supported_by_citations"


def test_composite_never_overrides_a_base_rejection() -> None:
    class Reject:
        name = "reject"

        async def verify(self, request: VerificationInput) -> VerificationResult:
            return VerificationResult("reject", False, "base_rejected")

    result = _verify(CompositeAnswerVerifier(Reject()), "省科技厅负责组织实施。")
    assert not result.accepted
    assert result.reason == "base_rejected"


def test_composite_keeps_faithful_extractive_answer() -> None:
    gate = EvidenceSufficiencyGate()
    result = _verify(
        CompositeAnswerVerifier(LexicalAnswerVerifier(gate)),
        "省科技厅负责组织实施，各市（州）科技局负责初审；企业不得重复申报。",
    )
    assert result.accepted
    assert result.claim_verdicts == ()


# --------------------------------------------------------------------------- #
# Shadow mode
# --------------------------------------------------------------------------- #
FAITHFUL_CHAT = "软件企业研发投入可以申请资金补助。"


class _Raising:
    name = "raising"

    async def verify(self, request: VerificationInput) -> VerificationResult:
        raise RuntimeError("secret-token-should-not-appear")


class _Slow:
    name = "slow"

    async def verify(self, request: VerificationInput) -> VerificationResult:
        await asyncio.sleep(1)
        return VerificationResult("slow", False, "too_late")


class _AlwaysReject:
    name = "always-reject"

    async def verify(self, request: VerificationInput) -> VerificationResult:
        return VerificationResult("always-reject", False, "shadow_says_no")


@pytest.mark.asyncio
async def test_shadow_verifiers_never_change_the_answer() -> None:
    baseline = await _service(AnswerResult(answer=FAITHFUL_CHAT, cited_chunk_ids=["chunk-1"]))
    expected = await baseline.answer("软件企业有哪些研发支持措施？")

    shadowed = await _service(AnswerResult(answer=FAITHFUL_CHAT, cited_chunk_ids=["chunk-1"]))
    gate = shadowed.evidence_gate
    shadowed.shadow_verifiers = (
        _AlwaysReject(),
        _Raising(),
        _Slow(),
        CompositeAnswerVerifier(LexicalAnswerVerifier(gate)),
    )
    shadowed.shadow_timeout_seconds = 0.05
    actual = await shadowed.answer("软件企业有哪些研发支持措施？")

    assert actual.refusal is expected.refusal is False
    assert actual.answer == expected.answer
    assert actual.citations == expected.citations
    assert actual.refusal_reasons == expected.refusal_reasons
    payload = shadowed.repository.trace.evidence_decision_json["shadow_verification"]
    assert payload["mode"] == "shadow"
    assert payload["primary"] == {
        "verifier": "lexical-constraint-v1",
        "accepted": True,
        "reason": "answer_supported_by_citations",
    }
    by_name = {item["verifier"]: item for item in payload["results"]}
    assert by_name["always-reject"]["accepted"] is False
    assert by_name["always-reject"]["agrees_with_primary"] is False
    assert by_name["raising"]["error"] == "RuntimeError:unexpected"
    assert by_name["slow"]["error"].startswith("TimeoutError")
    assert by_name["lexical+rules-v0"]["agrees_with_primary"] is True
    assert "secret-token" not in json.dumps(payload)


@pytest.mark.asyncio
async def test_shadow_is_off_by_default() -> None:
    service = await _service(AnswerResult(answer=FAITHFUL_CHAT, cited_chunk_ids=["chunk-1"]))
    await service.answer("软件企业有哪些研发支持措施？")
    assert service.repository.trace.evidence_decision_json["shadow_verification"] is None
    assert Settings(_env_file=None).answer_shadow_verifiers == []


def test_shadow_setting_builds_only_known_verifiers(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.runtime import _shadow_verifiers

    monkeypatch.setenv("ODIRAG_ANSWER_SHADOW_VERIFIERS", '["lexical+rules-v0"]')
    settings = Settings(_env_file=None)
    verifiers = _shadow_verifiers(settings, EvidenceSufficiencyGate())
    assert [verifier.name for verifier in verifiers] == ["lexical+rules-v0"]

    monkeypatch.setenv("ODIRAG_ANSWER_SHADOW_VERIFIERS", '["nli-unknown"]')
    with pytest.raises(ValueError):
        Settings(_env_file=None)
