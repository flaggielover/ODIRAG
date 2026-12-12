"""Round 6 (PR #9): one policy identity from extraction to the as-of status query.

Two invariants, checked end to end on synthetic text (fact extraction, identity
clustering, relation generation, ``relations_to`` and ``status_as_of``):

* 文号 are compared in their normalised form (``normalize_document_number``):
  full-width characters, extra spaces and another bracket around the year do not
  make a different document; a different year, serial, issuer or region does.
  The raw 文号 stays the one shown and cited.
* A relation is de-duplicated only after its target's identity is decided, on a
  key that includes the normalised 文号 and everything else that makes it a
  different statement. A dropped self-reference never hides a later relation;
  a repeated statement adds evidence to the one relation.
"""

from __future__ import annotations

from datetime import date

import pytest

from app.policy_intelligence import (
    PolicyFactExtractor,
    PolicyKnowledgeBase,
    RelationKind,
    TargetIdentity,
    TemporalStatus,
    parse_as_of,
)
from app.policy_intelligence.conflicts import detect_conflicts
from app.policy_intelligence.identity import (
    document_number_key,
    normalize_document_number,
    same_document_number,
)
from app.policy_intelligence.models import PolicyRecord

NEW = "甲规〔2025〕2号"
OLD = "甲规〔2020〕1号"
OLDER = "甲规〔2016〕3号"
REPEALED = TemporalStatus.REPEALED_PER_STATEMENT
NOT_REPEALED = {
    TemporalStatus.EFFECTIVE_NO_END_STATED,
    TemporalStatus.WITHIN_STATED_VALIDITY,
    TemporalStatus.NOT_YET_EFFECTIVE,
}

# The same 文号 as NEW, written differently.
SAME_AS_NEW = [
    "甲规〔２０２５〕２号",  # full-width digits
    "甲规〔2025〕 2号",  # a space
    "甲规 〔2025〕2号",
    "甲规　〔2025〕2号",  # ideographic space
    "甲规[2025]2号",
    "甲规［2025］2号",
    "甲规【2025】2号",
    "甲规(2025)2号",
    "甲规（2025）2号",
    "甲规\ufe5d2025\ufe5e2号",  # small tortoise-shell brackets
    "甲规 〔 2025 〕 2 号",
]
# Other documents: another year, serial, issuer or region.
NOT_NEW = [
    "甲规〔2024〕2号",
    "甲规〔2025〕1号",
    "甲规〔2025〕12号",
    "乙规〔2025〕2号",
    "甲规〔2025〕02号",
    "甲规〔2025〕2 2号",  # a space between digits is not dropped
]


def _citable(number: str) -> bool:
    """A 文号 with a round year bracket cannot be cited inside a bracketed citation
    after a title: the citation bracket itself is round. Such forms occur in headers."""

    return not any(mark in number for mark in "()\uff08\uff09")


def _notice(
    number: str | None, body: str, signed: str = "2025年2月10日", title: str = "甲办法"
) -> str:
    header = f"{number}\n" if number else ""
    return (
        f"某省人民政府办公厅关于印发《{title}》的通知\n{header}各市人民政府：\n"
        f"现将《{title}》印发给你们，请认真贯彻执行。{body}\n某省人民政府办公厅\n{signed}"
    )


def _record(doc: str, text: str, title: str = "甲办法") -> PolicyRecord:
    return PolicyFactExtractor().extract(doc, text, title=f"《{title}》", kind="normative_document")


def _old(number: str = OLD, doc: str = "old") -> PolicyRecord:
    return _record(doc, _notice(number, "本办法自2020年5月1日起施行。", signed="2020年4月20日"))


def _kb(*records: PolicyRecord) -> PolicyKnowledgeBase:
    kb = PolicyKnowledgeBase()
    for record in records:
        kb.add(record)
    return kb


def _repeals(record: PolicyRecord) -> list:  # type: ignore[type-arg]
    return [r for r in record.relations if r.kind is RelationKind.REPEALS]


