"""PI-2: the semantic fixes S1-S6 against the frozen contract (docs/v2/PI2_SEMANTIC_CONTRACT.md).

The public cases live in ``pi2_semantic_dev_v1.jsonl`` and are scored by
``scripts/eval/policy_semantics_score.py``; the tests here add boundaries and
properties. All texts are synthetic.
"""

from __future__ import annotations

import hashlib
import importlib.util
import itertools
import sys
import time
from datetime import date, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from app.policy_intelligence.extraction import PolicyFactExtractor
from app.policy_intelligence.fact_extraction.values import (
    VALIDITY_MARGIN_DAYS,
    add_period_minus_one_day,
    read_written_date,
)
from app.policy_intelligence.merge import merge_records
from app.policy_intelligence.models import (
    EffectModality,
    FactStatus,
    PolicyRecord,
    PolicyRelation,
    RelationKind,
)
from app.policy_intelligence.render import render_comparison
from app.policy_intelligence.temporal import (
    CORPUS_CAVEAT,
    UNRESOLVED_CAVEAT,
    PolicyKnowledgeBase,
    TemporalStatus,
)

REPO = Path(__file__).resolve().parents[3]
# the development sets of the four rounds and Codex's opened sets A and B
_DIGESTS = {
    "dev_v1": "57517a280f6af79bee6bff53c4e26a1c974762a02d1aa26cbd1115adc2c0759b",
    "codex_a": "0a0ed2875830c3fa7a753cfb1256939223943c0b5d43b3e8481a558d2b5b1bbe",
    "dev_r2": "021fa9e5cf2db2a92b2cb16954e9eeaae5faf96e19aa420993429a1dbd4b8cf6",
    "codex_b": "6e746f8245ec2204a2e115ee269de906815234fde42eeb7b67a3b4c72e8193e5",
    "dev_r3": "f0a961c181aa493c995bc48dd725246430f115dd7bf0fd09fa744b1daab782cb",
    "dev_r4": "c88a05d5c4a5d8beeff048a16109e3462b863819a4f292428f7b9b545015033a",
}
FROZEN_SETS = {f"pi2_semantic_{name}.jsonl": digest for name, digest in _DIGESTS.items()}


def _load_scorer() -> ModuleType:
    path = REPO / "scripts/eval/policy_semantics_score.py"
    spec = importlib.util.spec_from_file_location("policy_semantics_score", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


scorer = _load_scorer()
CASES = [case for name in FROZEN_SETS for case in scorer.load_cases(scorer.DEV_SET.with_name(name))]


def record(text: str, title: str = "甲办法", document_id: str = "a") -> PolicyRecord:
    return PolicyFactExtractor().extract(document_id, text, title=title)


# --- the frozen public set ------------------------------------------------------------


@pytest.mark.parametrize(("name", "digest"), FROZEN_SETS.items())
def test_the_public_sets_are_the_frozen_ones(name: str, digest: str) -> None:
    raw = scorer.DEV_SET.with_name(name).read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(raw).hexdigest() == digest


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["case_id"])
def test_public_case(case: dict[str, Any]) -> None:
    result = scorer.score_case(case)
    assert result["pass"], result


def test_scorer_never_counts_an_abstention_as_correct() -> None:
    def outcome(kind: str, status: str) -> str:
        case = {"class": kind, "status": None if kind == "must_abstain" else "repealed"}
        return str(scorer.outcome(case, status))

    assert outcome("must_decide", "repealed") == "correct_decision"
    assert outcome("must_decide", "unknown") == "over_abstention"
    assert outcome("must_decide", "expired") == "wrong_decision"
    assert outcome("must_abstain", "repeal_unresolved") == "safe_abstention"
    assert outcome("must_abstain", "repealed") == "wrong_decision"
    assert outcome("may_abstain", "unknown") == "safe_abstention"
    assert outcome("may_abstain", "repealed") == "correct_decision"
    assert outcome("may_abstain", "expired") == "wrong_decision"


# --- S1: period against stated expiry -------------------------------------------------

NOMINAL_END = date(2024, 12, 31)  # 2020-01-01 plus five years


def _with_expiry(expires: date) -> str:
    return (
        "《甲办法》\n本办法自2020年1月1日起施行，有效期5年。\n"
        f"本办法有效期至{expires.year}年{expires.month}月{expires.day}日。"
    )


@pytest.mark.parametrize("sign", [-1, 1])
def test_s1_tolerance_is_the_uncertainty_margin(sign: int) -> None:
    within = NOMINAL_END + timedelta(days=sign * VALIDITY_MARGIN_DAYS)
    beyond = NOMINAL_END + timedelta(days=sign * (VALIDITY_MARGIN_DAYS + 1))
    assert "validity_inconsistent" not in record(_with_expiry(within)).facts
    fact = record(_with_expiry(beyond)).facts["validity_inconsistent"]
    assert fact.status is FactStatus.UNKNOWN
    assert fact.value == {"nominal_end": NOMINAL_END, "expires_on": beyond}
    assert len(fact.evidence) == 3


