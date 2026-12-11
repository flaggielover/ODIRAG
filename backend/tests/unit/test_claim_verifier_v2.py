"""claims-rules-v2 regression tests for review findings V7-01 and V7-02.

Every finding gets the reviewer's example plus structurally different
counterexamples (other word order, other construction, the correct variant
that must still pass). The examples are written for these tests; none is taken
from a held-out set.
"""

from __future__ import annotations

import pytest

from app.rag.verification import VerificationInput
from app.rag.verification.claim_verifier import ALGORITHM_ID, ClaimRulesVerifier
from app.rag.verification.claims import AtomicClaimExtractor, ClaimKind, is_pure_meta
from app.rag.verification.semantics import (
    DateMention,
    Quantity,
    condition_conjuncts,
    condition_strength,
    date_relation,
    directed_relations,
    exceptions,
    negation_scope,
    normalise_numbers,
    quantities,
    quantity_relation,
)
from app.retrieval.models import RetrievalHit

UUIDS = (
    "0b9e6c1a-1111-4222-8333-944455556666",
    "0b9e6c1a-2222-4222-8333-944455556666",
    "0b9e6c1a-3333-4222-8333-944455556666",
)


def _result(answer: str, *evidence: str) -> tuple[bool, str, list[str], list[str]]:
    hits = tuple(
        RetrievalHit(UUIDS[index], f"d{index}", text, "文件", "https://example.gov/x", 1.0)
        for index, text in enumerate(evidence)
    )
    result = ClaimRulesVerifier().verify_sync(VerificationInput("问题", answer, hits))
    return (
        result.accepted,
        result.reason,
        [verdict.check for verdict in result.claim_verdicts],
        list(result.metadata["citation_status"]),
    )


def _accepts(answer: str, *evidence: str) -> bool:
    return _result(answer, *evidence)[0]


def _checks(answer: str, *evidence: str) -> list[str]:
    return _result(answer, *evidence)[2]


def test_algorithm_identity_is_new() -> None:
    assert ALGORITHM_ID == "claims-rules-v2"
    assert ClaimRulesVerifier().name == "claims-rules-v2"
    assert AtomicClaimExtractor.name == "atomic-v2"


# --------------------------------------------------------------------------- #
# V7-01 citation binding
# --------------------------------------------------------------------------- #
FIRST = "首次认定的企业给予30万元奖励。"
AGAIN = "重新认定的企业给予10万元奖励。"


def test_swapped_citations_are_rejected_and_correct_ones_accepted() -> None:
    swapped = "首次认定的企业给予30万元奖励[2]，重新认定的企业给予10万元奖励[1]。"
    accepted, _, checks, statuses = _result(swapped, FIRST, AGAIN)
    assert not accepted
    assert all(check.startswith("citation_binding") for check in checks)
    assert statuses == ["unbound", "unbound"]
    correct = "首次认定的企业给予30万元奖励[1]，重新认定的企业给予10万元奖励[2]。"
    accepted, _, _, statuses = _result(correct, FIRST, AGAIN)
    assert accepted and statuses == ["bound", "bound"]


def test_sentence_final_markers_bind_every_claim_of_the_sentence() -> None:
    answer = "首次认定的企业给予30万元奖励，重新认定的企业给予10万元奖励[1][2]。"
    accepted, _, _, statuses = _result(answer, FIRST, AGAIN)
    assert accepted and statuses == ["bound"]  # one claim, cited by both markers
    answer = "首次认定的企业给予30万元奖励，此外重新认定的企业给予10万元奖励[1][2]。"
    accepted, _, _, statuses = _result(answer, FIRST, AGAIN)
    assert accepted and statuses == ["bound", "bound"]


def test_marker_after_a_comma_binds_to_the_clause_before_it() -> None:
    claims = AtomicClaimExtractor().extract("企业可申请补贴，[1] 但须先完成登记[2]。", UUIDS)
    assert [claim.citations for claim in claims] == [(1,), (2,)]


