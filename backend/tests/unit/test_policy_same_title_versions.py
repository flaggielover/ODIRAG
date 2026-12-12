"""P9-02/03-R: a repeal of an earlier version with the same title is kept.

End to end, on synthetic text only: fact extraction, relation generation,
identity matching and the as-of status query. A same-titled target is the
subject itself only when the 文号 do not tell them apart; with different 文号 it
is another version and the repeal binds to the stated 文号; with a 文号 missing
on one side the repeal stays unresolved instead of being applied by guess.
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

OLD_NUMBER = "甲规〔2020〕1号"
NEW_NUMBER = "甲规〔2025〕2号"


def _notice(number: str | None, body: str, signed: str = "2025年2月10日") -> str:
    header = f"{number}\n" if number else ""
    return (
        f"某省人民政府办公厅关于印发《甲办法》的通知\n{header}各市人民政府：\n"
        f"现将《甲办法》印发给你们，请认真贯彻执行。{body}\n某省人民政府办公厅\n{signed}"
    )


NEW = _notice(NEW_NUMBER, f"本办法自2025年3月1日起施行，原《甲办法》（{OLD_NUMBER}）同时废止。")
OLD = _notice(OLD_NUMBER, "本办法自2020年5月1日起施行。", signed="2020年4月20日")


def _record(doc: str, text: str):  # type: ignore[no-untyped-def]
    return PolicyFactExtractor().extract(doc, text, title="《甲办法》", kind="normative_document")


def _kb(*records) -> PolicyKnowledgeBase:  # type: ignore[no-untyped-def]
    kb = PolicyKnowledgeBase()
    for record in records:
        kb.add(record)
    return kb


def _status(kb: PolicyKnowledgeBase, question: str, number: str | None = None):  # type: ignore[no-untyped-def]
    as_of = parse_as_of(question)
    assert as_of.exact is not None
    return kb.status_as_of("甲办法", as_of.exact, number=number)


def test_extraction_keeps_the_repeal_of_the_earlier_version() -> None:
    record = _record("new", NEW)
    assert record.value("document_number") == NEW_NUMBER
    (relation,) = record.relations
    assert relation.kind is RelationKind.REPEALS
    assert relation.target_title == "甲办法"
    assert relation.target_number == OLD_NUMBER  # bound to the stated 文号
    assert relation.target_identity is TargetIdentity.DISTINCT_VERSION
    assert relation.as_dict()["target_identity"] == "distinct_version"


@pytest.mark.parametrize("old_in_corpus", [True, False])
@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("截至2025年2月28日，该办法是否有效？", "before"),
        ("截至2025年3月1日，该办法是否有效？", "after"),
        ("在2026年1月1日该办法是否有效？", "after"),
    ],
)
def test_old_number_is_repealed_from_the_new_version_effective_date(
    old_in_corpus: bool, question: str, expected: str
) -> None:
    records = [_record("new", NEW)] + ([_record("old", OLD)] if old_in_corpus else [])
    kb = _kb(*records)
    status = _status(kb, question, number=OLD_NUMBER)
    if expected == "after":
        assert status.status is TemporalStatus.REPEALED_PER_STATEMENT
        assert any(f"《甲办法》（{NEW_NUMBER}）声明自2025-03-01起废止" in n for n in status.notes)
    else:
        assert status.status is not TemporalStatus.REPEALED_PER_STATEMENT
        assert any("晚于查询日期" in note for note in status.notes)


def test_the_new_version_is_not_repealed_by_its_own_statement() -> None:
    kb = _kb(_record("new", NEW), _record("old", OLD))
    status = _status(kb, "截至2026年1月1日，该办法是否有效？", number=NEW_NUMBER)
    assert status.status not in {
        TemporalStatus.REPEALED_PER_STATEMENT,
        TemporalStatus.REPEAL_UNRESOLVED,
    }
    # no repeal statement (every such note starts with the stating document)
    assert not any(note.startswith("《") for note in status.notes), status.notes
    # A title alone names two versions: the query must say which.
    both = kb.status_as_of("甲办法", date(2026, 1, 1))
    assert both.status is TemporalStatus.UNKNOWN
    assert any("同名文件有2个" in note for note in both.notes)


def test_a_true_self_reference_is_still_dropped() -> None:
    text = _notice(
        NEW_NUMBER,
        f"本办法自2025年3月1日起施行，有效期届满后《甲办法》（{NEW_NUMBER}）自行废止。",
    )
    record = _record("new", text)
    assert [r for r in record.relations if r.kind is RelationKind.REPEALS] == []
    status = _kb(record).status_as_of("甲办法", date(2026, 1, 1), number=NEW_NUMBER)
    assert status.status is not TemporalStatus.REPEALED_PER_STATEMENT


def test_same_title_in_another_region_is_not_repealed() -> None:
    sichuan = PolicyFactExtractor().extract(
        "sc",
        "四川省财政厅关于印发《丙办法》的通知\n川财规〔2025〕2号\n各市（州）财政局：\n"
        "现将《丙办法》印发给你们。本办法自2025年3月1日起施行，"
        "原《丙办法》（川财规〔2020〕1号）同时废止。\n四川省财政厅\n2025年2月10日",
        title="《丙办法》",
        kind="normative_document",
    )
    chongqing = PolicyFactExtractor().extract(
        "cq",
        "重庆市财政局关于印发《丙办法》的通知\n渝财规〔2020〕1号\n各区县财政局：\n"
        "现将《丙办法》印发给你们。本办法自2020年5月1日起施行。\n重庆市财政局\n2020年4月20日",
        title="《丙办法》",
        kind="normative_document",
    )
    (relation,) = sichuan.relations
    assert relation.target_number == "川财规〔2020〕1号"
    kb = _kb(sichuan, chongqing)
    for kwargs in ({"number": "渝财规〔2020〕1号"}, {"jurisdiction": "重庆"}):
        status = kb.status_as_of("丙办法", date(2026, 1, 1), **kwargs)
        assert status.status is not TemporalStatus.REPEALED_PER_STATEMENT
        assert any("未关联" in note for note in status.notes)
    old_sichuan = kb.status_as_of("丙办法", date(2026, 1, 1), number="川财规〔2020〕1号")
    assert old_sichuan.status is TemporalStatus.REPEALED_PER_STATEMENT


def test_a_missing_number_leaves_the_repeal_unresolved() -> None:
    # The repealing document's own 文号 is not in the text: the target could be it.
    unnumbered = _record(
        "new", _notice(None, f"本办法自2025年3月1日起施行，原《甲办法》（{OLD_NUMBER}）同时废止。")
    )
    (relation,) = unnumbered.relations
    assert relation.target_identity is TargetIdentity.UNRESOLVED
    status = _kb(unnumbered, _record("old", OLD)).status_as_of(
        "甲办法", date(2026, 1, 1), number=OLD_NUMBER
    )
    assert status.status is TemporalStatus.REPEAL_UNRESOLVED
    assert any("无法确认所指是否为本文件" in note for note in status.notes)


def test_an_unnumbered_former_version_with_several_candidates_is_not_guessed() -> None:
    # "原《甲办法》" without a 文号, two earlier versions in the corpus.
    new = _record("new", _notice(NEW_NUMBER, "本办法自2025年3月1日起施行，原《甲办法》同时废止。"))
    (relation,) = new.relations
    assert relation.target_number is None
    assert relation.target_identity is TargetIdentity.UNRESOLVED
    older = _record(
        "older", _notice("甲规〔2015〕3号", "本办法自2015年5月1日起施行。", signed="2015年4月20日")
    )
    kb = _kb(new, _record("old", OLD), older)
    for number in (OLD_NUMBER, "甲规〔2015〕3号"):
        status = kb.status_as_of("甲办法", date(2026, 1, 1), number=number)
        assert status.status is TemporalStatus.REPEAL_UNRESOLVED
    current = kb.status_as_of("甲办法", date(2026, 1, 1), number=NEW_NUMBER)
    assert current.status is not TemporalStatus.REPEAL_UNRESOLVED


def test_reported_partial_and_conditional_repeals_stay_conservative() -> None:
    reported = PolicyFactExtractor().extract(
        "interp",
        f"新修订的《甲办法》（{NEW_NUMBER}）已于2025年3月1日起施行，"
        f"原《甲办法》（{OLD_NUMBER}）同时废止。",
        title="《甲办法》政策解读",
        kind="interpretation",
    )
    conditional = _record(
        "cond",
        _notice(
            NEW_NUMBER,
            f"本办法自2025年3月1日起施行，经省政府批准后，原《甲办法》（{OLD_NUMBER}）废止。",
        ),
    )
    partial = _record(
        "part",
        _notice(
            NEW_NUMBER, f"本办法自2025年3月1日起施行，原《甲办法》（{OLD_NUMBER}）第五条同时废止。"
        ),
    )
    for record in (reported, conditional, partial):
        repeals = [r for r in record.relations if r.kind is RelationKind.REPEALS]
        assert repeals and all(r.target_number == OLD_NUMBER for r in repeals)
        status = _kb(record, _record("old", OLD)).status_as_of(
            "甲办法", date(2026, 1, 1), number=OLD_NUMBER
        )
        assert status.status is not TemporalStatus.REPEALED_PER_STATEMENT, record.document_id
