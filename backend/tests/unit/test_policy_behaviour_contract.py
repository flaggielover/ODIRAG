"""PI-0: behaviour contract of PolicyFactExtractor and PolicyKnowledgeBase.

These tests pin what the extractor does today - priorities between rules,
first-writer-wins, determinism, input order, boundaries and failure modes - so
that the PI-1 refactor can be checked against them. Tests marked ``KNOWN`` pin a
confirmed semantic problem (PI-S1..S6 in docs/v2/POLICY_REFACTORING_PLAN.md, or a
candidate found while writing this file); PI-2 changes them deliberately, in its
own commits, with the snapshot diff listed. They are not endorsements.

All inputs are synthetic.
"""

from __future__ import annotations

import random
from datetime import date

import pytest

from app.policy_intelligence.conflicts import detect_conflicts
from app.policy_intelligence.extraction import (
    PolicyFactExtractor,
    add_period,
    add_period_minus_one_day,
    cn_number,
    date_pattern,
    normalize_title,
)
from app.policy_intelligence.models import (
    EffectModality,
    FactStatus,
    PolicyRecord,
    RelationKind,
)
from app.policy_intelligence.temporal import PolicyKnowledgeBase, TemporalStatus

X = PolicyFactExtractor()


def extract(text: str, title: str = "甲办法", kind: str | None = None) -> PolicyRecord:
    return X.extract("d", text, title=title, kind=kind)


def facts(record: PolicyRecord) -> dict[str, tuple[object, str, FactStatus]]:
    return {name: (fact.value, fact.rule, fact.status) for name, fact in record.facts.items()}


# --- rule priority: effective dates ---------------------------------------------------


def test_agreeing_definite_statements_give_one_date_with_the_first_evidence() -> None:
    text = "《甲办法》\n本办法自2021年3月1日起施行。\n第十条 本办法自2021年3月1日起施行。"
    record = extract(text)
    fact = record.facts["effective_on"]
    assert (fact.value, fact.status) == (date(2021, 3, 1), FactStatus.STATED)
    assert fact.evidence[0].start == text.index("自2021")


def test_disagreeing_definite_statements_give_a_conflict_and_no_date() -> None:
    record = extract("《甲办法》\n本办法自2021年3月1日起施行。\n本办法自2021年4月1日起施行。")
    assert "effective_on" not in record.facts
    conflict = record.facts["effective_on_conflict"]
    assert conflict.value == ["2021-03-01", "2021-04-01"]
    assert conflict.status is FactStatus.UNKNOWN


def test_definite_outranks_proposed_wherever_it_appears() -> None:
    record = extract("《甲办法》\n本办法拟自2021年3月1日起施行。\n本办法自2021年6月1日起施行。")
    assert set(record.facts) == {"effective_on"}
    assert record.value("effective_on") == date(2021, 6, 1)


@pytest.mark.parametrize("proposed_first", [True, False])
def test_without_a_definite_date_proposed_outranks_conditional(proposed_first: bool) -> None:
    proposed = "本办法拟自2021年3月1日起施行。"
    conditional = "本办法待新系统上线后自2021年5月1日起施行。"
    body = proposed + "\n" + conditional if proposed_first else conditional + "\n" + proposed
    record = extract("《甲办法》\n" + body)
    assert set(record.facts) == {"proposed_effective_on"}
    assert record.value("proposed_effective_on") == date(2021, 3, 1)


def test_a_conditional_date_alone_is_kept_apart_with_its_condition() -> None:
    record = extract("《甲办法》\n本办法待新系统上线后自2021年5月1日起施行。")
    fact = record.facts["conditional_effective_on"]
    assert "effective_on" not in record.facts
    assert fact.attributes["modality"] == EffectModality.CONDITIONAL.value
    assert "待新系统上线后" in str(fact.attributes["condition"])
    assert len(fact.evidence) == 1