def test_unmarked_claim_inherits_the_next_marker_then_the_previous_one() -> None:
    claims = AtomicClaimExtractor().extract("补助为每人2000元，并且须在年底前申领[2]。", UUIDS)
    assert [claim.citations for claim in claims] == [(2,), (2,)]
    claims = AtomicClaimExtractor().extract("补助为每人2000元[1]，并且须在年底前申领。", UUIDS)
    assert [claim.citations for claim in claims] == [(1,), (1,)]


@pytest.mark.parametrize(
    "answer",
    [
        "首次认定的企业给予30万元奖励（依据：99999999-9999-4999-8999-999999999999）。",
        "首次认定的企业给予30万元奖励【99999999-9999-4999-8999-999999999999】。",
        "首次认定的企业给予30万元奖励[3]。",
    ],
)
def test_unknown_citation_is_invalid_even_when_the_claim_is_true(answer: str) -> None:
    accepted, reason, _, statuses = _result(answer, FIRST)
    assert not accepted and reason == "claim_not_supported:citation_invalid"
    assert statuses == ["invalid"]


def test_known_uuid_and_bracketed_uuid_resolve() -> None:
    assert _accepts(f"首次认定的企业给予30万元奖励（依据：{UUIDS[1]}）。", AGAIN, FIRST)
    assert _accepts(f"首次认定的企业给予30万元奖励【{UUIDS[0]}】。", FIRST)


def test_contradiction_survives_an_invalid_citation() -> None:
    accepted, reason, _, statuses = _result("首次认定的企业给予50万元奖励[7]。", FIRST)
    assert not accepted and reason.startswith("claim_contradicted")
    assert statuses == ["invalid"]


@pytest.mark.parametrize(
    "text",
    [
        "上述补贴无需申报",  # negation
        "上述补贴每户5000元",  # amount
        "上述政策自2027年起施行",  # time
        "以上补贴由区财政局拨付",  # subject / role
        "如需申请须先经区人社局审核",  # condition / obligation
        "上述补贴可以重复申领",  # modality
        "详见附件，补贴不超过5000元",
    ],
)
def test_meta_prefix_does_not_exempt_factual_content(text: str) -> None:
    assert not is_pure_meta(text)
    (claim,) = AtomicClaimExtractor().extract(text + "。")[:1]
    assert claim.kind is not ClaimKind.META


@pytest.mark.parametrize(
    "text",
    ["以上内容仅供参考", "详见附件", "具体以当地公布为准", "如需了解更多，请咨询当地人社部门"],
)
def test_pure_reference_text_is_meta(text: str) -> None:
    assert is_pure_meta(text)


def test_meta_like_factual_claim_is_verified() -> None:
    evidence = "首次认定的企业给予30万元奖励，须于每年3月申报。"
    accepted, _, checks, _ = _result(
        "首次认定的企业给予30万元奖励[1]。上述补贴无需申报。", evidence
    )
    assert not accepted and "meta" not in checks


# --------------------------------------------------------------------------- #
# V7-02 numbers
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1,000元", "1000元"),
        ("1，000元", "1000元"),
        ("１０００元", "1000元"),
        ("1,234,567元", "1234567元"),
        ("12,34", "12,34"),  # not a thousands pattern: left alone
        ("[1,2]", "[1,2]"),
    ],
)
def test_normalise_numbers(raw: str, expected: str) -> None:
    assert normalise_numbers(raw) == expected


@pytest.mark.parametrize(
    ("claim", "evidence"),
    [
        ("每人补助1,000元。", "每人补助1000元。"),
        ("每人补助1，000元。", "每人补助1000元。"),
        ("每人补助1000元。", "每人补助1,000元。"),
        ("每人补助一千元。", "每人补助1000元。"),
        ("每人补助1.5万元。", "每人补助15,000元。"),
        ("每人补助三千五百元。", "每人补助3500元。"),
        ("补贴比例为百分之五。", "补贴比例为5%。"),
    ],
)
def test_number_spellings_support_each_other(claim: str, evidence: str) -> None:
    assert _accepts(claim, evidence)