def test_s1_is_undecided_exactly_where_the_two_ends_disagree() -> None:
    kb = PolicyKnowledgeBase([record(_with_expiry(date(2022, 12, 31)))])

    def status(day: date) -> TemporalStatus:
        return kb.status_as_of("甲办法", day).status

    margin = timedelta(days=VALIDITY_MARGIN_DAYS)
    assert status(date(2022, 12, 31)) is TemporalStatus.WITHIN_STATED_VALIDITY
    assert status(date(2023, 1, 1)) is TemporalStatus.UNKNOWN
    assert status(NOMINAL_END + margin) is TemporalStatus.UNKNOWN
    assert status(NOMINAL_END + margin + timedelta(days=1)) is TemporalStatus.EXPIRED_PER_VALIDITY


def test_s1_a_disputed_period_or_expiry_is_not_also_called_inconsistent() -> None:
    two_ends = record(_with_expiry(date(2022, 12, 31)) + "\n本办法有效期至2023年12月31日。")
    assert "expires_on_conflict" in two_ends.facts
    assert not {"validity_inconsistent", "validity_window"} & set(two_ends.facts)


# --- S2: merging ----------------------------------------------------------------------

HEAD = "《乙办法》（国办发〔2020〕1号）\n"
STATEMENTS = (
    "本办法自2020年3月1日起施行，有效期3年。",
    "本办法自2021年3月1日起施行。",
    "本办法有效期5年。",
    "本办法有效期至2022年12月31日。",
    "2020年1月3日，财政部印发《乙办法》。本办法自印发之日起施行。",
    "本办法由财政部负责解释。",
)


def _parts(*indices: int) -> list[PolicyRecord]:
    return [record(HEAD + STATEMENTS[i], "乙办法", f"doc-{i}") for i in indices]


@pytest.mark.parametrize(
    "chosen", [c for n in (2, 3) for c in itertools.combinations(range(len(STATEMENTS)), n)]
)
def test_s2_no_order_changes_the_merged_record_or_the_status(chosen: tuple[int, ...]) -> None:
    results = []
    for order in itertools.permutations(chosen):
        kb = PolicyKnowledgeBase(_parts(*order))
        merged = kb.merged("乙办法")
        assert merged is not None
        days = [date(year, 6, 1) for year in range(2019, 2027)]
        results.append((merged.as_dict(), [kb.status_as_of("乙办法", d).as_dict() for d in days]))
    assert all(result == results[0] for result in results)


@pytest.mark.parametrize("count", [1, 2, 3])
def test_s2_repeating_a_document_changes_no_fact(count: int) -> None:
    text = HEAD + STATEMENTS[0]
    kb = PolicyKnowledgeBase([record(text, "乙办法", f"copy-{i}") for i in range(count)])
    merged = kb.merged("乙办法")
    assert merged is not None
    single = record(text, "乙办法", "copy-0")
    assert {k: v.value for k, v in merged.facts.items()} == {
        k: v.value for k, v in single.facts.items()
    }


def test_s2_every_side_of_a_conflict_is_cited() -> None:
    merged = PolicyKnowledgeBase(_parts(0, 1)).merged("乙办法")
    assert merged is not None
    conflict = merged.facts["effective_on_conflict"]
    assert conflict.value == ["2020-03-01", "2021-03-01"]
    assert {item.document_id for item in conflict.evidence} == {"doc-0", "doc-1"}
    assert "effective_on" not in merged.facts and "validity_window" not in merged.facts


def test_s2_a_conflict_inside_one_document_survives_the_merge() -> None:
    disputed = record(HEAD + STATEMENTS[1] + "\n本办法自2022年3月1日起施行。", "乙办法", "x")
    assert "effective_on_conflict" in disputed.facts
    merged = PolicyKnowledgeBase([disputed, *_parts(0)]).merged("乙办法")
    assert merged is not None
    assert merged.value("effective_on_conflict") == ["2020-03-01", "2021-03-01", "2022-03-01"]
    assert "effective_on" not in merged.facts


def test_s2_the_window_is_derived_from_the_merged_facts() -> None:
    kb = PolicyKnowledgeBase(_parts(1, 2))
    merged = kb.merged("乙办法")
    assert merged is not None
    window = merged.facts["validity_window"]
    assert window.status is FactStatus.DERIVED
    assert window.value["nominal_end"] == date(2026, 2, 28)
    assert {item.document_id for item in window.evidence} == {"doc-1", "doc-2"}


def test_s2_same_titled_policies_with_different_numbers_are_not_a_conflict() -> None:
    other = record(
        "《乙办法》（国办发〔2023〕9号）\n本办法自2023年3月1日起施行。", "乙办法", "other"
    )
    kb = PolicyKnowledgeBase([*_parts(0), other])
    merged = kb.merged("乙办法", number="国办发〔2020〕1号")
    assert merged is not None and merged.value("effective_on") == date(2020, 3, 1)


def test_s2_comparison_says_conflict_instead_of_not_stated() -> None:
    kb = PolicyKnowledgeBase([*_parts(0, 1), record("《甲办法》\n本办法自2019年1月1日起施行。")])
    comparison = kb.compare(["乙办法", "甲办法"], "effective_on")
    assert comparison.order is None
    text = render_comparison(comparison, "施行日期")
    assert "《乙办法》施行日期：陈述互相冲突，未选取[doc-0:" in text
    assert "《乙办法》施行日期：文件未载明" not in text


# --- S6: what is said about repeals next to a status ----------------------------------