def test_known_candidate_jing_pizhun_hou_is_read_as_definite() -> None:
    """KNOWN (candidate PI-S7): "经批准后" has no text between 经 and 批准, so the
    condition cue does not match and the date is taken as definite."""

    record = extract("《甲办法》\n本办法经批准后自2021年5月1日起施行。")
    assert record.value("effective_on") == date(2021, 5, 1)
    assert "conditional_effective_on" not in record.facts


def test_effective_date_derived_from_the_subjects_issue_event() -> None:
    record = extract("《甲办法》\n2020年1月3日，财政部印发《甲办法》。本办法自印发之日起施行。")
    fact = record.facts["effective_on"]
    assert (fact.value, fact.status, fact.rule) == (
        date(2020, 1, 3),
        FactStatus.DERIVED,
        "effective_on_event_date",
    )
    assert len(fact.evidence) == 2  # the clause and the issue event


def test_derived_and_stated_dates_that_disagree_give_a_conflict() -> None:
    record = extract(
        "《甲办法》\n2020年1月3日，财政部印发《甲办法》。本办法自印发之日起施行。"
        "本办法自2020年2月1日起施行。"
    )
    assert "effective_on" not in record.facts
    assert record.value("effective_on_conflict") == ["2020-01-03", "2020-02-01"]


def test_an_undated_issue_rule_is_kept_as_a_rule_not_a_date() -> None:
    record = extract("《甲办法》\n本办法自印发之日起施行。")
    assert "effective_on" not in record.facts
    assert record.facts["effective_rule"].rule == "effective_on_event"


def test_another_documents_effective_date_is_not_the_subjects() -> None:
    record = extract(
        "《丙办法》\n本办法自2021年1月1日起施行。《戊办法》自2020年1月1日起施行。", "丙办法"
    )
    assert record.value("effective_on") == date(2021, 1, 1)


def test_a_draft_never_has_a_definite_date() -> None:
    record = extract(
        "《甲办法（征求意见稿）》\n本办法自2021年3月1日起施行。", "甲办法（征求意见稿）"
    )
    assert "effective_on" not in record.facts
    assert record.value("proposed_effective_on") == date(2021, 3, 1)


# --- first writer wins ---------------------------------------------------------------


def test_notice_header_issuer_beats_a_later_signature_issuer() -> None:
    record = extract(
        "财政部关于印发《甲办法》的通知\n财会〔2020〕1号\n各单位：现将《甲办法》印发给你们。\n"
        "税务总局 2020年1月5日",
        "财政部关于印发《甲办法》的通知",
    )
    assert facts(record)["issuers"][:2] == (["财政部"], "notice_header_issuer")
    assert record.value("signed_on") == date(2020, 1, 5)  # the signature date is still read


def test_signature_issuer_beats_a_later_issuer_verb() -> None:
    record = extract(
        "《甲办法》\n2020年1月3日，国家发展改革委印发《甲办法》。\n税务总局 2020年1月5日"
    )
    assert facts(record)["issuers"][:2] == (["税务总局"], "signature_issuer")
    assert record.value("issued_on") == date(2020, 1, 3)


def test_title_bracket_number_is_the_document_number() -> None:
    record = extract(
        "《甲办法》（国办发〔2020〕1号）\n国办发〔2020〕2号\n本办法自2021年3月1日起施行。"
    )
    assert facts(record)["document_number"][:2] == ("国办发〔2020〕1号", "title_paren_number")


def test_a_leading_header_number_is_read() -> None:
    record = extract("国办发〔2020〕2号\n《甲办法》\n本办法自2021年3月1日起施行。")
    assert facts(record)["document_number"][:2] == ("国办发〔2020〕2号", "header_number")