def test_thousands_separator_does_not_split_the_claim() -> None:
    (claim,) = AtomicClaimExtractor().extract("每人补助1,000元。")
    assert claim.text == "每人补助1000元"
    assert not _accepts("每人补助1,000元。", "每人补助2000元。")


@pytest.mark.parametrize(
    "text",
    [
        "补贴最低标准为每户5000元",
        "每户最低可获得补贴5000元",
        "最低补贴标准为每户5000元",
        "补贴金额最低为5000元",
        "每户补贴不低于5000元",
        "每户补贴5000元以上",
    ],
)
def test_lower_bound_is_read_across_the_clause(text: str) -> None:
    (quantity,) = quantities(text)
    assert quantity.comparator == ">="


@pytest.mark.parametrize(
    ("claim", "evidence"),
    [
        ("补贴最低标准为每户5000元。", "补贴最高标准为每户5000元。"),
        ("每户最低可获得补贴5000元。", "每户最高可获得补贴5000元。"),
        ("最低补贴标准为每户5000元。", "最高补贴标准为每户5000元。"),
        ("补贴金额最高为5000元。", "补贴金额最低为5000元。"),
    ],
)
def test_upper_vs_lower_bound_is_contradicted(claim: str, evidence: str) -> None:
    accepted, reason, _, _ = _result(claim, evidence)
    assert not accepted and reason == "claim_contradicted:quantity_comparator"


def test_strict_comparators_must_touch_the_number() -> None:
    (quantity,) = quantities("收入低于当地平均水平的家庭补助500元")
    assert quantity.comparator == "="
    first, second = quantities("年龄不超过35周岁的毕业生给予5000元")
    assert (first.comparator, second.comparator) == ("<=", "=")


@pytest.mark.parametrize(
    ("claim", "evidence", "outcome"),
    [
        ("每户补贴最高5000元。", "每户补贴最高5000元。", "accept"),
        ("每户补贴5000元。", "每户补贴最高5000元。", "quantity_bound"),  # exact for a cap
        ("每户补贴3000元。", "每户补贴不超过5000元。", "quantity_bound"),
        ("每户补贴6000元。", "每户补贴最高5000元。", "contradicted"),  # beyond the cap
        ("每户补贴最高6000元。", "每户补贴最高5000元。", "contradicted"),
        ("每户补贴不超过5000元。", "每户补贴5000元。", "accept"),  # inclusive bound, same value
        ("补贴最高5万元。", "补贴3至5万元。", "accept"),  # the range end as the cap
        ("补贴不低于3万元。", "补贴3万至5万元。", "accept"),
        ("补贴4万元。", "补贴3至5万元。", "quantity_bound"),  # inside the range
        ("补贴6万元。", "补贴3至5万元。", "contradicted"),  # outside the range
        ("补贴3万至5万元。", "补贴3至5万元。", "accept"),
        ("补贴3至6万元。", "补贴3至5万元。", "contradicted"),
        ("办理时限为3-5个工作日。", "办理时限为3至5个工作日。", "accept"),
    ],
)
def test_exact_bound_and_range_semantics(claim: str, evidence: str, outcome: str) -> None:
    accepted, reason, checks, _ = _result(claim, evidence)
    if outcome == "accept":
        assert accepted, reason
    elif outcome == "contradicted":
        assert not accepted and reason.startswith("claim_contradicted"), reason
    else:
        assert not accepted and outcome in checks, reason


def test_quantity_relation_table() -> None:
    def q(value: float, comparator: str, high: float | None = None) -> Quantity:
        return Quantity(value, "cny", comparator, "", 0, 0, high)

    assert quantity_relation(q(5, "="), q(5, "=")) == "entails"
    assert quantity_relation(q(5, "="), q(5, "<=")) == "unknown"
    assert quantity_relation(q(6, "="), q(5, "<=")) == "contradicts"
    assert quantity_relation(q(5, "<="), q(5, ">=")) == "contradicts"
    assert quantity_relation(q(5, "<"), q(5, "<=")) == "unknown"
    assert quantity_relation(q(4, ">"), q(5, "=")) == "unknown"
    assert quantity_relation(q(5, ">"), q(5, "=")) == "contradicts"  # strict bound excludes 5
    assert quantity_relation(q(3, "range", 5), q(3, "range", 5)) == "entails"
    assert quantity_relation(
        Quantity(5, "cny", "=", "", 0, 0), Quantity(5, "ratio", "=", "", 0, 0)
    ) == ("unknown")