# ---------------------------------------------------------------- normalisation
@pytest.mark.parametrize("variant", SAME_AS_NEW)
def test_format_variants_normalise_to_one_number(variant: str) -> None:
    assert normalize_document_number(variant) == NEW
    assert same_document_number(variant, NEW)


@pytest.mark.parametrize("other", NOT_NEW)
def test_different_documents_never_normalise_together(other: str) -> None:
    assert not same_document_number(other, NEW)
    for variant in SAME_AS_NEW:
        assert not same_document_number(other, variant)


def test_standards_and_orders_keep_their_identity() -> None:
    assert same_document_number("DB51/T 2987-2022", "ＤＢ５１／Ｔ２９８７－２０２２")
    assert not same_document_number("DB51/T 2987-2022", "DB50/T 2987-2022")
    assert not same_document_number("DB51/T 2987-2022", "DB51/T 2987-2023")
    assert same_document_number("川府令第12号", "川府令第１２号")
    assert not same_document_number("川府令第12号", "渝府令第12号")
    assert document_number_key(None) is None and document_number_key("  ") is None
    assert not same_document_number(None, None)


def test_a_space_between_digits_is_kept() -> None:
    # Folding it would turn "1 2号" into "12号", another document.
    assert not same_document_number("甲规〔2025〕1 2号", "甲规〔2025〕12号")
    assert not same_document_number("甲规〔2025〕1 2号", "甲规〔2025〕2号")
    assert normalize_document_number("甲规〔2025〕1  2号") == "甲规〔2025〕1 2号"
    assert same_document_number("甲规〔2025〕1 2号", "甲规〔2025〕1\u30002号")
    assert not same_document_number("甲规〔20 25〕2号", NEW)


# --------------------------------------------------- linking a question to a 文号
NATIONAL_NUMBER = "财预〔2023〕5号"
SICHUAN_NUMBER = "川财预〔2023〕5号"


def _numbered(doc: str, number: str, title: str) -> PolicyRecord:
    return _record(doc, _notice(number, "本办法自2023年3月1日起施行。", title=title), title=title)


def test_a_number_inside_a_longer_number_is_not_linked() -> None:
    national = _numbered("n", NATIONAL_NUMBER, "国家预算办法")
    sichuan = _numbered("s", SICHUAN_NUMBER, "四川预算办法")
    both = _kb(national, sichuan)
    for question in (f"{SICHUAN_NUMBER}现在是否有效？", "川财预（２０２３）５号现在是否有效？"):
        scores = dict(both.link(question, top=5))
        assert scores["四川预算办法"] == 1.0, question
        assert scores.get("国家预算办法", 0.0) < 1.0, question
    assert both.link(f"关于{NATIONAL_NUMBER}的执行")[0] == ("国家预算办法", 1.0)
    # Only the national document is known: a question naming the Sichuan number
    # (a region prefix in front of it) is not an exact match for it.
    alone = _kb(national)
    for question in (f"{SICHUAN_NUMBER}现在是否有效？", f"渝{NATIONAL_NUMBER}现在是否有效？"):
        assert dict(alone.link(question, top=5)).get("国家预算办法", 0.0) < 1.0, question
    for question in (
        f"{NATIONAL_NUMBER}现在是否有效？",
        f"在北京执行{NATIONAL_NUMBER}吗？",
        "财预﹝2023﹞5号现在是否有效？",
    ):
        assert alone.link(question)[0] == ("国家预算办法", 1.0), question
    assert dict(alone.link("财预〔2023〕15号现在是否有效？", top=5)).get("国家预算办法", 0.0) < 1.0


