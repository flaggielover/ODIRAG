"""Phase 5 policy intelligence: evidence-bound extraction and temporal reasoning.

The texts are short synthetic excerpts written for these tests; they imitate
the phrasing of Sichuan provincial interpretation pages and ministry notices.
"""

from __future__ import annotations

from datetime import date

import pytest

from app.policy_intelligence import (
    AsOfKind,
    FactStatus,
    PolicyFactExtractor,
    PolicyIntelligenceConfig,
    PolicyKnowledgeBase,
    RelationKind,
    TemporalStatus,
    detect_conflicts,
    parse_as_of,
)
from app.policy_intelligence.extraction import add_years_minus_one_day
from app.policy_intelligence.render import render_comparison, render_fact, render_status

# Synthetic fixtures (data governance, round 4): the wording, names, document
# numbers and dates below were written for these tests and are not taken or
# adapted from the policy corpus. Each one exercises the same extraction cues
# as before: a "在《…》(文号)…基础上" predecessor, "制定了《…》(以下简称…)",
# "自…起实施" with "有效期N年", "修订了《…》" with "…同时废止", a "关于印发《…》
# 的通知" header with a 文号 and a spaced signature, and a page timestamp.
NEW_RULES = (
    "为加强物资采购监管，甲省财政厅在《甲省物资采购管理暂行办法》（甲财规〔2022〕3号，"
    "以下简称《暂行办法》）多年执行的基础上，制定了《甲省物资采购管理办法》（以下简称《采购办法》）。"
    "《采购办法》自2025年9月1日起实施，有效期5年。下面就主要条款作简要说明。"
)
REPEALING = (
    "甲省财政厅修订了《甲省咨询专家管理办法》（以下简称《专家办法》），修订稿自2023年6月5日起施行，"
    "原《甲省咨询专家管理实施办法》（甲财采〔2019〕27号，以下简称《原实施办法》）同时废止。"
)
NOTICE = (
    "乙产业发展部 资金部关于印发《乙行业协同推进方案》的通知 乙产联发〔2024〕15号 "
    "有关单位：《乙行业协同推进方案》已拟定，随文下发，请各单位按职责组织推进。"
    " 乙产业发展部 资 金 部 2024年2月6日"
)
INTERPRETATION_PAGE = (
    "《丙行动方案》政策解读（页面发布时间:2024-09-12 09:15:03） 2024年9月10日，省商务厅、"
    "省市场监管局等9部门联合印发《丙行动方案》（简称《方案》）。"
)


def extract(text: str, title: str = "", kind: str | None = None, doc: str = "d1"):  # type: ignore[no-untyped-def]
    return PolicyFactExtractor().extract(doc, text, title=title, kind=kind)


def test_subject_is_the_new_policy_not_the_predecessor() -> None:
    record = extract(NEW_RULES, kind="interpretation")
    assert record.subject == "甲省物资采购管理办法"
    # the predecessor's 文号 is not attributed to the new policy
    assert record.get("document_number") is None


def test_effective_date_validity_and_derived_window() -> None:
    # PR #9 round 2 (P9-01): an exact ``expires_on`` is no longer derived from
    # 有效期N年; the derived fact is a validity window with a nominal end and the
    # counting convention as an explicit, unverified attribute.
    record = extract(NEW_RULES, kind="interpretation")
    effective = record.get("effective_on")
    assert effective is not None and effective.value == date(2025, 9, 1)
    assert effective.status is FactStatus.STATED
    assert effective.attributes["modality"] == "definite"
    assert "2025年9月1日起实施" in effective.evidence[0].quote
    assert record.value("validity_years") == 5
    assert record.value("validity_period") == {"years": 5, "months": 0}
    assert record.get("expires_on") is None
    window = record.get("validity_window")
    assert window is not None and window.status is FactStatus.DERIVED
    assert window.value["nominal_end"] == date(2030, 8, 31)
    assert "not verified" in window.attributes["convention"]
    assert len(window.evidence) == 2  # both premises are cited


def test_evidence_offsets_point_into_the_text() -> None:
    record = extract(NEW_RULES, kind="interpretation")
    for fact in record.facts.values():
        for item in fact.evidence:
            assert NEW_RULES[item.start : item.end] == item.quote