def test_s6_the_caveat_matches_what_the_corpus_holds() -> None:
    policy = record("《丁办法》\n本办法自2019年1月1日起施行。", "丁办法", "d")
    base = record("《丙办法》\n在《丁办法》基础上制定本办法。", "丙办法", "c")
    repealer = record("《丙办法》\n待新系统上线后，《丁办法》废止。", "丙办法", "c")

    def notes(*records: PolicyRecord) -> tuple[str, ...]:
        return (
            PolicyKnowledgeBase([policy, *records]).status_as_of("丁办法", date(2022, 6, 1)).notes
        )

    assert notes()[-1] == CORPUS_CAVEAT
    assert notes(base)[-1] == CORPUS_CAVEAT  # "based on" is neither a repeal nor a revision
    assert notes(repealer)[-1] == UNRESOLVED_CAVEAT


# --- S3 and S4: when a repeal takes effect --------------------------------------------

REPEALER = "《丙办法》\n本办法自2021年1月1日起施行。"
ISSUED = "《丙办法》\n2020年12月1日，财政部印发《丙办法》。本办法自2021年1月1日起施行。"


def _repeal(statement: str, head: str = REPEALER) -> PolicyRelation:
    found = [
        item
        for item in record(head + statement, "丙办法", "c").relations
        if item.kind is RelationKind.REPEALS and item.target_title == "丁办法"
    ]
    assert len(found) == 1, found
    return found[0]


def _repeal_status(statement: str, day: date, head: str = REPEALER) -> TemporalStatus:
    target = record("《丁办法》\n本办法自2019年1月1日起施行。", "丁办法", "d")
    kb = PolicyKnowledgeBase([record(head + statement, "丙办法", "c"), target])
    return kb.status_as_of("丁办法", day).status


@pytest.mark.parametrize(
    ("statement", "condition"),
    [
        ("新系统上线后，届时《丁办法》废止。", "新系统上线后"),
        ("新系统上线后，\n《丁办法》废止。", "新系统上线后"),
        ("新系统上线后原《丁办法》废止。", "新系统上线后"),
        ("第三十条 新系统上线后，《丁办法》废止。", "新系统上线后"),
        ("附则：新系统上线后，《丁办法》废止。", "新系统上线后"),
        ("过渡期届满，《丁办法》自行废止。", "过渡期届满"),
        ("自下月起，《丁办法》废止。", "自下月起"),
        ("本办法施行满一年后，《丁办法》废止。", "本办法施行满一年后"),
        ("待本办法施行、新系统上线后，《丁办法》废止。", "待本办法施行、新系统上线后"),
        ("待本办法施行后，在资金到位的前提下，《丁办法》废止。", "在资金到位的前提下"),
        ("待本办法施行后，经省政府批准后，《丁办法》废止。", "经省政府批准后"),
        ("《丁办法》自省级平台建成之日起，予以废止。", "自省级平台建成之日起"),
        ("《丁办法》自2023年1月起废止。", "自2023年1月起"),
        ("《戊办法》自省级平台建成之日起废止，《丁办法》同时废止。", "自省级平台建成之日起"),
    ],
)
def test_s3_s4_an_event_of_unknown_date_is_a_condition(statement: str, condition: str) -> None:
    repeal = _repeal(statement)
    assert (repeal.modality.value, repeal.condition) == ("conditional", condition)
    assert _repeal_status(statement, date(2022, 6, 1)) is TemporalStatus.REPEAL_UNRESOLVED


@pytest.mark.parametrize(
    "statement",
    [
        "同时，《丁办法》废止。",
        "与此同时，《丁办法》废止。",
        "自即日起，《丁办法》废止。",
        "施行后，《丁办法》废止。",
        "自发布之日起施行，《丁办法》同时废止。",
        "《丙办法》施行后，《丁办法》同时废止。",
        "待本办法施行后，《丁办法》废止。",
        "《丁办法》在本办法施行后同时废止。",
        "国家另有规定时，从其规定。《丁办法》同时废止。",
        "新系统上线后，《戊办法》废止；《丁办法》同时废止。",
    ],
)
def test_s3_s4_the_source_own_commencement_is_no_condition(statement: str) -> None:
    repeal = _repeal(statement)
    assert (repeal.modality.value, repeal.condition) == ("definite", None)
    assert _repeal_status(statement, date(2020, 6, 1)) is TemporalStatus.EFFECTIVE_NO_END_STATED
    assert _repeal_status(statement, date(2021, 1, 1)) is TemporalStatus.REPEALED_PER_STATEMENT


@pytest.mark.parametrize(
    "statement",
    [
        "2021年6月1日后，《丁办法》废止。",
        "2021年6月1日以后，《丁办法》废止。",
        "自2021年6月1日零时起，《丁办法》废止。",
        "《丁办法》自2021年6月1日（含）起废止。",
        "《丁办法》于2021年6月1日后废止。",
    ],
)
def test_s3_s4_a_calendar_date_is_the_date_of_the_repeal(statement: str) -> None:
    repeal = _repeal(statement)
    assert repeal.modality.value == "definite" and repeal.effective_from == date(2021, 6, 1)
    quoted = "".join(item.quote for item in (repeal.evidence, *repeal.effective_evidence))
    assert "2021年6月1日" in quoted
    assert _repeal_status(statement, date(2021, 5, 31)) is TemporalStatus.EFFECTIVE_NO_END_STATED
    assert _repeal_status(statement, date(2021, 6, 1)) is TemporalStatus.REPEALED_PER_STATEMENT


