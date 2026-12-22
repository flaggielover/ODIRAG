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
from datetime import date, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from app.policy_intelligence.extraction import PolicyFactExtractor
from app.policy_intelligence.fact_extraction.values import VALIDITY_MARGIN_DAYS
from app.policy_intelligence.models import FactStatus, PolicyRecord
from app.policy_intelligence.render import render_comparison
from app.policy_intelligence.temporal import (
    CORPUS_CAVEAT,
    UNRESOLVED_CAVEAT,
    PolicyKnowledgeBase,
    TemporalStatus,
)

REPO = Path(__file__).resolve().parents[3]
DEV_SET_SHA256 = "57517a280f6af79bee6bff53c4e26a1c974762a02d1aa26cbd1115adc2c0759b"
FIXED_GROUPS = ("S1", "S2", "S6")


def _load_scorer() -> ModuleType:
    path = REPO / "scripts/eval/policy_semantics_score.py"
    spec = importlib.util.spec_from_file_location("policy_semantics_score", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


scorer = _load_scorer()
CASES = scorer.load_cases(scorer.DEV_SET)


def record(text: str, title: str = "甲办法", document_id: str = "a") -> PolicyRecord:
    return PolicyFactExtractor().extract(document_id, text, title=title)


# --- the frozen public set ------------------------------------------------------------


def test_the_public_set_is_the_frozen_one() -> None:
    raw = scorer.DEV_SET.read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(raw).hexdigest() == DEV_SET_SHA256


@pytest.mark.parametrize(
    "case",
    [case for case in CASES if case["group"] in FIXED_GROUPS],
    ids=lambda case: case["case_id"],
)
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
