"""Round 7 (PR #9): effect clauses are bound to their subject before any fact.

Contract for 自印发/发布/公布之日起施行 and the effective date it yields:

* every such clause is read; its subject is decided first, and a clause of
  another document is skipped entirely - it writes no ``effective_rule`` and
  does not stop the search for the subject's own clause;
* only the subject's own 印发/发布/公布 event dates a clause (the 成文 date is a
  different event);
* proposed and conditional clauses never yield a definite date;
* when the subject's own definite statements give different dates, none is
  chosen: ``effective_on_conflict`` records them and the status is unknown.

The metamorphic tests insert another policy's effect clause, expiry, validity
and issue event at the start, middle and end of a synthetic policy whose
repeal is read correctly; the subject's effective date and every status from
extraction to the as-of query must stay the same. Synthetic text only.
"""

from __future__ import annotations

from datetime import date

import pytest

from app.policy_intelligence import (
    PolicyFactExtractor,
    PolicyKnowledgeBase,
    TemporalStatus,
)
from app.policy_intelligence.models import PolicyRecord

NEW, OLD = "甲规〔2025〕2号", "甲规〔2020〕1号"
DAYS = [date(2025, 2, 1), date(2025, 2, 10), date(2025, 6, 1), date(2031, 1, 1)]

BASES = {
    "on issue": (
        "2025年2月10日，某某厅印发了《甲办法》。{middle}"
        f"本办法自印发之日起施行，《甲办法》（{OLD}）同时废止。"
    ),
    "explicit date": (
        "2025年1月5日，某某厅印发了《甲办法》。{middle}"
        f"本办法自2025年2月10日起施行，《甲办法》（{OLD}）同时废止。"
    ),
}
FOREIGN = {
    "on-issue clause": "《乙办法》自印发之日起施行。",
    "published clause": "《乙办法》自发布之日起施行。",
    "explicit effect": "《乙办法》自2026年1月1日起施行。",
    "expiry": "《乙办法》有效期至2027年12月31日。",
    "validity": "《乙办法》有效期为5年。",
    "issue event": "2024年1月1日，某某厅印发了《乙办法》。",
    "release event": "2024年3月3日，某某厅发布了《乙办法》。",
    # found by the independent review (round 7)
    "clause after a line break": "《乙办法》\n自印发之日起施行。",
    "former version": "原《甲办法》自印发之日起施行。",
    "same title, other number": "《甲办法》（乙规〔2019〕9号）自印发之日起施行。",
    "anaphor across sentences": "某某厅另行制定《乙办法》。该办法自印发之日起施行。",
    "attachment": "附件自印发之日起施行。",
    "one-character title": "《乙》自印发之日起施行。",
    "explicit date, anaphor": "《乙办法》另行印发，该办法自2026年1月1日起施行。",
    "explicit date after a line break": "《乙办法》\n自2026年1月1日起施行。",
    "expiry after a line break": "《乙办法》\n有效期至2027年12月31日。",
    "validity, anaphor": "《乙办法》另行印发，该办法有效期为5年。",
    "issue event, other number": "2024年1月1日，某某厅印发了《甲办法》（乙规〔2019〕9号）。",
    "issue event of the repealed version": f"2020年4月20日，某某厅印发了《甲办法》（{OLD}）。",
}


def _document(body: str) -> str:
    return f"某某厅关于印发《甲办法》的通知\n{NEW}\n各单位：\n{body}\n某某厅\n2025年2月10日"


def _record(doc: str, text: str, title: str = "甲办法") -> PolicyRecord:
    return PolicyFactExtractor().extract(doc, text, title=f"《{title}》", kind="normative_document")


def _old() -> PolicyRecord:
    return _record(
        "old",
        f"某某厅关于印发《甲办法》的通知\n{OLD}\n本办法自2020年5月1日起施行。\n某某厅\n2020年4月20日",
    )