def test_s3_a_date_further_away_in_the_sentence_does_not_date_the_repeal() -> None:
    repeal = _repeal("自2021年6月1日起，按新标准执行，《丁办法》同时废止。")
    assert (repeal.modality.value, repeal.effective_from) == ("definite", None)


@pytest.mark.parametrize(
    "statement",
    [
        "《丁办法》设定的优惠政策到期后废止。",
        "《丁办法》自新系统上线之日起不予废止。",
        "《丁办法》自发布之日起施行，原办法同时废止。",
        "《丁办法》自省级平台建成之日起不再受理新申请。",
    ],
)
def test_s4_words_between_title_and_verb_do_not_make_a_repeal(statement: str) -> None:
    relations = record(REPEALER + statement, "丙办法", "c").relations
    assert not [item for item in relations if item.target_title == "丁办法"]


@pytest.mark.parametrize(
    "statement", ["《丁办法》自本办法印发之日起废止。", "自本办法印发之日起，《丁办法》废止。"]
)
def test_s4_the_source_own_issue_date_dates_the_repeal(statement: str) -> None:
    repeal = _repeal(statement, ISSUED)
    assert (repeal.modality.value, repeal.effective_event) == ("definite", "issued_on")
    before, on = date(2020, 11, 30), date(2020, 12, 1)
    assert _repeal_status(statement, before, ISSUED) is TemporalStatus.EFFECTIVE_NO_END_STATED
    assert _repeal_status(statement, on, ISSUED) is TemporalStatus.REPEALED_PER_STATEMENT
    assert _repeal(statement).modality.value == "conditional"  # no 印发 date in the text


def test_s4_the_issue_date_may_come_from_another_document_and_is_then_cited() -> None:
    source = record(REPEALER + "《丁办法》自本办法印发之日起废止。", "丙办法", "c")
    dated = record("2020年12月1日，财政部印发《丙办法》。", "丙办法", "e")
    other = record("2020年12月9日，财政部印发《丙办法》。", "丙办法", "f")
    target = record("《丁办法》\n本办法自2019年1月1日起施行。", "丁办法", "d")
    known = PolicyKnowledgeBase([source, dated, target]).status_as_of("丁办法", date(2020, 12, 5))
    assert known.status is TemporalStatus.REPEALED_PER_STATEMENT
    assert {item.document_id for item in known.evidence} == {"c", "e"}
    disputed = PolicyKnowledgeBase([source, dated, other, target])
    status = disputed.status_as_of("丁办法", date(2020, 12, 20)).status
    assert status is TemporalStatus.REPEAL_UNRESOLVED


@pytest.mark.parametrize(
    "bodies",
    [
        "省政府",
        "市委",
        "省委省政府",
        "省委、省政府",
        "省政府和省财政厅",
        "省教育厅、省政府联合",
        "市委、市政府办公厅",
        "中办、国办",
        "国务院",
        "财政部",
        "",
    ],
)
def test_s4_the_issue_date_is_read_whoever_the_issuer_is(bodies: str) -> None:
    for comma in ("", "，"):
        source = record(f"《丙办法》\n2020年12月1日{comma}{bodies}印发《丙办法》。", "丙办法", "c")
        assert source.value("issued_on") == date(2020, 12, 1)


@pytest.mark.parametrize(
    "sentence",
    [
        "2020年12月1日，省政府印发《戊办法》。",
        "2020年12月1日，省政府印发《戊办法》，配套《丙办法》。",
        "2020年12月1日，省政府印发《戊办法》，省教育厅制定《丙办法》。",
        "2020年12月1日，省政府印发《关于废止〈丙办法〉的决定》。",
        "2020年12月1日，省政府印发修订前的《丙办法》。",
        "2020年12月1日，省政府研究后印发《丙办法》。",
        "2020年12月1日，省政府未印发《丙办法》。",
        "2020年12月1日前，省政府印发《丙办法》。",
        "省政府印发《丙办法》。",
    ],
)
def test_s4_the_date_of_another_event_or_document_is_not_the_issue_date(sentence: str) -> None:
    assert record("《丙办法》\n" + sentence, "丙办法", "c").value("issued_on") is None


@pytest.mark.parametrize("bodies", ["财政部", "省政府", "国务院"])
@pytest.mark.parametrize(
    "planned",
    [
        "拟于{day}由{bodies}印发《丙办法》。",
        "拟由{bodies}于{day}印发《丙办法》。",
        "计划{day}，{bodies}印发《丙办法》。",
        "预计于{day}，{bodies}印发《丙办法》。",
        "原定于{day}由{bodies}印发《丙办法》。",
        "将于{day}由{bodies}印发《丙办法》。",
        "将由{bodies}于{day}印发《丙办法》。",
    ],
)
def test_s4_a_planned_issue_is_not_a_known_date(planned: str, bodies: str) -> None:
    sentence = planned.format(day="2020年12月1日", bodies=bodies)
    assert record("《丙办法》\n" + sentence, "丙办法", "c").value("issued_on") is None
    # nor does it date a commencement or a repeal, before or after that day
    source = record(f"《丙办法》\n{sentence}本办法自印发之日起施行。", "丙办法", "c")
    assert source.value("effective_on") is None
    statement = "《丁办法》自本办法印发之日起废止。"
    for as_of in (date(2020, 12, 15), date(2021, 6, 1)):
        assert _repeal_status(statement, as_of, sentence) is TemporalStatus.REPEAL_UNRESOLVED


