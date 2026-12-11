"""claims-rules-v1 behaviour kept by claims-rules-v2.

Semantic normalisation, atomic claims and claim-level verdicts.

Examples are written for these tests; they are not taken from the held-out sets.
"""

from __future__ import annotations

import pytest

from app.rag.verification import ClaimVerdictLabel, VerificationInput
from app.rag.verification.claim_verifier import ClaimRulesVerifier
from app.rag.verification.claims import AtomicClaimExtractor, ClaimKind
from app.rag.verification.semantics import (
    canonical_requirements,
    condition_strength,
    content_bigrams,
    dates,
    exceptions,
    exclusive_entities,
    modality,
    polarity,
    quantities,
    role_bindings,
    same_duty,
)
from app.retrieval.models import RetrievalHit


def _verify(answer: str, *evidence: str) -> tuple[bool, str, list[str]]:
    hits = tuple(
        RetrievalHit(f"c{index}", f"d{index}", text, "文件", "https://example.gov/x", 1.0)
        for index, text in enumerate(evidence)
    )
    result = ClaimRulesVerifier().verify_sync(VerificationInput("问题", answer, hits))
    return result.accepted, result.reason, [verdict.check for verdict in result.claim_verdicts]


# --------------------------------------------------------------------------- #
# semantics
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("text", "value", "unit", "comparator"),
    [
        ("补助8000元", 8000, "cny", "="),
        ("补助0.8万元", 8000, "cny", "="),
        ("补助八千元", 8000, "cny", "="),
        ("不超过二十个工作日", 20, "duration_workday", "<="),
        ("20日内办结", 20, "duration_day", "<="),
        ("比例不低于百分之十五", 0.15, "ratio", ">="),
        ("比例不能低于15%", 0.15, "ratio", ">="),
        ("最多资助三期", 3, "installment", "<="),
        ("年龄在40周岁以下", 40, "age", "<="),
    ],
)
def test_quantities_normalise_value_unit_and_bound(
    text: str, value: float, unit: str, comparator: str
) -> None:
    (quantity,) = quantities(text)
    assert quantity.value == pytest.approx(value)
    assert quantity.unit == unit
    assert quantity.comparator == comparator


def test_quantities_skip_dates_times_and_attributive_one() -> None:
    assert quantities("2025年6月30日17:00前提交") == ()
    assert [q.value for q in quantities("每个县一年推荐两次")] == [2]
    assert quantities("按5:2:3的比例拨付")[0].unit == "ratio_tuple:5:2:3"


def test_dates_absolute_formats_and_yearless() -> None:
    assert [d.key() for d in dates("自2025年7月1日起，至2025-12-31止")] == [
        (2025, 7, 1),
        (2025, 12, 31),
    ]
    assert [d.key() for d in dates("每年5月10日至6月10日")] == [(None, 5, 10), (None, 6, 10)]


def test_double_negation_is_canonicalised_before_polarity() -> None:
    assert canonical_requirements("未经备案，不得开展业务") == "须经备案方可开展业务"
    assert polarity("未经备案，不得开展业务") == 0
    assert polarity("必须经过备案才能开展业务") == 0
    assert polarity("未经备案也可以开展业务") == 1
    assert polarity("不得开展业务") == 1
    assert polarity("补助不超过10万元") == 0  # a bound is not a negation


def test_exceptions_modality_condition_and_roles() -> None:
    (exclusion,) = exceptions("除涉及商业秘密的内容外，评审结果应当公示")
    assert exclusion.excluded == "商业秘密的内容"
    assert "公示" in exclusion.predicate
    assert modality("企业应当按期报送") == "obligation"
    assert modality("企业可以自主选择") == "permission"
    assert modality("企业可获得补助") is None  # receiving a benefit is not a permission
    assert condition_strength("只有通过验收的项目才能拨付尾款") == "necessary"
    assert condition_strength("只要通过验收就一定能拨付尾款") == "sufficient"
    assert {(b.actor, b.duty) for b in role_bindings("区财政局负责资金拨付")} == {
        ("区财政局", "资金拨付")
    }
    assert same_duty("拨付", "资金拨付")


def test_exclusive_entities_and_content_bigrams() -> None:
    assert exclusive_entities("具有硕士学位的省级人才")["degree"] == frozenset({"硕士"})
    assert exclusive_entities("补贴分三年发放")["payment"] == frozenset({"分三年"})
    tokens = content_bigrams("A类项目补助5万元")
    assert "#cny=50000" in tokens
    assert "a类" in tokens


# --------------------------------------------------------------------------- #
# claims
# --------------------------------------------------------------------------- #
def test_atomic_claims_split_connectors_hedges_and_citations() -> None:
    claims = AtomicClaimExtractor().extract(
        "根据检索到的官方文件，补助标准为每人2000元[1]，并且需在年底前申领[2]。"
        "文件未明确是否可以重复申请。"
    )
    assert [claim.kind for claim in claims] == [
        ClaimKind.FACTUAL,
        ClaimKind.FACTUAL,
        ClaimKind.HEDGE,
    ]
    assert claims[0].text == "补助标准为每人2000元"
    # v2: a marker binds to the clause it follows (v1 bound both to the sentence).
    assert claims[0].citations == (1,)
    assert claims[1].citations == (2,)
    assert claims[1].text.startswith("并且")