# --------------------------------------------- 1, 2: the same 文号, any format
@pytest.mark.parametrize("variant", [NEW, *SAME_AS_NEW])
def test_the_same_number_in_any_format_is_one_policy(variant: str) -> None:
    # 1/2. A same-titled statement citing the document's own 文号 (in any format)
    # is a self-reference: no relation.
    text = _notice(
        NEW, f"《甲办法》（{variant}）自2030年3月1日起废止。本办法自2025年3月1日起施行。"
    )
    if not _citable(variant):
        text = _notice(NEW, "本办法自2025年3月1日起施行。")
    record = _record("new", text)
    assert _repeals(record) == []
    # Two records of the document, the header written differently: one identity,
    # found by either spelling, and no 文号 conflict between the spellings.
    copy = _record("copy", _notice(variant, "本办法自2025年3月1日起施行。"))
    assert copy.value("document_number") == variant  # the raw form is kept
    kb = _kb(record, copy)
    identities, ambiguous = kb.identities("甲办法")
    assert len(identities) == 1 and ambiguous == []
    assert {r.document_id for r in kb.find(variant)} == {"new", "copy"}
    assert kb.link(f"{variant}现在是否有效？")[0] == ("甲办法", 1.0)
    for number in (None, NEW, variant):
        status = kb.status_as_of("甲办法", date(2025, 6, 1), number=number)
        assert status.status in NOT_REPEALED, (number, status)
    assert [c for c in detect_conflicts(kb.records) if c.field == "document_number"] == []


@pytest.mark.parametrize("variant", [v for v in SAME_AS_NEW if _citable(v)])
def test_a_repeal_cited_in_another_format_reaches_the_repealed_document(variant: str) -> None:
    old_variant = (
        variant.replace("2025", "2020").replace("２０２５", "２０２０").replace("2号", "1号")
    )
    old_variant = old_variant.replace("２号", "１号").replace("2 号", "1 号")
    assert same_document_number(old_variant, OLD)
    new = _record(
        "new", _notice(NEW, f"本办法自2025年3月1日起施行，《甲办法》（{old_variant}）同时废止。")
    )
    (relation,) = _repeals(new)
    assert relation.target_number == old_variant  # cited as written
    assert relation.target_identity is TargetIdentity.DISTINCT_VERSION
    kb = _kb(new, _old())
    old_record = next(r for r in kb.records if r.document_id == "old")
    assert [source.document_id for source, _ in kb.relations_to(old_record)] == ["new"]
    assert kb.status_as_of("甲办法", date(2025, 6, 1), number=OLD).status is REPEALED
    assert kb.status_as_of("甲办法", date(2025, 6, 1), number=variant).status in NOT_REPEALED


# ------------------------------------------- 3, 4, 5: different documents
@pytest.mark.parametrize(
    ("case", "other"),
    [
        ("different year", "甲规〔2024〕2号"),
        ("same year, different serial", "甲规〔2025〕1号"),
        ("different issuer", "乙规〔2025〕2号"),
    ],
)
def test_a_same_titled_document_with_another_number_is_another_version(
    case: str, other: str
) -> None:
    new = _record(
        "new", _notice(NEW, f"本办法自2025年3月1日起施行，《甲办法》（{other}）同时废止。")
    )
    (relation,) = _repeals(new)
    assert relation.target_identity is TargetIdentity.DISTINCT_VERSION, case
    other_record = _record("other", _notice(other, "本办法自2020年5月1日起施行。", "2020年4月20日"))
    kb = _kb(new, other_record)
    assert len(kb.identities("甲办法")[0]) == 2
    assert kb.status_as_of("甲办法", date(2025, 6, 1), number=other).status is REPEALED
    assert kb.status_as_of("甲办法", date(2025, 6, 1), number=NEW).status in NOT_REPEALED
    assert kb.status_as_of("甲办法", date(2025, 6, 1)).status is TemporalStatus.UNKNOWN