@pytest.mark.parametrize(
    "before",
    [
        "经省委同意，",
        "经批准后于",
        "方案拟定后，",
        "起草组草拟文本后",
        "该计划于",
        "五年计划",
        "拟修订的条款另行公布。",
        "计划外的项目不受理，",
        "《拟议事项清单》于",
        "财政部将该办法于",
    ],
)
def test_s4_other_words_before_the_date_do_not_make_it_a_plan(before: str) -> None:
    text = f"《丙办法》\n{before}2020年12月1日，财政部印发《丙办法》。"
    assert record(text, "丙办法", "c").value("issued_on") == date(2020, 12, 1)


# --- S5: exceptions -------------------------------------------------------------------

NUMBERED = "（国办发〔2019〕3号）"
# how the repeal is treated: statement with {x} for the exception, text before it, status
UNDECIDED_REPEALS = {
    "conditional": ("新系统上线后，《丁办法》废止{x}。", REPEALER, "repeal_unresolved"),
    "event": ("《丁办法》自新系统上线之日起废止{x}。", REPEALER, "repeal_unresolved"),
    "issue date unknown": ("《丁办法》自本办法印发之日起废止{x}。", REPEALER, "repeal_unresolved"),
    "undated": ("《丁办法》同时废止{x}。", "《丙办法》\n", "repeal_unresolved"),
    "future": ("《丁办法》自2030年1月1日起废止{x}。", REPEALER, "effective_no_end_stated"),
    "partial": ("《丁办法》第三条同时废止{x}。", REPEALER, "effective_no_end_stated"),
    "proposed": (
        "拟自2021年6月1日起，《丁办法》同时废止{x}。",
        REPEALER,
        "effective_no_end_stated",
    ),
}


@pytest.mark.parametrize("treatment", UNDECIDED_REPEALS)
def test_s5_an_exception_is_reported_however_the_repeal_is_treated(treatment: str) -> None:
    statement, head, status = UNDECIDED_REPEALS[treatment]
    target = record("《丁办法》\n本办法自2019年1月1日起施行。", "丁办法", "d")

    def assess(exception: str) -> Any:
        source = record(head + statement.format(x=exception), "丙办法", "c")
        results = [
            PolicyKnowledgeBase(list(order)).status_as_of("丁办法", date(2022, 1, 1))
            for order in itertools.permutations([source, target])
        ]
        assert results[0] == results[1]
        return results[0]

    plain, carved = assess(""), assess("，但已登记的机构除外")
    assert plain.status.value == carved.status.value == status  # an exception decides nothing
    quoted = [item for item in carved.evidence if item.quote == "但已登记的机构除外"]
    assert [item.document_id for item in quoted] == ["c"]
    assert any("废止" in item.quote for item in carved.evidence)  # what it is an exception to
    said = [note for note in carved.notes if "例外" in note]
    assert len(said) == 1 and "《丙办法》" in said[0] and "但已登记的机构除外" in said[0]
    assert "不表示废止已经生效" in said[0]
    assert not any("例外" in note for note in plain.notes)


def test_s5_an_exception_is_reported_for_a_namesake_and_an_expired_policy() -> None:
    bare = record(
        "《丁办法》\n本办法自2023年1月1日起施行。原《丁办法》同时废止，但旧证除外。", "丁办法", "n"
    )
    old = record(f"《丁办法》{NUMBERED}\n本办法自2019年1月1日起施行。", "丁办法", "d")
    namesake = PolicyKnowledgeBase([bare, old]).status_as_of(
        "丁办法", date(2024, 1, 1), number="国办发〔2019〕3号"
    )
    assert namesake.status is TemporalStatus.REPEAL_UNRESOLVED
    assert "但旧证除外" in [item.quote for item in namesake.evidence]
    source = record(REPEALER + "新系统上线后，《丁办法》废止，但旧证除外。", "丙办法", "c")
    ended = record(
        "《丁办法》\n本办法自2019年1月1日起施行，有效期至2020年12月31日。", "丁办法", "d"
    )
    expired = PolicyKnowledgeBase([source, ended]).status_as_of("丁办法", date(2022, 1, 1))
    assert expired.status is TemporalStatus.EXPIRED_PER_VALIDITY
    assert "但旧证除外" in [item.quote for item in expired.evidence]
    assert any("例外" in note for note in expired.notes)


def test_s5_an_undecided_exception_stays_next_to_a_repeal_that_took_effect() -> None:
    target = record("《丁办法》\n本办法自2019年1月1日起施行。", "丁办法", "d")
    undecided = record(REPEALER + "新系统上线后，《丁办法》废止，但旧证除外。", "丙办法", "c")
    for title in ("乙办法", "戊办法"):  # sorted before and after 《丙办法》
        decided = record(f"《{title}》\n自2021年6月1日起，《丁办法》废止。", title, title)
        for order in itertools.permutations([undecided, decided, target]):
            result = PolicyKnowledgeBase(list(order)).status_as_of("丁办法", date(2022, 1, 1))
            assert result.status is TemporalStatus.REPEALED_PER_STATEMENT
            # a note about the exception never comes without its source
            noted = any("但旧证除外" in note for note in result.notes)
            assert noted == ("但旧证除外" in [item.quote for item in result.evidence])