def _observed(text: str) -> dict[str, object]:
    new = _record("new", text)
    kb = PolicyKnowledgeBase([new, _old()])
    facts = {
        name: (None if (fact := new.get(name)) is None else fact.value)
        for name in (
            "effective_on",
            "effective_rule",
            "effective_on_conflict",
            "expires_on",
            "validity_period",
            "validity_window",
            "issued_on",
            "released_on",
        )
    }
    relations = [(r.kind.value, r.target_number, r.effective_from) for r in new.relations]
    statuses = {
        (number, day): kb.status_as_of("甲办法", day, number=number).status
        for number in (NEW, OLD)
        for day in DAYS
    }
    return {"facts": facts, "relations": relations, "statuses": statuses}


@pytest.mark.parametrize("base", BASES)
def test_the_unaltered_policies_are_read_correctly(base: str) -> None:
    seen = _observed(_document(BASES[base].format(middle="")))
    assert seen["facts"]["effective_on"] == date(2025, 2, 10)  # type: ignore[index]
    assert seen["facts"]["effective_rule"] is None  # type: ignore[index]
    statuses = seen["statuses"]
    assert statuses[(OLD, date(2025, 6, 1))] is TemporalStatus.REPEALED_PER_STATEMENT  # type: ignore[index]
    assert statuses[(OLD, date(2025, 2, 1))] is not TemporalStatus.REPEALED_PER_STATEMENT  # type: ignore[index]
    assert statuses[(NEW, date(2025, 2, 1))] is TemporalStatus.NOT_YET_EFFECTIVE  # type: ignore[index]


@pytest.mark.parametrize("place", ["start", "middle", "end"])
@pytest.mark.parametrize("foreign", FOREIGN)
@pytest.mark.parametrize("base", BASES)
def test_another_policys_statements_change_nothing(base: str, foreign: str, place: str) -> None:
    clean = _observed(_document(BASES[base].format(middle="")))
    sentence = FOREIGN[foreign]
    body = BASES[base].format(middle=sentence if place == "middle" else "")
    body = f"{sentence}{body}" if place == "start" else body
    body = f"{body}{sentence}" if place == "end" else body
    assert _observed(_document(body)) == clean


def test_a_foreign_clause_alone_writes_no_rule() -> None:
    record = _record("new", _document("《乙办法》自印发之日起施行。本办法由某某厅负责解释。"))
    assert record.get("effective_rule") is None and record.get("effective_on") is None


@pytest.mark.parametrize(
    ("clause", "modality"),
    [
        ("本办法拟自印发之日起施行。", "proposed"),
        ("经省政府批准后，本办法自印发之日起施行。", "conditional"),
    ],
)
def test_proposed_and_conditional_clauses_stay_without_a_date(clause: str, modality: str) -> None:
    record = _record("new", _document(f"2025年2月10日，某某厅印发了《甲办法》。{clause}"))
    assert record.get("effective_on") is None
    rule = record.get("effective_rule")
    assert rule is not None and rule.attributes["modality"] == modality


@pytest.mark.parametrize(
    "body",
    [
        # an explicit date and an on-issue clause that disagree
        "2025年2月10日，某某厅印发了《甲办法》。本办法自2025年3月1日起施行。本办法自印发之日起施行。",
        # two on-issue clauses whose events carry different dates
        "2025年2月10日，某某厅印发了《甲办法》。2025年2月20日，某某厅发布了《甲办法》。"
        "本办法自印发之日起施行。本办法自发布之日起施行。",
        # two explicit dates (the first one used to win silently)
        "本办法自2025年3月1日起施行。本办法自2025年5月1日起施行。",
    ],
)
def test_disagreeing_own_statements_choose_no_date(body: str) -> None:
    record = _record("new", _document(f"{body}《甲办法》（{OLD}）同时废止。"))
    assert record.get("effective_on") is None
    conflict = record.get("effective_on_conflict")
    assert conflict is not None and len(conflict.value) == 2
    kb = PolicyKnowledgeBase([record, _old()])
    status = kb.status_as_of("甲办法", date(2025, 6, 1), number=NEW)
    assert status.status is TemporalStatus.UNKNOWN
    assert any("未选取" in note for note in status.notes)