def test_based_on_is_not_a_repeal() -> None:
    record = extract(NEW_RULES, kind="interpretation")
    kinds = {(relation.kind, relation.target_number) for relation in record.relations}
    assert (RelationKind.BASED_ON, "甲财规〔2022〕3号") in kinds
    assert all(relation.kind is not RelationKind.REPEALS for relation in record.relations)


def test_stated_repeal_and_revision() -> None:
    record = extract(REPEALING, kind="interpretation")
    assert record.subject == "甲省咨询专家管理办法"
    assert record.value("revised_version") is True
    (repeal,) = [r for r in record.relations if r.kind is RelationKind.REPEALS]
    assert repeal.target_title == "甲省咨询专家管理实施办法"
    assert repeal.target_number == "甲财采〔2019〕27号"
    assert "同时废止" in repeal.evidence.quote


def test_notice_header_signature_and_spaced_issuers() -> None:
    record = extract(NOTICE, kind="administrative_notice")
    assert record.subject == "乙行业协同推进方案"
    assert record.value("document_number") == "乙产联发〔2024〕15号"
    assert record.value("issuers") == ["乙产业发展部", "资金部"]
    # PR #9 round 2 (P9-01): the date under the signature is the 成文 date, not
    # the 印发 / 发布 / 公布 date
    assert record.value("signed_on") == date(2024, 2, 6)
    assert record.get("signed_on").attributes["event"] == "成文"  # type: ignore[union-attr]
    assert record.get("issued_on") is None
    level = record.get("admin_level")
    assert level is not None and level.value == "national"
    assert level.status is FactStatus.DERIVED


def test_page_date_is_not_the_issue_date() -> None:
    record = extract(INTERPRETATION_PAGE, title="《丙行动方案》政策解读", kind="interpretation")
    assert record.value("issued_on") == date(2024, 9, 10)
    assert record.value("page_published") == date(2024, 9, 12)


def test_effective_on_issue_date_needs_the_issue_date() -> None:
    # PR #9 round 2 (P9-01): "自印发之日起施行" is resolved only from a stated
    # 印发 date; a signature (成文) date is a different event and is not used.
    signed = "《丁办法》自印发之日起施行。 丁省财政厅 2024年3月5日"
    record = extract(signed, title="《丁办法》", kind="normative_document")
    assert record.get("effective_on") is None
    assert record.value("signed_on") == date(2024, 3, 5)
    assert record.value("effective_rule") == "自印发之日起施行"
    issued = "2024年3月5日，丁省财政厅印发了《丁办法》。本办法自印发之日起施行。"
    record = extract(issued, title="《丁办法》", kind="interpretation")
    effective = record.get("effective_on")
    assert effective is not None
    assert effective.status is FactStatus.DERIVED and effective.value == date(2024, 3, 5)
    published = "2024年3月5日，丁省财政厅印发了《丁办法》。本办法自公布之日起施行。"
    record = extract(published, title="《丁办法》", kind="interpretation")
    assert record.get("effective_on") is None  # 公布 is not 印发


def test_unstated_fields_stay_absent() -> None:
    record = extract("《戊细则》由省财政厅负责解释。", title="《戊细则》")
    assert record.get("effective_on") is None and record.get("expires_on") is None
    assert record.value("interpreter") == "省财政厅"
    assert "文件未载明" in render_fact(record.get("validity_years"), "有效期")


def test_issuers_joined_by_huitong_and_he_inside_names() -> None:
    text = "省发展改革委会同四川省住房和城乡建设厅印发了《己办法》（以下简称《办法》）。"
    record = extract(text, kind="interpretation")
    assert record.value("issuers") == ["省发展改革委", "四川省住房和城乡建设厅"]
    assert record.value("admin_level") == "provincial"


def test_add_years_handles_leap_day() -> None:
    assert add_years_minus_one_day(date(2024, 2, 29), 1) == date(2025, 2, 27)
    assert add_years_minus_one_day(date(2024, 10, 10), 3) == date(2027, 10, 9)