# --------------------------------------------------------------------------- #
# V7-02 conditions, qualifiers, negation scope, exceptions
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("claim", "evidence"),
    [
        (
            "在本市缴纳社保的毕业生可申请补贴。",
            "在本市缴纳社保且完成就业登记的毕业生可申请补贴。",
        ),
        (
            "具有本市户籍的居民可申请补贴。",
            "年满十八周岁并具有本市户籍的居民可申请补贴。",
        ),
        (
            "如企业注册在本区，可获得奖励。",
            "如企业注册在本区并且年营业收入超过500万元，可获得奖励。",
        ),
    ],
)
def test_dropped_conjoined_condition_is_not_supported(claim: str, evidence: str) -> None:
    accepted, _, checks, _ = _result(claim, evidence)
    assert not accepted and "condition_dropped" in checks


def test_keeping_every_condition_or_dropping_a_predicate_conjunct_passes() -> None:
    evidence = "在本市缴纳社保且完成就业登记的毕业生可申请补贴。"
    assert _accepts("在本市缴纳社保且完成就业登记的毕业生可申请补贴。", evidence)
    assert _accepts("企业应当按时申报。", "企业应当按时申报并提交材料。")
    assert condition_conjuncts("企业应当按时申报并提交材料") == ()


@pytest.mark.parametrize(
    ("claim", "evidence", "check"),
    [
        (
            "取得高新技术企业资质的企业即可申请补贴。",
            "只有取得高新技术企业资质的企业才能申请补贴。",
            "condition_strength",
        ),
        (
            "只要取得资质就能申请补贴。",
            "取得资质的企业方可申请补贴。",
            "condition_strength",
        ),
        (
            "只有取得资质的企业才能申请补贴。",
            "取得资质的企业即可申请补贴。",
            "condition_necessity",
        ),
    ],
)
def test_necessary_and_sufficient_conditions_are_not_interchangeable(
    claim: str, evidence: str, check: str
) -> None:
    accepted, _, checks, _ = _result(claim, evidence)
    assert not accepted and check in checks


def test_necessary_condition_claimed_for_an_obligation_passes() -> None:
    assert _accepts("须经区人社局审核方可发放补贴。", "补贴发放前应当经区人社局审核。")


@pytest.mark.parametrize(
    "evidence",
    [
        "非本市注册企业不得申报。",
        "不符合条件的企业不予受理申报。",
        "未在本市注册的企业，不得申报。",
    ],
)
def test_prohibition_for_the_complement_is_a_necessary_condition(evidence: str) -> None:
    assert condition_strength(evidence) == "necessary"


@pytest.mark.parametrize(
    ("claim", "evidence"),
    [
        ("补贴期限不超过3年。", "补贴期限原则上不超过3年。"),
        ("企业不得重复申报。", "企业一般不得重复申报。"),
    ],
)
def test_dropped_qualifier_is_not_supported(claim: str, evidence: str) -> None:
    accepted, _, checks, _ = _result(claim, evidence)
    assert not accepted and "qualifier_dropped" in checks
    assert _accepts(evidence, evidence)


def test_negation_scope_partial_vs_total() -> None:
    assert negation_scope("并非所有企业都可以申请补贴") == "partial"
    assert negation_scope("所有企业都不能申请补贴") == "total"
    assert negation_scope("企业均不得重复申报") == "total"
    accepted, _, checks, _ = _result("所有企业都不能申请补贴。", "并非所有企业都可以申请补贴。")
    assert not accepted and "negation_scope" in checks
    # total negation stated, partial claimed: entailed.
    assert _accepts("并非所有企业都可以申请补贴。", "并非所有企业都可以申请补贴。")