def test_known_candidate_header_number_after_a_bracketed_title_line_is_missed() -> None:
    """KNOWN (candidate): ``normalize_title`` strips 《》 before whitespace, so the
    line "《甲办法》\\n" never equals the subject and the number below it is not read."""

    assert normalize_title("《甲办法》\n") != normalize_title("《甲办法》")
    record = extract("《甲办法》\n国办发〔2020〕2号\n本办法自2021年3月1日起施行。")
    assert "document_number" not in record.facts
    plain = extract("甲办法\n国办发〔2020〕2号\n本办法自2021年3月1日起施行。")
    assert plain.value("document_number") == "国办发〔2020〕2号"


def test_put_never_overwrites_within_one_document() -> None:
    """Every stated fact keeps the evidence of the first rule that wrote it."""

    text = (
        "财政部关于印发《甲办法》的通知\n各单位：\n国家发展改革委印发《甲办法》。\n"
        "本办法自2021年3月1日起施行。\n税务总局 2020年1月5日"
    )
    record = extract(text, "财政部关于印发《甲办法》的通知")
    assert record.facts["issuers"].rule == "notice_header_issuer"
    assert record.facts["issuers"].evidence[0].start == 0


# --- validity -------------------------------------------------------------------------


def test_disagreeing_validity_periods_give_a_conflict() -> None:
    record = extract("《甲办法》\n本办法自2020年1月1日起施行，有效期5年。\n本办法有效期3年。")
    assert "validity_period" not in record.facts
    assert record.value("validity_period_conflict") == [
        {"years": 3, "months": 0},
        {"years": 5, "months": 0},
    ]


def test_period_and_explicit_expiry_that_disagree_are_recorded_as_inconsistent() -> None:
    """PI-S1, fixed in PI-2: 5 years from 2020-01-01 contradict "有效期至2022-12-31"."""

    record = extract(
        "《甲管理办法》\n本办法自2020年1月1日起施行，有效期5年。\n本办法有效期至2022年12月31日。",
        "甲管理办法",
    )
    assert record.value("expires_on") == date(2022, 12, 31)
    assert record.value("validity_period") == {"years": 5, "months": 0}
    inconsistent = record.get("validity_inconsistent")
    assert inconsistent is not None and inconsistent.status is FactStatus.UNKNOWN
    assert inconsistent.value == {
        "nominal_end": date(2024, 12, 31),
        "expires_on": date(2022, 12, 31),
    }


def test_known_candidate_leap_day_window_ends_two_days_before_the_anniversary() -> None:
    """KNOWN (candidate): 2020-02-29 + 1 year is clipped to 2021-02-28, then minus one
    day gives 2021-02-27. The documented convention is uncertain near the end anyway
    (``temporal.VALIDITY_MARGIN_DAYS``)."""

    assert add_period(date(2020, 2, 29), 1, 0) == date(2021, 2, 28)
    assert add_period_minus_one_day(date(2020, 2, 29), 1, 0) == date(2021, 2, 27)
    record = extract("《甲办法》\n本办法自2020年2月29日起施行，有效期1年。")
    assert record.value("validity_window")["nominal_end"] == date(2021, 2, 27)


# --- relations (PI-S3..S5) -----------------------------------------------------

_REPEALER = "《丙办法》\n本办法自2021年1月1日起施行。"


def _repeals(record: PolicyRecord) -> list[tuple[str, str]]:
    return [
        (item.modality.value, item.target_title)
        for item in record.relations
        if item.kind is RelationKind.REPEALS
    ]


def test_definite_repeal_is_recorded() -> None:
    record = extract(_REPEALER + "《丁办法》（国办发〔2019〕3号）同时废止。", "丙办法")
    assert _repeals(record) == [("definite", "丁办法")]


def test_waiting_condition_makes_a_repeal_conditional() -> None:
    record = extract(_REPEALER + "待新系统上线后，《丁办法》（国办发〔2019〕3号）废止。", "丙办法")
    assert _repeals(record) == [("conditional", "丁办法")]


def test_condition_without_dai_makes_a_repeal_conditional() -> None:
    """PI-S3, fixed in PI-2."""

    record = extract(_REPEALER + "新系统上线后，《丁办法》（国办发〔2019〕3号）废止。", "丙办法")
    assert _repeals(record) == [("conditional", "丁办法")]