def test_uuid_notes_resolve_to_citation_indices() -> None:
    chunk = "0b9e6c1a-1111-4222-8333-944455556666"
    (claim,) = AtomicClaimExtractor().extract(
        f"补助标准为每人2000元（依据：{chunk}）。", ["other", chunk]
    )
    assert claim.citations == (2,)
    assert "依据" not in claim.text


# --------------------------------------------------------------------------- #
# verifier
# --------------------------------------------------------------------------- #
EVIDENCE = "对新认定的技术中心给予一次性奖励20万元；对复核通过的技术中心给予奖励5万元。"


@pytest.mark.parametrize(
    ("answer", "accepted", "check"),
    [
        ("新认定的技术中心可获得一次性奖励20万元。", True, "all_checks_passed"),
        ("新认定的技术中心可获得一次性奖励二十万元。", True, "all_checks_passed"),
        ("新认定的技术中心可获得一次性奖励25万元。", False, "quantity_value"),
        ("复核通过的技术中心可获得一次性奖励20万元。", False, "quantity_value"),
        ("新认定的技术中心可获得一次性奖励20万元，并可优先推荐国家级评定。", False, None),
    ],
)
def test_values_are_bound_to_their_subject(answer: str, accepted: bool, check: str | None) -> None:
    ok, _, checks = _verify(answer, EVIDENCE)
    assert ok is accepted
    if check is not None:
        assert check in checks


def test_unit_change_and_comparator_flip_are_contradictions() -> None:
    evidence = "主管部门应当在受理后10个工作日内完成审核，补助比例不超过30%。"
    assert _verify("主管部门须在受理后10个工作日内完成审核。", evidence)[0]
    assert "quantity_unit" in _verify("主管部门须在受理后10日内完成审核。", evidence)[2]
    assert "quantity_comparator" in _verify("补助比例不低于30%。", evidence)[2]


def test_polarity_exception_and_double_negation() -> None:
    evidence = "各类社会组织均可申报，但年检不合格的社会组织除外。"
    assert _verify("年检不合格的社会组织不能申报。", evidence)[0]
    assert "exception" in _verify("年检不合格的社会组织也可以申报。", evidence)[2]
    rule = "未经主管部门同意，不得调整项目负责人。"
    assert _verify("调整项目负责人必须经过主管部门同意。", rule)[0]
    assert "polarity" in _verify("未经主管部门同意也可以调整项目负责人。", rule)[2]


def test_modality_condition_generalisation_and_roles() -> None:
    assert "modality" in _verify("企业必须参加培训。", "企业可以自愿参加培训。")[2]
    necessary = "只有完成备案的机构，才能获得运营补助。"
    assert _verify("机构必须完成备案，才能获得运营补助。", necessary)[0]
    assert "condition_strength" in _verify("只要完成备案，机构就一定能获得运营补助。", necessary)[2]
    assert (
        "over_generalization"
        in _verify("所有个体工商户都可以获得租金减免。", "对符合条件的个体工商户，给予租金减免。")[
            2
        ]
    )
    roles = "区人社局负责资格审核，区财政局负责资金拨付。"
    assert "role_binding" in _verify("资金由区人社局负责拨付。", roles)[2]


def test_hedges_cross_document_and_citation_binding() -> None:
    evidence = "本细则自2025年1月1日起施行，有效期三年。"
    assert _verify("本细则自2025年1月1日起施行，文件未说明是否收取费用。", evidence)[0]
    assert "unwarranted_hedge" in _verify("文件未明确本细则的有效期。", evidence)[2]
    first, second = (
        "甲办法规定，申报截止时间为2025年5月31日。",
        "乙办法规定，申报截止时间为2025年8月31日。",
    )
    assert _verify("申报截止时间为2025年5月31日[1]。", first, second)[0]
    accepted, reason, _ = _verify("申报截止时间为2025年5月31日[2]。", first, second)
    # v2: the cited document states another date, so the claim is contradicted there.
    assert not accepted and reason == "claim_contradicted:citation_binding:date_value"
    silent = "乙办法规定，申报材料须加盖公章。"
    accepted, reason, _ = _verify("申报截止时间为2025年5月31日[2]。", first, silent)
    assert not accepted and reason == "claim_not_supported:citation_binding"
    assert "citation_invalid" in _verify("申报截止时间为2025年5月31日[3]。", first, second)[2]
    both = ("人才可获得生活补贴。", "生活补贴每人每月3000元，最长发放三年。")
    assert _verify("人才可获得每人每月3000元的生活补贴，最长发放三年。", *both)[0]


def test_derived_and_rate_scoped_amounts() -> None:
    evidence = ("引进人才可获得购房补贴20万元。", "购房补贴分四年发放，每年发放总额的25%。")
    assert _verify("购房补贴20万元分四年发放，每年5万元。", *evidence)[0]
    assert "rate_scope" in _verify("购房补贴每年20万元，分四年发放。", *evidence)[2]


def test_no_claims_and_scores() -> None:
    hits = (RetrievalHit("c0", "d0", "补助5000元。", "文件", "u", 1.0),)
    verifier = ClaimRulesVerifier()
    empty = verifier.verify_sync(VerificationInput("q", "。", hits))
    assert not empty.accepted and empty.reason == "no_checkable_claims"
    good = verifier.verify_sync(VerificationInput("q", "补助5000元。", hits))
    bad = verifier.verify_sync(VerificationInput("q", "补助6000元。", hits))
    assert good.metadata["score"] > 0.5 > bad.metadata["score"]
    assert bad.claim_verdicts[0].label is ClaimVerdictLabel.CONTRADICTED