@pytest.mark.parametrize(
    ("statement", "quoted"),
    [
        ("《丁办法》除第五条外同时废止。", ["除第五条外"]),
        ("《丁办法》（第五条除外）同时废止。", ["第五条除外"]),
        ("除第五条外，《戊办法》、《丁办法》同时废止。", ["除第五条外"]),
        ("《丁办法》同时废止，但涉密项目除外，已受理的仍按原规定办理。", ["但涉密项目除外"]),
        ("《丁办法》同时废止，自2021年1月1日起执行，但金融机构除外。", []),
        ("《丁办法》同时废止，但金融机构适用本办法时除外的情形另行规定。", []),
        ("除第五条外，各条自发布之日起施行，《丁办法》同时废止。", []),
    ],
)
def test_s5_only_a_clause_next_to_the_repeal_is_its_exception(
    statement: str, quoted: list[str]
) -> None:
    repeal = _repeal(statement)
    assert [item.quote for item in repeal.exceptions] == quoted


def test_s5_a_repeated_repeal_keeps_the_exceptions_of_both() -> None:
    repeal = _repeal("《丁办法》同时废止，但涉密项目除外。《丁办法》同时废止，但已批准的项目除外。")
    assert [item.quote for item in repeal.exceptions] == ["但涉密项目除外", "但已批准的项目除外"]


def test_long_sentences_are_read_in_reasonable_time() -> None:
    """Looking back from a repeal is bounded; unbounded it took 30 times longer."""

    started = time.perf_counter()
    record(REPEALER + ("除" * 70 + "《丁办法》废止") * 300, "丙办法", "c")
    assert time.perf_counter() - started < 5


# --- dates in other notations (S1, S2, S4) ------------------------------------------------

EXACT = [
    "2022年十二月1日",
    "二○二二年十二月一日",
    "二〇二二年12月1日",
    "2022年12月1号",
    "2022.12.1",
]


@pytest.mark.parametrize(
    ("text", "earliest", "latest"),
    [
        *((text, date(2022, 12, 1), date(2022, 12, 1)) for text in EXACT),
        ("2022年元月1日", date(2022, 1, 1), date(2022, 1, 1)),
        ("2022年十二月三十一日", date(2022, 12, 31), date(2022, 12, 31)),
        ("2024 年 2 月", date(2024, 2, 1), date(2024, 2, 29)),
        ("2022年12月下旬", date(2022, 12, 1), date(2022, 12, 31)),
        ("2022年", date(2022, 1, 1), date(2022, 12, 31)),
        ("2022年底", date(2022, 12, 1), date(2022, 12, 31)),
        ("2022年年末", date(2022, 12, 1), date(2022, 12, 31)),
        ("2022年初", date(2022, 1, 1), date(2022, 12, 31)),
        ("2022年第三季度", date(2022, 1, 1), date(2022, 12, 31)),
        ("2022年2月30日", None, None),
        ("2022年二十二月1日", None, None),
        ("新规定出台之日", None, None),
    ],
)
def test_a_written_date_means_the_days_it_covers(
    text: str, earliest: date | None, latest: date | None
) -> None:
    assert read_written_date(text) == (earliest, latest)


@pytest.mark.parametrize("text", EXACT)
def test_other_notations_do_not_change_effective_on(text: str) -> None:
    """``rag/timing.py`` reads ``effective_on``: the new readings stay beside it."""

    found = record(f"《甲办法》\n本办法自{text}起施行。")
    assert found.get("effective_on") is None
    fact = found.get("effective_on_written")
    assert fact is not None and fact.value[0]["earliest"] == date(2022, 12, 1)


@pytest.mark.parametrize(
    "statement",
    [
        "申报工作自2026年一月1日起执行。",
        "《甲办法》的申报工作自2026年一月起执行。",
        "第五条自2026年一月1日起施行。",
        "本办法第五条自2026年一月1日起施行。",
        "《乙办法》自2026年一月1日起施行。",
        "附件自2026年一月起施行。",
        "本办法拟自2026年一月1日起施行。",
        "自2026年起执行新标准。",
        "许可证有效期至2022年十二月31日。",
        "《甲办法》核发的许可证有效期至2022年底。",
        "有效期至2022年底的许可证应当换发。",
        "有效期到期后另行评估。",
        "有效期到期之日前三个月可以申请延续。",
        "有效期到期后继续执行至新规定出台之日止。",
    ],
)
def test_a_date_of_something_else_is_not_a_written_date_of_the_policy(
    statement: str,
) -> None:
    found = record(f"《甲办法》\n本办法自2020年4月1日起施行。{statement}")
    assert [name for name in found.facts if name.endswith("_written")] == []


@pytest.mark.parametrize(
    ("until", "day", "status"),
    [
        ("2024年1月", date(2024, 1, 1), TemporalStatus.WITHIN_STATED_VALIDITY),
        ("2024年1月", date(2024, 1, 2), TemporalStatus.UNKNOWN),
        ("2024年1月", date(2024, 1, 31), TemporalStatus.UNKNOWN),
        ("2024年1月", date(2024, 2, 1), TemporalStatus.EXPIRED_PER_VALIDITY),
        ("新规定出台之日", date(2030, 1, 1), TemporalStatus.UNKNOWN),
    ],
)
def test_s1_an_end_without_a_day_is_undecided_only_inside_its_range(
    until: str, day: date, status: TemporalStatus
) -> None:
    text = f"《甲办法》\n本办法自2020年4月1日起施行，有效期至{until}。"
    assert PolicyKnowledgeBase([record(text)]).status_as_of("甲办法", day).status is status