def _kb() -> PolicyKnowledgeBase:
    kb = PolicyKnowledgeBase()
    extractor = PolicyFactExtractor()
    kb.add(extractor.extract("new", NEW_RULES, kind="interpretation"))
    kb.add(extractor.extract("rep", REPEALING, kind="interpretation"))
    return kb


def test_status_as_of_effective_window() -> None:
    kb = _kb()
    before = kb.status_as_of("甲省物资采购管理办法", date(2025, 8, 20))
    assert before.status is TemporalStatus.NOT_YET_EFFECTIVE
    assert before.basis is FactStatus.STATED
    inside = kb.status_as_of("甲省物资采购管理办法", date(2026, 1, 1))
    assert inside.status is TemporalStatus.WITHIN_STATED_VALIDITY
    assert inside.basis is FactStatus.DERIVED  # end of validity is computed
    assert any("不能据此断定" in note for note in inside.notes)
    # PR #9 round 2 (P9-02): the end is derived under an unstated counting rule,
    # so a date next to the nominal end (2030-08-31) is not decided
    boundary = kb.status_as_of("甲省物资采购管理办法", date(2030, 9, 1))
    assert boundary.status is TemporalStatus.UNKNOWN
    assert any("计算规则" in note for note in boundary.notes)
    after = kb.status_as_of("甲省物资采购管理办法", date(2030, 10, 1))
    assert after.status is TemporalStatus.EXPIRED_PER_VALIDITY
    assert after.basis is FactStatus.DERIVED


def test_reported_repeal_is_unresolved() -> None:
    # PR #9 round 2 (P9-02): an interpretation page reports a repeal; it is not
    # the repealing act, so the status is unresolved, never repealed.
    kb = _kb()
    status = kb.status_as_of("甲财采〔2019〕27号", date(2023, 6, 5))
    assert status.status is TemporalStatus.REPEAL_UNRESOLVED
    assert any("转述" in note for note in status.notes)


def test_repeal_only_from_a_statement_and_only_once_in_force() -> None:
    kb = PolicyKnowledgeBase()
    kb.add(PolicyFactExtractor().extract("rep", REPEALING, kind="normative_document"))
    by_number = kb.status_as_of("甲财采〔2019〕27号", date(2023, 6, 5))
    assert by_number.status is TemporalStatus.REPEALED_PER_STATEMENT
    assert any("同时废止" in item.quote for item in by_number.evidence)
    earlier = kb.status_as_of("甲省咨询专家管理实施办法", date(2023, 6, 4))
    assert earlier.status is not TemporalStatus.REPEALED_PER_STATEMENT
    assert any("晚于查询日期" in note for note in earlier.notes)


def test_predecessor_without_repeal_statement_is_not_reported_repealed() -> None:
    kb = _kb()
    status = kb.status_as_of("甲省物资采购管理暂行办法", date(2026, 12, 1))
    assert status.status is TemporalStatus.UNKNOWN
    assert any("不能推定本文件已失效" in note for note in status.notes)


def test_unknown_policy() -> None:
    status = _kb().status_as_of("不存在的办法", date(2026, 1, 1))
    assert status.status is TemporalStatus.UNKNOWN and not status.evidence


def test_comparison_orders_only_known_values() -> None:
    kb = _kb()
    both = kb.compare(["甲省物资采购管理办法", "甲省咨询专家管理办法"], "effective_on")
    assert both.order == ("甲省咨询专家管理办法", "甲省物资采购管理办法")
    partial = kb.compare(["甲省物资采购管理办法", "不存在的办法"], "effective_on")
    assert partial.order is None
    assert "不给出先后顺序" in render_comparison(partial, "施行日期")


def test_filter_as_of_partitions_subjects() -> None:
    groups = _kb().filter_as_of(date(2024, 1, 1))
    assert "甲省物资采购管理办法" in groups[TemporalStatus.NOT_YET_EFFECTIVE]
    assert "甲省咨询专家管理办法" in groups[TemporalStatus.EFFECTIVE_NO_END_STATED]


def test_link_by_number_and_by_title_overlap() -> None:
    kb = _kb()
    assert kb.link("甲财规〔2022〕3号那个暂行办法还有效吗")[0] == ("甲省物资采购管理暂行办法", 1.0)
    assert kb.link("甲省咨询专家管理办法哪天施行")[0][0] == "甲省咨询专家管理办法"