def test_a_same_titled_document_of_another_region_is_not_merged_or_repealed() -> None:
    def notice(issuer: str, number: str, body: str, signed: str) -> str:
        return (
            f"{issuer}关于印发《丙办法》的通知\n{number}\n各有关单位：\n"
            f"现将《丙办法》印发给你们。{body}\n{issuer}\n{signed}"
        )

    sichuan = _record(
        "sc",
        notice(
            "四川省财政厅",
            "川财规〔2025〕2号",
            "本办法自2025年3月1日起施行，原《丙办法》（川财规[2020]1号）同时废止。",
            "2025年2月10日",
        ),
        title="丙办法",
    )
    chongqing = _record(
        "cq",
        notice(
            "重庆市财政局", "渝财规〔2020〕1号", "本办法自2020年5月1日起施行。", "2020年4月20日"
        ),
        title="丙办法",
    )
    old_sichuan = _record(
        "sc-old",
        notice(
            "四川省财政厅",
            "川财规〔２０２０〕１号",
            "本办法自2020年5月1日起施行。",
            "2020年4月20日",
        ),
        title="丙办法",
    )
    kb = _kb(sichuan, chongqing, old_sichuan)
    assert len(kb.identities("丙办法")[0]) == 3
    assert (
        kb.status_as_of("丙办法", date(2025, 6, 1), number="渝财规〔2020〕1号").status
        is not REPEALED
    )
    assert kb.status_as_of("丙办法", date(2025, 6, 1), jurisdiction="重庆").status is not REPEALED
    assert (
        kb.status_as_of("丙办法", date(2025, 6, 1), number="川财规〔2020〕1号").status is REPEALED
    )


# ------------------------------------ 6, 7, 8: de-duplication after identity
def test_a_self_reference_first_does_not_hide_the_repeal_of_the_old_number() -> None:
    new = _record(
        "new",
        _notice(
            NEW,
            f"《甲办法》（{NEW}）自2030年3月1日起废止。本办法自2025年3月1日起施行，"
            f"《甲办法》（{OLD}）同时废止。",
        ),
    )
    (relation,) = _repeals(new)
    assert relation.target_number == OLD
    assert relation.target_identity is TargetIdentity.DISTINCT_VERSION
    kb = _kb(new, _old())
    assert kb.status_as_of("甲办法", date(2025, 6, 1), number=OLD).status is REPEALED
    assert kb.status_as_of("甲办法", date(2025, 6, 1), number=NEW).status in NOT_REPEALED


def test_several_versions_repealed_in_one_document_are_all_kept() -> None:
    new = _record(
        "new",
        _notice(
            NEW,
            f"本办法自2025年3月1日起施行。《甲办法》（{OLDER}）同时废止；《甲办法》（{OLD}）同时废止。",
        ),
    )
    assert [r.target_number for r in _repeals(new)] == [OLDER, OLD]
    kb = _kb(new, _old(), _old(OLDER, "older"))
    for number in (OLD, OLDER):
        assert kb.status_as_of("甲办法", date(2025, 6, 1), number=number).status is REPEALED
    assert kb.status_as_of("甲办法", date(2025, 6, 1), number=NEW).status in NOT_REPEALED


def test_a_repeated_repeal_is_one_relation_with_all_its_evidence() -> None:
    text = _notice(
        NEW,
        f"本办法自2025年3月1日起施行，《甲办法》（{OLD}）同时废止。"
        f"请注意，《甲办法》（甲规〔２０２０〕１号）同时废止。",
    )
    new = _record("new", text)
    (relation,) = _repeals(new)
    assert relation.target_number == OLD
    assert len(relation.corroborating) == 1
    assert relation.corroborating[0].quote != relation.evidence.quote
    assert "corroborating" in relation.as_dict()
    assert _kb(new, _old()).status_as_of("甲办法", date(2025, 6, 1), number=OLD).status is REPEALED
    # The repeated statement's transition clause is kept on the one relation.
    repeated = _record(
        "repeated",
        _notice(
            NEW,
            f"本办法自2025年3月1日起施行，《甲办法》（{OLD}）同时废止。"
            f"《甲办法》（甲规[2020]1号）同时废止。此前已批准的项目仍按原规定执行。",
        ),
    )
    (merged,) = _repeals(repeated)
    assert len(merged.corroborating) == 1 and merged.transition
    assert all(clause.document_id == "repeated" for clause in merged.transition)
    # Different articles of the same version are different relations.
    parts = _record(
        "parts",
        _notice(
            NEW,
            f"本办法自2025年3月1日起施行，《甲办法》（{OLD}）第三条同时废止；"
            f"《甲办法》（{OLD}）第五条同时废止。",
        ),
    )
    assert [r.parts for r in _repeals(parts)] == ["第三条", "第五条"]
    assert all(not r.corroborating for r in _repeals(parts))