def test_event_dated_repeal_is_conditional() -> None:
    """PI-S4, fixed in PI-2."""

    record = extract(
        _REPEALER + "《丁办法》（国办发〔2019〕3号）自省级平台建成之日起废止。", "丙办法"
    )
    assert _repeals(record) == [("conditional", "丁办法")]


def test_proviso_after_a_repeal_is_recorded_as_an_exception() -> None:
    """PI-S5, fixed in PI-2."""

    record = extract(
        _REPEALER + "《丁办法》（国办发〔2019〕3号）同时废止，但本办法施行前已批准的项目除外。",
        "丙办法",
    )
    repeal = next(item for item in record.relations if item.kind is RelationKind.REPEALS)
    assert repeal.modality is EffectModality.DEFINITE
    assert repeal.transition == ()
    assert [item.quote for item in repeal.exceptions] == ["但本办法施行前已批准的项目除外"]


# --- determinism and input order ------------------------------------------------------

_DOCS = [
    ("a", "《乙办法》（国办发〔2020〕1号）\n本办法自2020年3月1日起施行，有效期3年。", "乙办法"),
    ("b", "《乙办法》（国办发〔2020〕1号）\n本办法自2021年3月1日起施行。", "乙办法"),
    ("c", _REPEALER + "《丁办法》（国办发〔2019〕3号）同时废止。", "丙办法"),
    ("d", "《丁办法》（国办发〔2019〕3号）\n本办法自2019年1月1日起施行。", "丁办法"),
]


def _records(order: list[int], extractor_per_doc: bool = False) -> list[PolicyRecord]:
    rows = [_DOCS[i] for i in order]
    return [
        (PolicyFactExtractor() if extractor_per_doc else X).extract(doc_id, text, title=title)
        for doc_id, text, title in rows
    ]


def test_extraction_is_deterministic_and_stateless() -> None:
    once = [record.as_dict() for record in _records([0, 1, 2, 3])]
    again = [record.as_dict() for record in _records([0, 1, 2, 3])]
    fresh = [record.as_dict() for record in _records([0, 1, 2, 3], extractor_per_doc=True)]
    assert once == again == fresh


def test_a_records_extraction_does_not_depend_on_what_was_extracted_before() -> None:
    forward = {r.document_id: r.as_dict() for r in _records([0, 1, 2, 3])}
    for seed in range(5):
        order = [0, 1, 2, 3]
        random.Random(seed).shuffle(order)
        assert {r.document_id: r.as_dict() for r in _records(order)} == forward


def test_conflict_detection_finds_the_same_conflicts_in_any_record_order() -> None:
    def summary(order: list[int]) -> list[tuple[str, str, str, list[str]]]:
        return sorted(
            (c.subject, c.field, c.kind, sorted(repr(f.as_dict()) for f in c.facts))
            for c in detect_conflicts(_records(order))
        )

    assert summary([0, 1, 2, 3]) == summary([3, 2, 1, 0]) == summary([1, 0, 3, 2])
    assert summary([0, 1, 2, 3])  # the two 乙办法 records do disagree


def test_known_the_facts_inside_a_conflict_follow_record_order() -> None:
    """KNOWN (cosmetic): the facts of one conflict are listed in input order."""

    def first(order: list[int]) -> str:
        (conflict,) = detect_conflicts(_records(order))
        return conflict.facts[0].evidence[0].document_id

    assert (first([0, 1]), first([1, 0])) == ("a", "b")


def test_merge_does_not_depend_on_input_order_and_keeps_the_conflict() -> None:
    """PI-S2, fixed in PI-2: neither date is chosen and no window is copied."""

    ab = PolicyKnowledgeBase(_records([0, 1])).merged("乙办法")
    ba = PolicyKnowledgeBase(_records([1, 0])).merged("乙办法")
    assert ab is not None and ba is not None
    assert ab.as_dict() == ba.as_dict()
    assert ab.value("effective_on") is None and ab.value("validity_window") is None
    assert ab.value("effective_on_conflict") == ["2020-03-01", "2021-03-01"]