def test_conflicts_are_reported_not_resolved() -> None:
    extractor = PolicyFactExtractor()
    first = extractor.extract("a", "《庚办法》自2024年1月1日起施行。", title="《庚办法》")
    second = extractor.extract("b", "《庚办法》自2024年2月1日起施行。", title="《庚办法》")
    (conflict,) = detect_conflicts([first, second])
    assert conflict.field == "effective_on" and conflict.kind == "stated_vs_stated"
    assert conflict.resolution is None
    assert {item.document_id for fact in conflict.facts for item in fact.evidence} == {"a", "b"}


def test_precedence_clause_does_not_resolve_metadata() -> None:
    # PR #9 round 2 (P9-03): the 以本办法为准 precedence clause governs provisions; it
    # does not decide which document's effective date is right.
    extractor = PolicyFactExtractor()
    first = extractor.extract(
        "a",
        "《庚办法》自2024年1月1日起施行。此前规定与本办法不一致的，以本办法为准。",
        title="《庚办法》",
    )
    second = extractor.extract("b", "《庚办法》自2024年2月1日起施行。", title="《庚办法》")
    (conflict,) = detect_conflicts([first, second])
    assert conflict.resolution is None and not conflict.resolution_evidence
    (considered,) = conflict.precedence_considered
    assert considered["applies"] is False and "本办法" in considered["rule"]["prevails"]
    assert considered["evidence"]


def test_parse_as_of() -> None:
    asked = parse_as_of("如果在2024年11月1日查询，该办法当时已经施行了吗？")
    assert asked.kind is AsOfKind.DATE and asked.exact == date(2024, 11, 1)
    two = parse_as_of("自2024年11月11日起施行的办法，截至2024年11月1日施行了吗")
    assert two.exact == date(2024, 11, 1) and two.note
    month = parse_as_of("2024年11月时还有效吗")
    assert month.kind is AsOfKind.MONTH and month.end == date(2024, 11, 30)
    now = parse_as_of("现在还有效吗")
    assert now.kind is AsOfKind.NOW and now.start is None and now.note
    assert parse_as_of("现在还有效吗", reference=date(2026, 1, 1)).exact == date(2026, 1, 1)
    assert parse_as_of("有效期多久").kind is AsOfKind.NONE


def test_render_status_cites_evidence_and_marks_derivation() -> None:
    text = render_status(_kb().status_as_of("甲省物资采购管理办法", date(2026, 1, 1)))
    assert "[new:" in text and "推算" in text


def test_disabled_by_default() -> None:
    assert PolicyIntelligenceConfig().enabled is False


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("《甲办法》自二〇二五年七月十日起施行。", date(2025, 7, 10)),
        ("《甲办法》自二〇二四年十二月三十一日起施行。", date(2024, 12, 31)),
        ("《甲办法》2025年7月10日起施行。", date(2025, 7, 10)),
        ("《甲办法》将于2025年7月10日起施行。", date(2025, 7, 10)),
        ("《甲办法》从2025年7月10日起正式实施。", date(2025, 7, 10)),
        ("《甲办法》自2025年7月10日起开始实施。", date(2025, 7, 10)),
        ("《甲办法》自2025年7月10日起试行。", date(2025, 7, 10)),
        ("《甲办法》实施日期为2025年7月10日。", date(2025, 7, 10)),
        ("《甲办法》自2025-07-10起施行。", date(2025, 7, 10)),
        # not effective dates
        ("《甲办法》自2025年7月10日起开始申报。", None),
        ("截至2025年7月10日，《甲办法》已受理申请。", None),
        ("申报时间为2025年7月10日起至8月10日止。", None),
        ("《乙办法》自2025年7月10日起施行。", None),  # another policy's date
    ],
)
def test_effective_date_phrasings(text: str, expected: date | None) -> None:
    record = extract(text, title="《甲办法》")
    assert record.value("effective_on") == expected


def test_effective_on_publication_rule_keeps_the_quote() -> None:
    record = extract("《甲办法》自公布之日起施行。", title="《甲办法》")
    assert record.value("effective_rule") == "自公布之日起施行"
    assert record.get("effective_on") is None