def test_agreeing_own_statements_keep_the_date() -> None:
    body = (
        "2025年2月10日，某某厅印发了《甲办法》。"
        "本办法自2025年2月10日起施行。本办法自印发之日起施行。"
    )
    record = _record("new", _document(body))
    assert record.value("effective_on") == date(2025, 2, 10)
    assert record.get("effective_on_conflict") is None


def test_the_signature_date_never_dates_an_on_issue_clause() -> None:
    record = _record("new", _document("本办法自印发之日起施行。"))
    assert record.get("effective_on") is None
    assert record.value("effective_rule") == "自印发之日起施行"


# ------------------------------------- after the independent review (round 7)
def test_a_proposed_date_does_not_hide_a_later_definite_one() -> None:
    body = "本办法拟自2025年1月1日起施行。本办法自2025年3月1日起施行。"
    record = _record("new", _document(f"{body}《甲办法》（{OLD}）同时废止。"))
    assert record.value("effective_on") == date(2025, 3, 1)
    assert record.get("proposed_effective_on") is None


def test_an_anaphor_that_points_at_the_subject_still_binds() -> None:
    body = "2025年1月5日，某某厅印发了《甲办法》。该办法自2025年2月10日起施行。"
    assert _record("new", _document(body)).value("effective_on") == date(2025, 2, 10)
    body = "附件：《乙办法》\n本办法自2025年2月10日起施行。"  # 本 is always the subject
    assert _record("new", _document(body)).value("effective_on") == date(2025, 2, 10)


def _unnumbered(body: str) -> PolicyRecord:
    """A policy whose own 文号 is not stated anywhere."""

    return _record(
        "new", f"某某厅关于印发《甲办法》的通知\n各单位：\n{body}\n某某厅\n2025年2月10日"
    )


def test_issue_events_of_the_subject_that_disagree_date_nothing() -> None:
    body = (
        "2024年1月1日，某某厅印发了《甲办法》（乙规〔2019〕9号）。"
        "2025年1月5日，某某厅印发了《甲办法》。本办法自印发之日起施行。"
    )
    record = _unnumbered(body)
    assert record.get("issued_on") is None and record.get("effective_on") is None
    conflict = record.get("issued_on_conflict")
    assert conflict is not None and conflict.value == ["2024-01-01", "2025-01-05"]


def test_the_issue_event_of_a_repealed_number_is_not_the_subjects() -> None:
    body = (
        f"2020年4月20日，某某厅印发了《甲办法》（{OLD}）。本办法自印发之日起施行。"
        f"《甲办法》（{OLD}）同时废止。"
    )
    record = _unnumbered(body)
    assert record.get("issued_on") is None and record.get("effective_on") is None
    assert record.value("effective_rule") == "自印发之日起施行"


def test_same_title_with_a_number_is_undecidable_without_the_subjects_number() -> None:
    # Documented limit: with no number of its own, the text cannot tell whether
    # 《甲办法》(乙规...) is the subject; the disagreement is reported, no date chosen.
    body = (
        "2025年1月5日，某某厅印发了《甲办法》。本办法自2025年2月10日起施行。"
        "《甲办法》（乙规〔2019〕9号）自印发之日起施行。"
    )
    record = _unnumbered(body)
    assert record.get("effective_on") is None
    assert record.get("effective_on_conflict") is not None


def test_expiry_statements_of_the_subject_that_disagree_set_no_end() -> None:
    body = "本办法自2025年2月10日起施行，有效期至2027年12月31日。本办法有效期至2028年12月31日。"
    record = _record("new", _document(body))
    assert record.get("expires_on") is None and record.get("validity_window") is None
    assert record.get("expires_on_conflict") is not None