@pytest.mark.parametrize(
    "evidence",
    [
        "企业可享受减免，小微企业不适用。",
        "除小微企业外，企业均可享受减免。",
        "企业可享受减免，但小微企业除外。",
        "企业可享受减免。本办法不适用于小微企业。",
    ],
)
def test_universal_claim_over_an_exclusion_is_contradicted(evidence: str) -> None:
    accepted, reason, _, _ = _result("所有企业均可享受减免。", evidence)
    assert not accepted and reason == "claim_contradicted:exception_ignored", reason
    accepted, reason, _, _ = _result("小微企业可享受减免。", evidence)
    assert not accepted and reason.startswith("claim_contradicted"), reason


def test_exception_rule_is_the_text_before_a_trailing_exclusion() -> None:
    (exclusion,) = exceptions("企业可享受减免，小微企业不适用")
    assert (exclusion.excluded, exclusion.predicate) == ("小微企业", "企业可享受减免")
    (exclusion,) = exceptions("本办法不适用于小微企业")
    assert (exclusion.excluded, exclusion.predicate) == ("小微企业", "")


def test_non_universal_claim_matching_the_general_rule_passes() -> None:
    # Documented decision: the general rule as stated is not contradicted.
    assert _accepts("企业可享受减免。", "企业可享受减免，小微企业不适用。")


# --------------------------------------------------------------------------- #
# V7-02 subjects and relation direction
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("claim", "evidence"),
    [
        ("企业向区县财政部门报送材料。", "区县财政部门向企业报送材料。"),
        ("企业将补贴资金拨付至区财政局。", "区财政局将补贴资金拨付至企业。"),
        ("申请人向街道办事处提交申请表。", "街道办事处向申请人提交申请表。"),
    ],
)
def test_swapped_agent_and_recipient_is_contradicted(claim: str, evidence: str) -> None:
    accepted, reason, _, _ = _result(claim, evidence)
    assert not accepted and reason == "claim_contradicted:relation_direction", reason
    assert _accepts(evidence, evidence)


def test_directed_relations_strip_modal_words() -> None:
    (relation,) = directed_relations("申请人应当向区人社局提交材料")
    assert (relation.agent, relation.verb, relation.recipient) == ("申请人", "提交", "区人社局")


# --------------------------------------------------------------------------- #
# V7-02 directional date precision
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("claim", "evidence", "outcome"),
    [
        ("办法自2027年5月1日起施行。", "办法自5月1日起施行。", "date_precision"),
        ("申报截止日期为2027年5月15日。", "申报截止日期为2027年5月。", "date_precision"),
        ("申报截止日期为2027年5月。", "申报截止日期为2027年5月15日。", "accept"),
        ("办法自5月1日起施行。", "办法自2027年5月1日起施行。", "accept"),
        ("办法自2027年6月1日起施行。", "办法自2027年5月1日起施行。", "contradicted"),
        ("办法自2028年5月1日起施行。", "办法自5月1日起施行。", "date_precision"),
    ],
)
def test_date_precision_is_directional(claim: str, evidence: str, outcome: str) -> None:
    accepted, reason, checks, _ = _result(claim, evidence)
    if outcome == "accept":
        assert accepted, reason
    elif outcome == "contradicted":
        assert not accepted and reason.startswith("claim_contradicted"), reason
    else:
        assert not accepted and outcome in checks, reason


def test_date_relation_table() -> None:
    def d(year: int | None, month: int | None, day: int | None) -> DateMention:
        return DateMention(year, month, day, "", 0, 0)

    assert date_relation(d(2027, 5, 1), d(2027, 5, 1)) == "entails"
    assert date_relation(d(2027, 5, None), d(2027, 5, 15)) == "entails"
    assert date_relation(d(2027, 5, 15), d(2027, 5, None)) == "unknown"
    assert date_relation(d(2027, 5, 1), d(None, 5, 1)) == "unknown"
    assert date_relation(d(2027, 6, 1), d(None, 5, 1)) == "contradicts"
    assert date_relation(d(None, None, None), d(2027, 5, 1)) == "unknown"