def test_repeal_status_does_not_depend_on_record_order() -> None:
    def status(order: list[int]) -> TemporalStatus:
        return PolicyKnowledgeBase(_records(order)).status_as_of("丁办法", date(2022, 1, 1)).status

    assert status([2, 3]) == status([3, 2]) == TemporalStatus.REPEALED_PER_STATEMENT


# --- boundaries and failure modes -----------------------------------------------------


@pytest.mark.parametrize("text", ["", "   \n\t ", "《甲办法》", "。。。；；；", "\n" * 50])
def test_degenerate_text_gives_an_empty_record(text: str) -> None:
    record = extract(text)
    assert record.facts == {}
    assert record.relations == []
    assert record.document_id == "d"


@pytest.mark.parametrize(
    "written", ["2021年2月30日", "2021年13月1日", "2021年4月31日", "2021年0月10日"]
)
def test_an_impossible_calendar_date_is_dropped_without_raising(written: str) -> None:
    record = extract(f"《甲办法》\n本办法自{written}起施行。")
    assert "effective_on" not in record.facts
    assert "effective_on_conflict" not in record.facts


@pytest.mark.parametrize(
    ("written", "expected"),
    [
        ("2021年3月1日", date(2021, 3, 1)),
        ("2021-03-01", date(2021, 3, 1)),
        ("二〇二一年三月一日", date(2021, 3, 1)),
        ("2021 年 3 月 1 日", date(2021, 3, 1)),
    ],
)
def test_date_spellings(written: str, expected: date) -> None:
    assert extract(f"《甲办法》\n本办法自{written}起施行。").value("effective_on") == expected


def test_long_text_is_read_to_the_end() -> None:
    text = "《甲办法》\n" + "第一条 为规范管理。" * 3000 + "本办法自2021年3月1日起施行。"
    assert extract(text).value("effective_on") == date(2021, 3, 1)


def test_unknown_document_kind_skips_the_header_number_rule() -> None:
    text = "国办发〔2020〕2号\n《甲办法》"
    assert extract(text).value("document_number") == "国办发〔2020〕2号"
    assert "document_number" not in extract(text, kind="unknown_kind").facts


def test_empty_title_falls_back_to_the_text() -> None:
    record = X.extract("d", "《甲办法》\n本办法自2021年3月1日起施行。")
    assert record.subject
    assert record.value("effective_on") == date(2021, 3, 1)


@pytest.mark.parametrize(
    ("text", "expected"),
    [("5", 5), ("十", 10), ("十二", 12), ("二十", 20), ("两", 2), ("一百", None), ("", None)],
)
def test_cn_number(text: str, expected: int | None) -> None:
    assert cn_number(text) == expected


def test_non_string_text_raises_type_or_attribute_error() -> None:
    with pytest.raises((TypeError, AttributeError)):
        X.extract("d", None, title="甲办法")  # type: ignore[arg-type]


# --- interface used by the question-answering path after PR #15 ----------------------


def test_single_clause_extraction_interface() -> None:
    """``rag/timing.py`` (PR #15) extracts one clause at a time and reads these facts."""

    definite = X.extract("doc", "本办法自2021年3月1日起施行。", title="甲办法")
    fact = definite.get("effective_on")
    assert fact is not None and fact.value == date(2021, 3, 1)
    assert len(fact.evidence) == 1
    conditional = X.extract("doc", "本办法待系统上线后自2021年5月1日起施行。", title="甲办法")
    assert conditional.get("effective_on") is None
    assert conditional.value("conditional_effective_on") == date(2021, 5, 1)
    assert "(?P<ytag>" in date_pattern("tag")