@pytest.mark.parametrize(
    ("rest", "day", "status"),
    [
        ("", date(2020, 3, 31), TemporalStatus.NOT_YET_EFFECTIVE),
        ("", date(2020, 4, 1), TemporalStatus.UNKNOWN),
        ("", date(2020, 4, 29), TemporalStatus.UNKNOWN),
        ("", date(2020, 4, 30), TemporalStatus.EFFECTIVE_NO_END_STATED),
        ("，有效期五年", date(2021, 1, 1), TemporalStatus.UNKNOWN),
        (
            "，有效期至2022年12月31日",
            date(2021, 1, 1),
            TemporalStatus.WITHIN_STATED_VALIDITY,
        ),
        (
            "，有效期至2022年12月31日",
            date(2023, 1, 1),
            TemporalStatus.EXPIRED_PER_VALIDITY,
        ),
    ],
)
def test_s2_a_commencement_without_a_day_is_undecided_only_inside_its_range(
    rest: str, day: date, status: TemporalStatus
) -> None:
    text = f"《甲办法》\n本办法自2020年4月起施行{rest}。"
    result = PolicyKnowledgeBase([record(text)]).status_as_of("甲办法", day)
    assert result.status is status
    assert any("2020年4月" in item.quote for item in result.evidence)


def test_s1_a_period_and_an_end_without_a_day_must_agree() -> None:
    text = "《甲办法》\n本办法自2019年1月1日起施行，有效期五年，至2026年底。"
    base = PolicyKnowledgeBase([record(text)])
    for day, status in (
        (date(2023, 1, 1), TemporalStatus.WITHIN_STATED_VALIDITY),
        (date(2024, 6, 1), TemporalStatus.UNKNOWN),
        (date(2027, 6, 1), TemporalStatus.EXPIRED_PER_VALIDITY),
    ):
        assert base.status_as_of("甲办法", day).status is status


@pytest.mark.parametrize(
    ("dates", "outcome"),
    [
        (["2020年4月1日", "2020年四月1日"], "effective_on"),
        (["2020年4月1日", "2020年4月"], "effective_on"),
        (["2020年四月1日", "2020年"], "effective_on"),
        (["2020年4月", "2020年"], "effective_on_imprecise"),
        (["2020年4月", "2020年5月"], "effective_on_conflict"),
        (["2020年4月1日", "2020年5月"], "effective_on_conflict"),
        (["2020年4月1日", "2020年2月30日"], "effective_on_conflict"),
        (["2020年四月1日", "2020年四月2日"], "effective_on_conflict"),
        (["2020年4月1日", "2021年4月1日", "2020年4月"], "effective_on_conflict"),
    ],
)
def test_s2_written_dates_are_weighed_in_any_order(dates: list[str], outcome: str) -> None:
    texts = [f"《甲办法》\n本办法自{item}起施行。" for item in dates]
    records = [record(text, document_id=str(index)) for index, text in enumerate(texts)]
    merged = [merge_records(list(order)) for order in itertools.permutations(records)]
    assert [item.as_dict() for item in merged] == [merged[0].as_dict()] * len(merged)
    names = [name for name in merged[0].facts if name.startswith("effective_on")]
    assert names == [outcome]
    if outcome != "effective_on":  # every statement is cited
        fact = merged[0].facts[outcome]
        assert {item.document_id for item in fact.evidence} == {
            item.document_id for item in records
        }
    # the statements of one document are weighed in the same way
    alone = merge_records([record("《甲办法》\n" + "".join(t.split("\n")[1] for t in texts))])
    assert [name for name in alone.facts if name.startswith("effective_on")] == [outcome]


def test_s2_several_dates_without_a_day_leave_the_days_they_share() -> None:
    texts = ["2020年", "2020年4月", "2020年"]
    records = [
        record(f"《甲办法》\n本办法自{text}起施行。", document_id=str(index))
        for index, text in enumerate(texts)
    ]
    assert merge_records(records).facts["effective_on_imprecise"].value == {
        "texts": ["2020年", "2020年4月"],
        "earliest": date(2020, 4, 1),
        "latest": date(2020, 4, 30),
    }


def test_s1_an_end_without_a_day_does_not_hide_the_margin_of_the_period() -> None:
    text = "《甲办法》\n本办法自2019年1月1日起施行，有效期五年，至2023年11月。"
    base = PolicyKnowledgeBase([record(text)])  # nominal end 2023-12-31
    unknown, expired = TemporalStatus.UNKNOWN, TemporalStatus.EXPIRED_PER_VALIDITY
    assert base.status_as_of("甲办法", date(2024, 1, 10)).status is unknown
    assert base.status_as_of("甲办法", date(2024, 1, 16)).status is expired


