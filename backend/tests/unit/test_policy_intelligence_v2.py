"""PR #9 round 2 regressions (P9-01..P9-03): extraction, repeal model, identity.

Every text is a short synthetic sentence written for these tests. Each review
finding has its original reproduction and at least one variant in a different
wording, so the tests check the rule rather than one string.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from app.policy_intelligence import (
    EffectModality,
    FactStatus,
    PolicyFactExtractor,
    PolicyKnowledgeBase,
    PolicyRecord,
    RelationKind,
    RepealScope,
    TemporalStatus,
    detect_conflicts,
    identity_groups,
)
from app.policy_intelligence.extraction import (
    add_period_minus_one_day,
    cn_number,
    jurisdiction,
)
from app.policy_intelligence.regression import check_case
from app.policy_intelligence.render import render_fact, render_status

X = PolicyFactExtractor()


def rec(
    text: str, title: str = "《甲办法》", doc: str = "d", kind: str | None = None
) -> PolicyRecord:
    return X.extract(doc, text, title=title, kind=kind)


# ---------------------------------------------------------------- P9-01 scope
@pytest.mark.parametrize(
    ("text", "excluded"),
    [
        ("《甲办法》第二条 本办法不适用于小微企业。", "小微企业"),
        ("《甲办法》 本办法不再适用于个体工商户。", "个体工商户"),
        ("《甲办法》 本办法适用于本省企业，但小微企业除外。", "小微企业"),
        ("《甲办法》 金融机构不适用本办法。", "金融机构"),
    ],
)
def test_negated_scope_is_an_exclusion_not_the_scope(text: str, excluded: str) -> None:
    record = rec(text)
    assert excluded in record.value("scope_exclusions")
    scope = record.value("scope")
    assert scope is None or excluded not in scope or "除外" in scope


# ------------------------------------------------------------- P9-01 validity
@pytest.mark.parametrize(
    ("phrase", "years", "months"),
    [
        ("有效期三年六个月", 3, 6),
        ("有效期3年6个月", 3, 6),
        ("有效期十二年", 12, 0),
        ("有效期两年半", 2, 6),
        ("有效期为18个月", 1, 6),
        ("有效期二十年", 20, 0),
    ],
)
def test_validity_period_keeps_years_and_months(phrase: str, years: int, months: int) -> None:
    record = rec(f"《甲办法》自2025年1月1日起施行，{phrase}。")
    assert record.value("validity_period") == {"years": years, "months": months}
    if months:
        assert record.get("validity_years") is None  # never truncated to whole years
    else:
        assert record.value("validity_years") == years
    window = record.get("validity_window")
    assert window is not None and window.status is FactStatus.DERIVED
    assert window.value["nominal_end"] == add_period_minus_one_day(date(2025, 1, 1), years, months)
    assert record.get("expires_on") is None  # no exact end is invented


def test_cn_number_and_period_arithmetic() -> None:
    assert [cn_number(t) for t in ("十", "十二", "二十", "两", "三十五", "7")] == [
        10,
        12,
        20,
        2,
        35,
        7,
    ]
    assert cn_number("百") is None
    assert add_period_minus_one_day(date(2024, 8, 31), 0, 6) == date(2025, 2, 27)


def test_valid_until_binds_to_the_subject_only() -> None:
    other = rec("《甲办法》自2025年1月1日起施行。《乙办法》有效期至2026年12月31日。")
    assert other.get("expires_on") is None
    own = rec("《甲办法》自2025年1月1日起施行，有效期至2026年12月31日。")
    assert own.value("expires_on") == date(2026, 12, 31)


# ----------------------------------------------------------- P9-01 modality
@pytest.mark.parametrize(
    ("text", "field", "modality"),
    [
        (
            "《甲办法》（征求意见稿） 本办法拟自2025年1月1日起施行。",
            "proposed_effective_on",
            "proposed",
        ),
        ("《甲办法》 本办法计划于2025年1月1日起施行。", "proposed_effective_on", "proposed"),
        (
            "《甲办法》 本办法经省人民政府批准后，自2025年1月1日起施行。",
            "conditional_effective_on",
            "conditional",
        ),
        (
            "《甲办法》 待信息系统上线后，本办法自2025年1月1日起施行。",
            "conditional_effective_on",
            "conditional",
        ),
        ("《甲办法》 本办法自2025年1月1日起施行。", "effective_on", "definite"),
    ],
)
def test_effect_modality(text: str, field: str, modality: str) -> None:
    record = rec(text)
    fact = record.get(field)
    assert fact is not None and fact.value == date(2025, 1, 1)
    assert fact.attributes["modality"] == modality
    if modality != "definite":
        assert record.get("effective_on") is None


@pytest.mark.parametrize(
    "text",
    [
        # a pattern seen on the real corpus, in synthetic wording: 若干措施 is a
        # title word, 已经…同意印发 a completed approval
        "《若干措施》（以下简称《措施》）已经市政府常务会议同意印发，于2026年4月20日起实施。",
        "《甲办法》 经省政府同意，本办法自2025年7月25日起实施。",
    ],
)
def test_completed_approval_and_title_words_are_not_conditions(text: str) -> None:
    title = "《若干措施》" if "若干" in text else "《甲办法》"
    fact = rec(text, title=title).get("effective_on")
    assert fact is not None and fact.attributes["modality"] == "definite"


def test_draft_title_makes_every_effect_proposed() -> None:
    record = rec("本办法自2025年1月1日起施行。", title="《甲办法（草案）》")
    assert record.get("effective_on") is None
    assert record.value("proposed_effective_on") == date(2025, 1, 1)


def test_conditional_effect_keeps_the_condition_and_renders_it() -> None:
    record = rec("《甲办法》 本办法经省人民政府批准后，自2025年1月1日起施行。")
    fact = record.get("conditional_effective_on")
    assert fact is not None and "批准后" in fact.attributes["condition"]
    assert "附条件" in render_fact(fact, "施行日期")
    status = PolicyKnowledgeBase([record]).status_as_of("甲办法", date(2025, 6, 1))
    assert status.status is TemporalStatus.UNKNOWN
    assert any("附有条件" in note for note in status.notes)


# ------------------------------------------------------ P9-01 subject binding
@pytest.mark.parametrize(
    "text",
    [
        "《甲办法》 第十条 相关配套细则自2024年1月1日起执行。第十一条 本办法自2025年1月1日起施行。",
        "《甲办法》 修订前的办法自2019年5月1日起施行。本办法自2025年1月1日起施行。",
        "《甲办法》 原《乙办法》自2019年5月1日起施行。本办法自2025年1月1日起施行。",
        "《甲办法》 实施细则另行制定，自2024年1月1日起执行；本办法自2025年1月1日起施行。",
    ],
)
def test_dates_of_other_documents_are_not_the_subjects(text: str) -> None:
    assert rec(text).value("effective_on") == date(2025, 1, 1)


@pytest.mark.parametrize(
    "text",
    [
        "《甲办法》 修订前的办法自2019年5月1日起施行。",
        "《甲办法》 相关配套细则自2024年1月1日起执行。",
    ],
)
def test_no_subject_date_stays_absent(text: str) -> None:
    assert rec(text).get("effective_on") is None


@pytest.mark.parametrize(
    "text",
    [
        "四川省财政厅关于印发《甲办法》的通知 本办法自2025年1月1日起施行。",
        "《甲办法》（川财规〔2024〕1号）自2025年1月1日起施行。",
        "第二十条 本实施细则自2025年1月1日起施行。",
        "《甲办法》 第三十条 本办法由省财政厅负责解释，自2025年1月1日起施行。",
    ],
)
def test_self_references_still_bind(text: str) -> None:
    assert rec(text).value("effective_on") == date(2025, 1, 1)


# ------------------------------------------------------------ P9-01 events
@pytest.mark.parametrize(
    ("verb", "field"),
    [
        ("印发", "issued_on"),
        ("颁布", "issued_on"),
        ("发布", "released_on"),
        ("公布", "promulgated_on"),
    ],
)
def test_issue_events_are_kept_apart(verb: str, field: str) -> None:
    record = rec(f"2024年3月1日，省市场监管局{verb}了《甲标准》。", title="《甲标准》")
    assert record.value(field) == date(2024, 3, 1)
    others = {"issued_on", "released_on", "promulgated_on"} - {field}
    assert all(record.get(name) is None for name in others)


@pytest.mark.parametrize("event", ["印发", "发布", "公布"])
def test_effective_on_event_uses_only_the_same_event(event: str) -> None:
    signed = rec(f"省人民政府办公厅 2024年3月1日 《甲办法》 本办法自{event}之日起施行。")
    assert signed.get("effective_on") is None and signed.value("signed_on") == date(2024, 3, 1)
    stated = rec(f"2024年3月1日，省财政厅{event}了《甲办法》。本办法自{event}之日起施行。")
    effective = stated.get("effective_on")
    assert effective is not None and effective.status is FactStatus.DERIVED
    assert effective.value == date(2024, 3, 1) and effective.attributes["event"] == event


# --------------------------------------------------------------- P9-02 repeal
def _repeal(text: str, kind: str | None = None):  # type: ignore[no-untyped-def]
    record = rec(text, title="《新办法》", doc="new", kind=kind)
    (relation,) = [r for r in record.relations if r.kind is RelationKind.REPEALS]
    kb = PolicyKnowledgeBase([record, rec("《旧办法》自2020年1月1日起施行。", "《旧办法》", "old")])
    return relation, kb


@pytest.mark.parametrize(
    ("text", "parts"),
    [
        ("《新办法》自2025年1月1日起施行。《旧办法》第五条同时废止。", "第五条"),
        ("《新办法》自2025年1月1日起施行。《旧办法》第三条、第五条同时废止。", "第三条、第五条"),
        ("《新办法》自2025年1月1日起施行。《旧办法》中与本办法不一致的规定同时废止。", None),
        ("《新办法》自2025年1月1日起施行。《旧办法》的有关规定同时废止。", None),
    ],
)
def test_partial_repeal_does_not_repeal_the_document(text: str, parts: str | None) -> None:
    relation, kb = _repeal(text)
    assert relation.scope is RepealScope.PARTIAL
    if parts:
        assert relation.parts == parts
    status = kb.status_as_of("旧办法", date(2025, 6, 1))
    assert status.status is TemporalStatus.EFFECTIVE_NO_END_STATED
    assert any("部分内容" in note for note in status.notes)


@pytest.mark.parametrize(
    "text",
    [
        "《新办法》自2025年1月1日起施行。自2026年1月1日起，《旧办法》废止。",
        "《新办法》自2025年1月1日起施行，《旧办法》自2026年1月1日起废止。",
    ],
)
def test_repeal_with_its_own_later_date(text: str) -> None:
    relation, kb = _repeal(text)
    assert relation.effective_from == date(2026, 1, 1)
    before = kb.status_as_of("旧办法", date(2025, 6, 1))
    assert before.status is TemporalStatus.EFFECTIVE_NO_END_STATED
    assert any("晚于查询日期" in note for note in before.notes)
    after = kb.status_as_of("旧办法", date(2026, 1, 1))
    assert after.status is TemporalStatus.REPEALED_PER_STATEMENT


@pytest.mark.parametrize(
    ("text", "kind", "modality"),
    [
        (
            "《新办法》自2025年1月1日起施行。待新系统上线后，《旧办法》停止执行。",
            None,
            "conditional",
        ),
        (
            "《新办法》自2025年1月1日起施行。经省政府同意后，《旧办法》同时废止。",
            None,
            "conditional",
        ),
        ("《新办法》自2025年1月1日起施行，原《旧办法》同时废止。", "interpretation", "reported"),
        ("《新办法》自2025年1月1日起施行。《旧办法》已于2024年12月31日废止。", None, "reported"),
    ],
)
def test_conditional_or_reported_repeal_is_unresolved(
    text: str, kind: str | None, modality: str
) -> None:
    relation, kb = _repeal(text, kind)
    assert relation.modality.value == modality
    status = kb.status_as_of("旧办法", date(2025, 6, 1))
    assert status.status is TemporalStatus.REPEAL_UNRESOLVED
    assert status.basis is FactStatus.UNKNOWN
    assert "无法确认" in render_status(status)


def test_proposed_repeal_is_only_a_note() -> None:
    record = rec(
        "本办法拟自2025年1月1日起施行，《旧办法》同时废止。", title="《新办法（征求意见稿）》"
    )
    (relation,) = record.relations
    assert relation.modality is EffectModality.PROPOSED
    kb = PolicyKnowledgeBase([record, rec("《旧办法》自2020年1月1日起施行。", "《旧办法》", "old")])
    status = kb.status_as_of("旧办法", date(2025, 6, 1))
    assert status.status is TemporalStatus.EFFECTIVE_NO_END_STATED
    assert any("拟废止" in note for note in status.notes)


def test_undated_repeal_is_unresolved() -> None:
    record = rec("《旧办法》同时废止。", title="《新办法》", doc="new")
    kb = PolicyKnowledgeBase([record, rec("《旧办法》自2020年1月1日起施行。", "《旧办法》", "old")])
    status = kb.status_as_of("旧办法", date(2025, 6, 1))
    assert status.status is TemporalStatus.REPEAL_UNRESOLVED
    assert any("未载明废止或施行日期" in note for note in status.notes)


def test_transition_clause_is_kept_with_the_repeal() -> None:
    relation, kb = _repeal(
        "《新办法》自2025年1月1日起施行，《旧办法》同时废止。"
        "本办法施行前已受理的申请，仍按《旧办法》执行。"
    )
    assert relation.transition and "仍按" in relation.transition[0].quote
    status = kb.status_as_of("旧办法", date(2025, 6, 1))
    assert status.status is TemporalStatus.REPEALED_PER_STATEMENT
    assert any("过渡条款" in note for note in status.notes)
    assert any("仍按" in item.quote for item in status.evidence)


def test_repeal_carries_issuer_version_and_number() -> None:
    record = rec(
        "四川省财政厅关于印发《新办法》的通知 本办法自2025年1月1日起施行，"
        "《旧办法（试行）》（川财规〔2020〕3号）同时废止。",
        title="《新办法》",
    )
    (relation,) = record.relations
    assert relation.issuers == ("四川省财政厅",)
    assert relation.target_version == "试行"
    assert relation.target_number == "川财规〔2020〕3号"
    assert relation.as_dict()["modality"] == "definite"


# ------------------------------------------------------------- P9-03 identity
SC = "四川省住房和城乡建设厅关于印发《污水设施运营管理办法》的通知 本办法自2025年3月1日起施行。"
CQ = "重庆市住房和城乡建设委员会关于印发《污水设施运营管理办法》的通知 本办法自2024年1月1日起施行。"


def test_jurisdiction_from_issuer_or_number() -> None:
    assert jurisdiction(["四川省财政厅"], None) == "四川"
    assert jurisdiction(["重庆市财政局"], None) == "重庆"
    assert jurisdiction([], "渝财规〔2020〕3号") == "重庆"
    assert jurisdiction(["财政部"], "财库〔2022〕1号") == "全国"
    assert jurisdiction([], None) is None


def test_same_title_different_regions_are_two_policies() -> None:
    sc, cq = rec(SC, "", "sc"), rec(CQ, "", "cq")
    assert (sc.value("jurisdiction"), cq.value("jurisdiction")) == ("四川", "重庆")
    assert detect_conflicts([sc, cq]) == []
    (group,) = identity_groups([sc, cq])
    assert sorted(item["label"] for item in group["identities"]) == ["四川", "重庆"]
    kb = PolicyKnowledgeBase([sc, cq])
    ambiguous = kb.status_as_of("污水设施运营管理办法", date(2024, 6, 1))
    assert ambiguous.status is TemporalStatus.UNKNOWN
    assert any("同名文件有2个" in note for note in ambiguous.notes)
    sichuan = kb.status_as_of("污水设施运营管理办法", date(2024, 6, 1), jurisdiction="四川")
    assert sichuan.status is TemporalStatus.NOT_YET_EFFECTIVE
    chongqing = kb.status_as_of("污水设施运营管理办法", date(2024, 6, 1), jurisdiction="重庆")
    assert chongqing.status is TemporalStatus.EFFECTIVE_NO_END_STATED
    groups = kb.filter_as_of(date(2024, 6, 1))
    assert "污水设施运营管理办法（四川）" in groups[TemporalStatus.NOT_YET_EFFECTIVE]
    compared = kb.compare(["污水设施运营管理办法"], "effective_on")
    assert compared.rows[0].fact is None and "同名文件" in compared.notes[0]


def test_same_region_different_numbers_are_two_policies() -> None:
    a = rec(
        "川财规〔2021〕8号 四川省财政厅关于印发《甲办法》的通知 本办法自2021年6月1日起施行。",
        "",
        "a",
    )
    b = rec(
        "川财规〔2023〕2号 四川省财政厅关于印发《甲办法》的通知 本办法自2023年6月1日起施行。",
        "",
        "b",
    )
    assert detect_conflicts([a, b]) == []
    same = rec(
        "川财规〔2021〕8号 四川省财政厅关于印发《甲办法》的通知 本办法自2021年7月1日起施行。",
        "",
        "c",
    )
    (conflict,) = detect_conflicts([a, same])
    assert conflict.field == "effective_on"


def test_unplaceable_record_is_left_out() -> None:
    sc, cq = rec(SC, "", "sc"), rec(CQ, "", "cq")
    page = rec("《污水设施运营管理办法》自2023年1月1日起施行。", "《污水设施运营管理办法》", "page")
    assert detect_conflicts([sc, cq, page]) == []
    (group,) = identity_groups([sc, cq, page])
    assert group["ambiguous_documents"] == ["page"]
    single = detect_conflicts([sc, page])  # one identity: the bare record joins it
    assert [c.field for c in single] == ["effective_on"]


def test_title_match_with_conflicting_number_is_not_linked() -> None:
    a = rec(
        "四川省财政厅 川财规〔2021〕8号 关于印发《采购办法》的通知 本办法自2021年6月1日起施行。",
        "",
        "a",
    )
    b = rec(
        "《新采购办法》自2024年1月1日起施行。《采购办法》（渝财规〔2020〕3号）同时废止。",
        "《新采购办法》",
        "b",
    )
    kb = PolicyKnowledgeBase([a, b])
    status = kb.status_as_of("采购办法", date(2025, 1, 1))
    assert status.status is TemporalStatus.EFFECTIVE_NO_END_STATED
    assert any("未关联" in note for note in status.notes)
    assert kb.relations_to(a) == []
    # the number named in the relation is still found on its own
    by_number = kb.status_as_of("渝财规〔2020〕3号", date(2025, 1, 1))
    assert by_number.status is TemporalStatus.REPEALED_PER_STATEMENT


def test_title_match_from_another_region_is_not_linked() -> None:
    a = rec("四川省财政厅关于印发《采购办法》的通知 本办法自2021年6月1日起施行。", "", "a")
    b = rec(
        "重庆市财政局关于印发《新采购办法》的通知 "
        "本办法自2024年1月1日起施行，《采购办法》同时废止。",
        "",
        "b",
    )
    status = PolicyKnowledgeBase([a, b]).status_as_of("采购办法", date(2025, 1, 1))
    assert status.status is TemporalStatus.EFFECTIVE_NO_END_STATED
    national = rec(
        "财政部关于印发《新采购办法》的通知 本办法自2024年1月1日起施行，《采购办法》同时废止。",
        "",
        "n",
    )
    linked = PolicyKnowledgeBase([a, national]).status_as_of("采购办法", date(2025, 1, 1))
    assert linked.status is TemporalStatus.REPEALED_PER_STATEMENT


@pytest.mark.parametrize(
    "clause",
    ["与国家规定不一致的，以国家规定为准。", "本办法与上级规定不一致的，以上级规定为准。"],
)
def test_precedence_is_never_a_metadata_resolution(clause: str) -> None:
    first = rec(f"《甲办法》自2025年1月1日起施行。{clause}", doc="p1")
    second = rec("《甲办法》自2025年2月1日起施行。", doc="p2")
    (conflict,) = detect_conflicts([first, second])
    assert conflict.resolution is None
    assert conflict.precedence_considered and not conflict.precedence_considered[0]["applies"]
    assert conflict.as_dict()["precedence_considered"][0]["evidence"]


def test_extractor_version_and_default_off() -> None:
    from app.policy_intelligence import PolicyIntelligenceConfig

    assert X.name == "policy-facts-v2"
    assert PolicyIntelligenceConfig().enabled is False


# ------------------------------------------------------ P9-04 regression set
REGRESSION_SET = (
    Path(__file__).resolve().parents[3]
    / "data/evaluation/v2/policy_intelligence/regression_dev_v1.jsonl"
)


def _cases() -> list[dict[str, Any]]:
    lines = REGRESSION_SET.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line]


def test_regression_set_is_marked_synthetic() -> None:
    cases = _cases()
    assert len(cases) >= 20 and len({case["case_id"] for case in cases}) == len(cases)
    for case in cases:
        assert case["label_status"].startswith("synthetic_regression_only")
        assert case["finding"] in {"P9-01", "P9-02", "P9-03"}


@pytest.mark.parametrize("case", _cases(), ids=lambda case: case["case_id"])
def test_regression_case(case: dict[str, Any]) -> None:
    failed = [row for row in check_case(case) if not row["pass"]]
    assert not failed, failed