def test_a_single_statement_serialises_as_before() -> None:
    new = _record("new", _notice(NEW, f"本办法自2025年3月1日起施行，《甲办法》（{OLD}）同时废止。"))
    (relation,) = _repeals(new)
    assert relation.corroborating == () and "corroborating" not in relation.as_dict()


# --------------------------------------------- 9: a missing number, several versions
def test_a_missing_number_with_several_candidate_versions_stays_unresolved() -> None:
    new = _record("new", _notice(NEW, "本办法自2025年3月1日起施行，原《甲办法》同时废止。"))
    (relation,) = _repeals(new)
    assert relation.target_number is None
    assert relation.target_identity is TargetIdentity.UNRESOLVED
    kb = _kb(new, _old(), _old(OLDER, "older"))
    for number in (OLD, OLDER):
        status = kb.status_as_of("甲办法", date(2025, 6, 1), number=number)
        assert status.status is TemporalStatus.REPEAL_UNRESOLVED
    assert kb.status_as_of("甲办法", date(2025, 6, 1), number=NEW).status in NOT_REPEALED
    # An unnumbered document repealing a numbered version: cannot tell them apart either.
    unnumbered = _record(
        "u", _notice(None, f"本办法自2025年3月1日起施行，原《甲办法》（{OLD}）同时废止。")
    )
    assert _repeals(unnumbered)[0].target_identity is TargetIdentity.UNRESOLVED


# ------------------------------- 10: partial, conditional and transition clauses
def test_partial_conditional_and_transition_repeals_stay_conservative() -> None:
    partial = _record(
        "part", _notice(NEW, f"本办法自2025年3月1日起施行，《甲办法》（{OLD}）第五条同时废止。")
    )
    conditional = _record(
        "cond",
        _notice(NEW, f"本办法自2025年3月1日起施行，经省政府批准后，《甲办法》（{OLD}）废止。"),
    )
    transition = _record(
        "trans",
        _notice(
            NEW,
            f"本办法自2025年3月1日起施行，《甲办法》（{OLD}）同时废止。"
            "此前已批准的项目仍按原规定执行。",
        ),
    )
    assert _repeals(partial)[0].parts == "第五条"
    assert _repeals(conditional)[0].condition
    assert _repeals(transition)[0].transition
    for record in (partial, conditional):
        status = _kb(record, _old()).status_as_of("甲办法", date(2025, 6, 1), number=OLD)
        assert status.status is not REPEALED, record.document_id
    # A whole repeal with a transition clause still repeals, and says so.
    status = _kb(transition, _old()).status_as_of("甲办法", date(2025, 6, 1), number=OLD)
    assert status.status is REPEALED


# ----------------------------------------- 11: before, on and after the date
@pytest.mark.parametrize(
    ("question", "repealed"),
    [
        ("截至2025年2月28日，该办法是否有效？", False),
        ("截至2025年3月1日，该办法是否有效？", True),
        ("截至2025年6月1日，该办法是否有效？", True),
    ],
)
@pytest.mark.parametrize("cited", [OLD, "甲规[2020]1号", "甲规〔２０２０〕１号"])
def test_status_before_on_and_after_the_repeal_date(
    question: str, repealed: bool, cited: str
) -> None:
    new = _record(
        "new", _notice(NEW, f"本办法自2025年3月1日起施行，《甲办法》（{cited}）同时废止。")
    )
    kb = _kb(new, _old())
    as_of = parse_as_of(question)
    assert as_of.exact is not None
    for number in (OLD, "甲规〔２０２０〕１号"):
        status = kb.status_as_of("甲办法", as_of.exact, number=number)
        assert (status.status is REPEALED) is repealed, (question, number, status)