def test_s2_comparison_quotes_a_date_without_a_day() -> None:
    base = PolicyKnowledgeBase([record("《甲办法》\n本办法自2020年4月起施行。")])
    comparison = base.compare(["甲办法"], "effective_on")
    assert comparison.order is None
    assert "2020年4月" in comparison.notes[0] and "未载明" not in comparison.notes[0]
    shown = render_comparison(comparison, "施行日期").splitlines()[0]
    assert "2020年4月" in shown and "冲突" not in shown


def test_s4_an_impossible_repeal_date_is_not_the_commencement_of_the_source() -> None:
    for written in ("2020年2月30日", "2020年二月30日"):
        relation = _repeal(f"《丁办法》自{written}起废止。")
        assert relation.modality is EffectModality.CONDITIONAL
        assert relation.effective_from is None and written in str(relation.condition)


@pytest.mark.parametrize("verb", ["印发", "发布", "公布"])
@pytest.mark.parametrize(
    "bodies",
    [
        "省政府",
        "市委",
        "县党委",
        "国办",
        "国务院",
        "省委会同省政府",
        "省委、省政府联合",
        "省政府办公厅",
        "市委办公室",
        "市教育委员会",
    ],
)
def test_s4_a_verb_after_a_short_name_is_not_part_of_the_name(bodies: str, verb: str) -> None:
    text = f"《甲办法》\n2020年12月1日，{bodies}{verb}《甲办法》。"
    field = {"印发": "issued_on", "发布": "released_on", "公布": "promulgated_on"}[verb]
    assert record(text).value(field) == date(2020, 12, 1)


# --- S1 with dates that name no day: every reading is worked out one by one ------------

_STARTS = {
    "2020年1月1日": (date(2020, 1, 1), date(2020, 1, 1)),
    "2020年1月": (date(2020, 1, 1), date(2020, 1, 31)),
    "2020年": (date(2020, 1, 1), date(2020, 12, 31)),
}
_ENDS = {
    "2021年1月15日": (date(2021, 1, 15), date(2021, 1, 15)),
    "2021年6月": (date(2021, 6, 1), date(2021, 6, 30)),
    "2022年": (date(2022, 1, 1), date(2022, 12, 31)),
    "2028年12月31日": (date(2028, 12, 31), date(2028, 12, 31)),
}
_PERIODS = {"六个月": (0, 6), "一年": (1, 0), "九年": (9, 0)}


def _days(span: tuple[date, date]) -> list[date]:
    return [span[0] + timedelta(days=n) for n in range((span[1] - span[0]).days + 1)]


def _verdicts(start: str, period: str, end: str, as_of: date) -> set[bool]:
    """Whether the policy is over, for every pair of days the text may mean.

    A pair the period fits is settled by the stated end; only when no pair fits does the
    period count against it.
    """

    margin = timedelta(days=VALIDITY_MARGIN_DAYS)
    nominal = {add_period_minus_one_day(day, *_PERIODS[period]) for day in _days(_STARTS[start])}
    ends = _days(_ENDS[end])
    if any(abs(day - other) <= margin for day in nominal for other in ends):
        return {as_of > day for day in ends}
    found = {as_of > day for day in ends}
    for day in nominal:
        found |= {as_of > day + margin, as_of >= day - margin}
    return found


@pytest.mark.parametrize("end", _ENDS)
@pytest.mark.parametrize("period", _PERIODS)
@pytest.mark.parametrize("start", _STARTS)
def test_s1_a_definite_status_holds_for_every_reading(start: str, period: str, end: str) -> None:
    policy = record(f"《甲办法》\n本办法自{start}起施行，有效期{period}。有效期至{end}。")
    base = PolicyKnowledgeBase([policy])
    day = date(2020, 1, 1)
    while day < date(2030, 6, 1):
        status = base.status_as_of("甲办法", day).status
        if day > _STARTS[start][1]:
            verdicts = _verdicts(start, period, end, day)
            expected = TemporalStatus.UNKNOWN
            if len(verdicts) == 1:
                expected = (
                    TemporalStatus.EXPIRED_PER_VALIDITY
                    if verdicts == {True}
                    else TemporalStatus.WITHIN_STATED_VALIDITY
                )
            assert status is expected, day
        day += timedelta(days=13)


def test_s1_an_unresolved_contradiction_names_and_cites_both_statements() -> None:
    policy = record("《甲办法》\n本办法自2020年1月起施行，有效期一年。有效期至2028年12月31日。")
    result = PolicyKnowledgeBase([policy]).status_as_of("甲办法", date(2024, 9, 1))
    assert result.status is TemporalStatus.UNKNOWN
    assert any("载明的有效期与到期日不一致" in note for note in result.notes)
    quotes = " ".join(item.quote for item in result.evidence)
    assert "有效期一年" in quotes and "2028年12月31日" in quotes and "2020年1月" in quotes


@pytest.mark.parametrize(
    "text",
    [
        "本办法自2020年2月30日起施行，有效期九年。有效期至2022年12月31日。",
        "本办法自2020年1月起施行，有效期九年。有效期至2022年2月30日。",
    ],
)
def test_s1_a_day_that_does_not_exist_is_not_called_a_contradiction(text: str) -> None:
    result = PolicyKnowledgeBase([record(f"《甲办法》\n{text}")]).status_as_of(
        "甲办法", date(2024, 9, 1)
    )
    assert result.status is TemporalStatus.UNKNOWN
    assert not any("不一致" in note for note in result.notes)
    assert any("无法确定" in note for note in result.notes)
