from __future__ import annotations

import pytest

from app.rag.revision_conflict import revised_fact
from app.retrieval.models import RetrievalHit

TITLE = "甲市老旧渔船更新补助办法"
AMOUNT = "每艘补助标准由5万元调整为8万元"
DEADLINE = "申请截止日期延长至2024年9月30日"


@pytest.mark.parametrize(
    ("suffix", "body", "veto"),
    [
        ("每艘补助金额是多少", f"《{TITLE}》{AMOUNT}", True),
        ("每艘补助标准是多少", f"现将{TITLE}的{AMOUNT}", True),
        ("申请截止日期是哪天", f"《{TITLE}》{DEADLINE}", True),
        ("申请截止日期是哪天", f"《{TITLE}》{AMOUNT}", False),
        ("每艘补助金额是多少", f"《{TITLE}》{DEADLINE}", False),
        ("每艘补助金额是多少", f"《乙市办法》{AMOUNT}", False),
        ("每艘补助金额是多少", f"依据《{TITLE}》{AMOUNT}", False),
        ("每艘补助金额是多少", f"《{TITLE}》规定《乙市办法》{AMOUNT}", False),
        ("每艘补助金额是多少", f"《{TITLE}》每艘补助标准未调整为8万元", False),
        ("每艘补助金额是多少", f"《{TITLE}》{AMOUNT}，其他要求不变", True),
        ("从什么时候开始适用", f"《{TITLE}》延期至2024年7月1日起执行。", True),
        ("申请什么时候开始", f"《{TITLE}》延期至2024年7月1日起执行。", False),
        ("哪天启用", "《乙市办法》延期至2024年7月1日起执行。", False),
    ],
)
@pytest.mark.parametrize("reverse", [False, True])
def test_require_direct_change_of_requested_fact(suffix, body, veto, reverse):
    # Include the actual price and deadline the original parameterized
    # assertions compare. A commencement-only hit must not own those facts.
    timing = RetrievalHit("c", "d", "本办法自2024年1月1日起执行。", TITLE, "", 1.0)
    fact = RetrievalHit(
        "t",
        "d",
        "每艘补助标准为5万元。申请截止日期为2024年3月31日。" + timing.content,
        TITLE,
        "",
        1.0,
    )
    change = RetrievalHit("n", "u", body, "调整通知", "", 1.0)
    query = f"《{TITLE}》{suffix}？"
    assert not revised_fact(query, [fact], [fact])
    assert revised_fact(query, [fact], [change, fact] if reverse else [fact, change]) is veto
    terms = RetrievalHit(
        "t", "d", "每艘补助标准为5万元。申请截止日期为2024年3月31日。", TITLE, "", 1.0
    )
    pool = [terms, timing] if reverse else [timing, terms]
    context = [change, *pool] if reverse else [*pool, change]
    assert revised_fact(query, pool, context) is veto
    if "补助" in suffix or "截止" in suffix:
        assert not revised_fact(query, [timing], context)


@pytest.mark.parametrize(
    "when,body,expected",
    [
        ("2022-01-01", "补助标准由3万元调整为5万元。", False),
        ("2022-01-01", "补助标准调整为8万元。", False),
        ("2024-01-01", "补助标准调整为8万元的说法不属实。", False),
        ("2024-01-01", "补助标准拟调整为8万元。", False),
        ("2024-01-01", "补助标准调整为5万元。", False),
        ("2024-01-01", "第三条补助标准改为50000元。", False),
        ("2024-01-01", "第三条补助标准改为8万元。", True),
        ("2024-01-01", "申请截止日期延至2024年9月30日。", False),
        ("2024-01-01", "第三条补助标准改为另行通知。", True),
        ("2024-01-01", "第三条培训经费调整至8万元。", False),
    ],
)
def test_compare_published_facts(when, body, expected):
    fact = RetrievalHit(
        "c", "d", "每艘补助标准为5万元。", TITLE, "", 1.0, metadata={"publish_date": "2023-12-01"}
    )
    notice = RetrievalHit(
        "n", "u", f"《{TITLE}》{body}", "新通知", "", 1.0, metadata={"publish_date": when}
    )
    assert revised_fact(TITLE + "每艘补助标准是多少？", [fact], [fact, notice]) is expected


@pytest.mark.parametrize(
    "body,update",
    [
        ("补助标准5万元，培训经费8万元。", "第三条补助标准调整为8万元。"),
        (
            "申请截止日期2024年3月31日，培训于2024年9月30日举行。",
            "申请截止日期延长至2024年9月30日。",
        ),
    ],
)
def test_other_values_in_source_cannot_justify_the_old_answer(body, update):
    fact = RetrievalHit("c", "d", body, TITLE, "", 1.0)
    notice = RetrievalHit("n", "u", f"《{TITLE}》{update}", "新通知", "", 1.0)
    assert revised_fact(
        TITLE + ("申请截止日期是哪天" if "截止" in update else "补助金额是多少"), [fact], [notice]
    )


@pytest.mark.parametrize(
    "update,expected",
    [
        ("申请截止时间，经研究决定，延长至2024年9月30日。", True),
        ("申报期限为2024年3月31日，后延长至2024年9月30日。", True),
        ("申请截止日，调整到2024年9月30日，这一消息不属实。", False),
        ("申请截止日不变，培训时间延长至2024年9月30日。", False),
        ("申请截止日期为2024年3月31日，培训延期到2024年9月30日。", False),
        ("申请截止时间，培训安排，延长至2024年9月30日。", False),
        ("申请截止日期为2024年3月31日，交付日期延长至2024年9月30日。", False),
        ("申请截止时间，交付日期，延长至2024年9月30日。", False),
        ("申请截止日期，拟延至2024年9月30日。", False),
        ("申请截止日期由3月调整至9月，补助提高的消息不属实。", True),
        ("申请截止日期，延长至2024年9月30日，其他要求不变。", True),
        ("申请截止日期，《乙市办法》延长至2024年9月30日。", False),
    ],
)
def test_deadline_scope_across_clauses(update, expected):
    fact = RetrievalHit("c", "d", "申请截止日期为2024年3月31日。", TITLE, "", 1.0)
    notice = RetrievalHit("n", "u", f"《{TITLE}》{update}", "新通知", "", 1.0)
    assert revised_fact(TITLE + "申请截止日期是哪天", [fact], [notice]) is expected


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize(
    "meta,expected",
    [
        ({"chunk_index": 4}, True),
        ({"chunk_index": 3}, False),
        ({"chunk_index": 5}, False),
        ({"chunk_index": 4, "document_version": "2"}, False),
        ({"chunk_index": 4, "attachment_id": 1}, False),
        ({"chunk_index": True}, False),
        ({}, False),
    ],
)
def test_projection_only_across_adjacent_source_parts(reverse, meta, expected):
    source = RetrievalHit("c", "d", "第三条每艘补助标准5万元。", TITLE, "", 1.0)
    heading = RetrievalHit(
        "h",
        "u",
        f"对《{TITLE}》修改如下：",
        "通知",
        "",
        1.0,
        metadata={"chunk_index": 3, "document_version": "1"},
    )
    terms = RetrievalHit(
        "n",
        "u",
        "第三条中的“5万元”修改为“8万元”。",
        "通知",
        "",
        1.0,
        metadata={"document_version": "1", **meta},
    )
    context = [heading, terms] if not reverse else [terms, heading]
    assert revised_fact(TITLE + "补助金额是多少", [source], context) is expected


@pytest.mark.parametrize(
    "body,veto",
    [
        ("本次建议调整为8万元。", False),
        ("每人补助标准改为8万元。", False),
        ("每艘补助标准仍为50000元。", False),
        ("第三条中‘5万元’修改为‘8万元’。", True),
        ("第五条中‘5万元’修改为‘8万元’。", False),
        ("第三条中‘2万元’修改为‘8万元’。", False),
        ("《乙市办法》补助标准改为8万元。", False),
        ("《乙市办法》已修改。补助标准改为8万元。", False),
        ("每艘补助标准调整为8万元的说法不属实。每艘补助标准应为6万元。", True),
        ("每艘补助标准由5万元调整为8万元，其他事项没有调整。", True),
        ("每艘补助标准，现提高至8万元。", True),
        ("每艘补助标准，现提高至8万元，系误传。", False),
        ("每艘补助标准提高至8万元，培训安排的消息系误传。", True),
        ("经征求意见，调整每艘补助标准为8万元。", True),
        ("将申请截止日期调整为2024年9月30日，补助标准不变。", False),
    ],
)
def test_document_scope_and_replacement_binding(body, veto):
    original = RetrievalHit("c", "d", "第三条每艘补助标准5万元。", TITLE, "", 1.0)
    notice = RetrievalHit("n", "u", body, f"关于修改《{TITLE}》的决定", "", 1.0)
    assert revised_fact(TITLE + "每艘补助标准是多少", [original], [notice]) is veto


@pytest.mark.parametrize("title", [TITLE, TITLE + "（试行）"])
@pytest.mark.parametrize(
    "update,veto",
    [
        ("延长补助申请截止日期至2024年8月31日。", False),
        ("调整补助申请条件。", False),
        ("第三条培训经费由5万元改为8万元。", False),
        ("补助资金标准调整为8万元。", True),
        ("补助标准将另行公布。", True),
        ("每艘补助由5万元调整为6万元。", True),
        ("补助总额调整为100万元。", False),
    ],
)
def test_fact_kind_survives_policy_title_modifiers(title, update, veto):
    original = RetrievalHit("c", "d", "第三条每艘补助标准5万元。", title, "", 1.0)
    notice = RetrievalHit("n", "u", f"《{title}》{update}", "情况说明", "", 1.0)
    assert revised_fact(title + "每艘补助标准是多少", [original], [notice]) is veto


@pytest.mark.parametrize(
    ("name", "target", "expected"),
    [
        (TITLE[2:], TITLE, True),
        ("《" + TITLE[2:] + "》", TITLE, True),
        (TITLE[2:], "乙市" + TITLE[2:], False),
        ("乙市" + TITLE[2:], TITLE, False),
        ("乙市的" + TITLE[2:], TITLE, False),
        ("《乙市" + TITLE[2:] + "》", TITLE, False),
        ("补助办法", TITLE, False),
    ],
)
@pytest.mark.parametrize(
    ("question", "original", "change"),
    [
        ("每艘补助金额是多少", "每艘补助标准5万元。", AMOUNT),
        ("申请截止日期是哪天", "申请截止日期为2024年3月31日。", DEADLINE),
        ("什么时候开始适用", "本办法自2024年1月1日起执行。", "延期至2024年7月1日起执行。"),
    ],
)
def test_local_name_never_transfers_an_amendment(
    name, target, expected, question, original, change
):
    source = RetrievalHit("c", "d", original, TITLE, "", 1.0)
    notice = RetrievalHit("n", "u", f"《{target}》{change}", "调整通知", "", 1.0)
    for prefix in ("", "2024年以前发布的", "2024以前发布的，"):
        query = f"{prefix}{name}中，{question}？"
        assert revised_fact(query, [source], [notice, source]) is expected


@pytest.mark.parametrize(
    "title,statement,veto",
    [
        (TITLE, "每户补助标准原为5万元。现调整为8万元。", False),
        (TITLE, "每艘补助标准为5万元。现为8万元。", True),
        (TITLE, "每艘补助标准为5万元。交通补助标准调整为8万元。", False),
        (TITLE, "培训补助标准原为5万元；现为8万元。", False),
        ("甲市船员培训补助办法", "培训补助标准原为5万元；现为8万元。", True),
        (TITLE, "每艘补助标准由5万元提高到8万元并购买保险。", True),
        (TITLE, "现按每艘8万元发放补助。", True),
        (TITLE, "每艘补助标准不变，培训经费原为5万元；现提高至8万元。", False),
        (TITLE, "每艘补助标准原为5万元；《乙市办法》现为8万元。", False),
        (TITLE, "每艘补助标准不变，培训安排，现调整为8万元。", False),
        (TITLE, "每艘补助标准由5万元调整到8万元并维持申报条件不变。", True),
    ],
)
def test_implicit_predicate_preserves_subject_and_unit(title, statement, veto):
    source = RetrievalHit("c", "d", "第三条每艘补助标准为5万元。", title, "", 1.0)
    notice = RetrievalHit("n", "u", f"《{title}》{statement}", "情况说明", "", 1.0)
    assert revised_fact(title + "每艘补助金额是多少", [source], [notice]) is veto


@pytest.mark.parametrize(
    "statement,veto",
    [
        ("受理申请截至2024年9月30日。", True),
        ("申请日期截至2024年9月30日。", True),
        ("截至2024年9月30日，申请已受理。", False),
        ("申请截止时间为2024年3月31日；现为2024年9月30日。", True),
        ("申请截止时间不变。项目施工截止日期现为2024年9月30日。", False),
    ],
)
def test_statistics_and_process_dates_are_not_application_deadlines(statement, veto):
    source = RetrievalHit("c", "d", "申请截止日期为2024年3月31日。", TITLE, "", 1.0)
    notice = RetrievalHit("n", "u", f"《{TITLE}》{statement}", "情况说明", "", 1.0)
    assert revised_fact(TITLE + "申请截止日是哪天", [source], [notice]) is veto


_CORRECTION = "第十条中的“2024年1月1日”更正为“2024年7月1日”"


@pytest.mark.parametrize(
    "notice_title,body,veto",
    [
        ("更正公告", f"《{TITLE}》{_CORRECTION}。", True),
        ("更正公告", f"现将《{TITLE}》{_CORRECTION}。", True),
        ("情况说明", f"《{TITLE}》{_CORRECTION}，其他条款不变。", True),
        (f"关于更正《{TITLE}》的公告", _CORRECTION + "。", True),
        ("更正公告", f"《{TITLE}》第十条中“2024-01-01”修改为“2024-09-01”。", True),
        ("更正公告", f"《乙市渔船更新办法》{_CORRECTION}。", False),
        ("更正公告", f"《{TITLE}》第九条中的“2024年1月1日”更正为“2024年7月1日”。", False),
        ("更正公告", f"《{TITLE}》第十条中的“2024年2月1日”更正为“2024年7月1日”。", False),
        ("更正公告", f"《{TITLE}》第十条中的“2024年1月1日”更正为“2024年1月1日”。", False),
        ("更正公告", f"《{TITLE}》第十条申请截止日由2024年1月1日更正为2024年7月1日。", False),
        ("情况说明", f"拟将《{TITLE}》{_CORRECTION}。", False),
        ("情况说明", f"《{TITLE}》{_CORRECTION}的说法不实。", False),
        ("情况说明", f"《{TITLE}》{_CORRECTION}，这一消息不实。", False),
    ],
)
def test_commencement_substitution_requires_original_anchor(notice_title, body, veto):
    source = RetrievalHit(
        "c",
        "d",
        "第九条 申请日期为2024年1月1日。第十条 本办法自2024年1月1日起施行。",
        TITLE,
        "",
        1.0,
    )
    notice = RetrievalHit("n", "u", body, notice_title, "", 1.0)
    assert revised_fact(TITLE + "哪天启用", [source], [notice]) is veto


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize(
    "denial",
    [
        f"《{TITLE}》施行日期调整为2024年7月1日的说法不属实。",
        f"《{TITLE}》实施日期将延期至2024年7月1日，以上消息系误传。",
        f"关于将《{TITLE}》生效日期调整为2024年7月1日的申请未获批准。",
        f"决定不调整《{TITLE}》施行日期。",
    ],
)
def test_disputed_one_change_cannot_reinstate_an_older_date(denial, reverse):
    source = RetrievalHit("c", "d", "第十条 本办法自2024年1月1日起施行。", TITLE, "", 1.0)
    retracted = RetrievalHit("n", "u", denial, "情况说明", "", 1.0)
    q = TITLE + "哪天启用"
    assert not revised_fact(q, [source], [retracted, source])
    for statement in (_CORRECTION, "施行日期变更为2024年9月1日"):
        notice = RetrievalHit("x", "y", f"《{TITLE}》{statement}。", "通知", "", 1.0)
        pool = [notice, retracted] if reverse else [retracted, notice]
        assert revised_fact(q, [source], pool)
        both = RetrievalHit("m", "u", denial + notice.content, "情况说明", "", 1.0)
        assert revised_fact(q, [source], [both])


_IDENT = "云人社〔2021〕36号"
_RENT = "云岚市创业场租补贴办法"
_COST = "每户创业场租补贴标准由3600元调整为9600元"
_END = "申请截止日期由2024年3月31日延长至2024年9月1日"


@pytest.mark.parametrize(
    "text,amount,deadline",
    [
        (f"{_IDENT}{_COST}。", True, False),
        (f"（云人社【２０２１】３６号）{_END}。", False, True),
        (f"云人社[2021]36号{_COST}，{_END}。", True, True),
        (f"现将{_IDENT}第三条中“3600元”更正为“9600元”。", True, False),
        (f"{_IDENT}第五条中的“2024年3月31日”调整为“2024年9月1日”。", False, True),
        (f"{_IDENT}第九条中的“3600元”改为“9600元”。", False, False),
        (f"{_IDENT}申请期限不变，{_COST}。", True, False),
        (f"{_IDENT}{_COST}的说法不属实。", False, False),
        (f"建议将（{_IDENT}）{_END}。", False, False),
        (f"依据{_IDENT}，另将{_COST}。", False, False),
        (f"参照《{_RENT}》（{_IDENT}）另行制定本须知，{_COST}。", False, False),
        (f"根据（{_IDENT}）另行制定其他办法，{_END}。", False, False),
        (f"《金梧市创业场租补贴办法》（{_IDENT}）{_COST}。", False, False),
        (f"《{_RENT}》（金人社〔2021〕36号）{_COST}。", False, False),
        (f"金人社〔2021〕36号{_COST}，{_END}。", False, False),
        (f"东云人社〔2021〕36号{_COST}。", False, False),
        (f"云人社〔2022〕36号{_END}。", False, False),
        (f"云人社〔2021〕136号{_COST}。", False, False),
        (f"云人社〔2021〕3 6号{_COST}。", False, False),
        (f"{_IDENT}{_COST}，金人社〔2021〕36号{_END}。", True, False),
        (f"金人社〔2021〕36号{_COST}，{_IDENT}{_END}。", False, True),
    ],
)
@pytest.mark.parametrize("issued", ["2025-01-01", None])
def test_number_only_amendments_compare_full_identity_and_field(text, amount, deadline, issued):
    source = RetrievalHit(
        "c",
        "a",
        "第三条 每户创业场租补贴标准为3600元。第五条 申请截止日期为2024年3月31日。",
        _RENT,
        "",
        1.0,
        metadata={"document_number": _IDENT, "publish_date": "2021-01-01"},
    )
    notice = RetrievalHit("n", "b", text, "修订通知", "", 1.0, metadata={"publish_date": issued})
    assert revised_fact(_RENT + "每户创业场租补贴标准是多少", [source], [notice]) is amount
    assert revised_fact(_RENT + "申请截止日期是哪天", [source], [notice]) is deadline
    # A reference within a notice is never the original source.
    assert not revised_fact(_RENT + "每户创业场租补贴标准是多少", [notice], [notice])


@pytest.mark.parametrize(
    "metadata,when,expected",
    [
        ({"document_number": _IDENT}, "2025-01-01", True),
        ({"document_number": "云人社【２０２１】３６号"}, None, True),
        ({"document_number": _IDENT, "publish_date": "2022-05-10"}, "2020-01-01", False),
        ({"document_number": _IDENT, "publish_date": "2022-05-10"}, None, True),
        ({"document_number": "云人社〔2022〕36号"}, None, False),
        ({"document_number": "金人社〔2021〕36号"}, "2025-01-01", False),
        ({}, None, False),
    ],
)
def test_revision_heading_needs_verified_number_and_respects_publication(metadata, when, expected):
    source = RetrievalHit(
        "c", "a", "每户创业场租补贴标准为3600元。", _RENT, "", 1.0, metadata=metadata
    )
    notice = RetrievalHit(
        "n",
        "b",
        _COST + "。",
        f"关于修订（{_IDENT}）的通知",
        "",
        1.0,
        metadata={"publish_date": when},
    )
    assert revised_fact(_RENT + "每户创业场租补贴标准是多少", [source], [notice]) is expected


@pytest.mark.parametrize(
    "heading",
    [
        _RENT,
        f"《{_RENT}》（{_IDENT}）",
        f"{_RENT}(云人社【２０２１】３６号)",
        f"{_IDENT} 《{_RENT}》",
    ],
)
@pytest.mark.parametrize("reference", [_IDENT, f"《{_RENT}》"])
@pytest.mark.parametrize(
    "question", [_RENT, _IDENT, f"文件（{_IDENT}）", f"2024年以前发布的{_IDENT}"]
)
def test_issued_policy_identity_does_not_depend_on_display_format(heading, reference, question):
    fact = RetrievalHit(
        "c",
        "a",
        "每户创业场租补贴标准为3600元。申请截止日期为2024年3月31日。",
        heading,
        "",
        1.0,
        metadata={"document_number": _IDENT},
    )
    for change, field, other in [
        (_COST, "每户创业场租补贴标准是多少", "申请什么时候截止"),
        (_END, "申请什么时候截止", "每户创业场租补贴标准是多少"),
    ]:
        notice = RetrievalHit("n", "b", reference + change + "。", "调整通知", "", 1.0)
        assert revised_fact(question + field, [fact], [fact, notice])
        assert not revised_fact(question + other, [fact], [fact, notice])
        assert not revised_fact(question + "调整前" + field, [fact], [notice])
    assert fact.title == heading


@pytest.mark.parametrize(
    "query",
    [
        "金人社〔2021〕36号",
        "东云人社〔2021〕36号",
        "云人社〔2021〕3 6号",
        "云人社〔2022〕36号",
        f"《别市办法》（{_IDENT}）",
        f"依据{_IDENT}制定的其他办法",
        f"{_IDENT}和金人社〔2021〕36号",
    ],
)
def test_number_alone_never_binds_a_different_subject(query):
    fact = RetrievalHit(
        "c",
        "a",
        "每户创业场租补贴标准为3600元。",
        _RENT,
        "",
        1.0,
        metadata={"document_number": _IDENT},
    )
    notice = RetrievalHit("n", "b", _IDENT + _COST, "调整通知", "", 1.0)
    assert not revised_fact(query + "每户创业场租补贴标准是多少", [fact], [notice])


def test_numbered_direct_sources_are_subsets_and_do_not_choose_a_display_variant():
    from app.rag.revision_conflict import direct_sources

    original = RetrievalHit(
        "a",
        "x",
        "每户创业场租补贴标准为3600元。",
        f"《{_RENT}》（{_IDENT}）",
        "",
        1.0,
        metadata={"document_number": _IDENT},
    )
    other = RetrievalHit(
        "b",
        "y",
        "每户创业场租补贴标准为5000元。",
        _RENT,
        "",
        1.0,
        metadata={"document_number": "云人社〔2022〕36号"},
    )
    notice = RetrievalHit("n", "u", _IDENT + _COST, "公告", "", 1.0)
    pool = (original, other, notice)
    field = "每户创业场租补贴标准是多少"
    assert direct_sources(_IDENT + field, pool) == (original,)
    assert direct_sources("文件（云人社【２０２１】３６号）" + field, pool) == (original,)
    assert direct_sources(_IDENT + field, (notice,)) == ()
    assert direct_sources(_RENT + field, pool) == pool
    assert direct_sources(_RENT + field, (original, notice)) == (original,)
    assert direct_sources(_IDENT + "涉及哪些文件", pool) == pool
    assert direct_sources("依据" + _IDENT + "制定的其他办法" + field, pool) == pool


@pytest.mark.parametrize(
    "frame,bind",
    [
        ("请问，{}", True),
        ("请问：文件（{}）", True),
        ("请问, 2024年以前发布的{}", True),
        ("请问，根据文件（{}），", True),
        ("依据{}第三条，", True),
        ("依据{}第三条规定的其他办法", False),
        ("依据{}第三条，另行制定的创业办法", False),
        ("{}的第三条规定的《乙市办法》", False),
        ("{}文件中规定的", True),
        ("{}文件规定的", True),
        ("{}文件规定的所引用文件的", False),
        ("{}文件中规定的与其他机关比较的", False),
        ("{}文件中规定的其他办法", False),
        ("{}文件规定的配套实施细则", False),
        ("根据（{}）规定，", True),
        ("依照{}，", True),
        ("按照{}的规定，", True),
        ("2024年之前发布的文件({})", True),
        ("请问，依据{}制定的其他办法", False),
        ("根据{}，另行制定的创业办法", False),
        ("请问，{}配套实施细则", False),
        ("请问，{}与金人社〔2021〕36号", False),
        ("依据{}，《另一办法》", False),
        ("请问，文件（{}]", False),
        ("关于{}的情况说明", False),
        ("请问，东{}", False),
    ],
)
def test_document_subject_frames_keep_authority_and_reference_roles(frame, bind):
    from app.rag.revision_conflict import direct_sources

    fact = RetrievalHit(
        "c",
        "a",
        "每户创业场租补贴标准为3600元。",
        _RENT,
        "",
        1.0,
        metadata={"document_number": _IDENT},
    )
    change = RetrievalHit("n", "b", _IDENT + _COST, "修订通知", "", 1.0)
    pool = (fact, change)
    q = frame.format(_IDENT) + "每户创业场租补贴标准是多少"
    assert revised_fact(q, [fact], pool) is bind
    if bind:
        assert direct_sources(q, pool) == (fact,)


_CITY = "兰溪市"
_LOCAL = "育苗大棚改造补贴办法"
_LOCAL_DOC = "兰农规〔2022〕8号"
_OTHER_DOC = "河农规〔2022〕8号"
_LOCAL_FIELD = "每户育苗大棚改造补贴标准是多少"
_LOCAL_CHANGE = "每户育苗大棚改造补贴标准由4800元调整为7800元。"
_LOCAL_BODY = "每户育苗大棚改造补贴标准为4800元。申请截止日期为2024年3月31日。"


@pytest.mark.parametrize(
    "prefix,expected",
    [
        (f"《{_CITY}{_LOCAL}》", True),
        (f"《{_CITY}{_LOCAL}》（{_LOCAL_DOC}）", True),
        (f"《{_CITY}{_LOCAL}》（{_OTHER_DOC}）", False),
        (f"《河塘市{_LOCAL}》（{_LOCAL_DOC}）", False),
        (f"《河塘市{_LOCAL}》", False),
        (f"《{_LOCAL}》", True),
        (f"{_CITY}{_LOCAL}", True),
        (f"河塘市{_LOCAL}", False),
        (f"东{_CITY}{_LOCAL}", False),
        (f"根据《{_CITY}{_LOCAL}》", False),
        (f"依据{_CITY}{_LOCAL}", False),
        (f"拟对《{_CITY}{_LOCAL}》", False),
        (f"现将{_CITY}{_LOCAL}", True),
        (f"《{_CITY} {_LOCAL}》", True),
        (f"本市{_LOCAL}", True),
        (f"经研究决定将{_CITY}{_LOCAL}", True),
        (f"经研究决定将河塘市{_LOCAL}", False),
        (f"依据{_CITY} {_LOCAL}", False),
        (f"《{_CITY}{_LOCAL}实施细则》", False),
    ],
)
def test_city_in_a_notice_is_part_of_the_instrument_identity(prefix, expected):
    fact = RetrievalHit(
        "a",
        "a",
        _LOCAL_BODY,
        _LOCAL,
        "",
        1.0,
        metadata={"city": _CITY, "document_number": _LOCAL_DOC},
    )
    for field, amendment in [(_LOCAL_FIELD, _LOCAL_CHANGE), ("申请什么时候截止", _END)]:
        notice = RetrievalHit("b", "b", prefix + amendment, "调整通知", "", 1.0)
        for subject in (_CITY + _LOCAL, f"《{_LOCAL}》", _LOCAL_DOC):
            assert revised_fact(subject + field, [fact], [fact, notice]) is expected


@pytest.mark.parametrize(
    "name,veto",
    [
        (f"《{_LOCAL}》（{_OTHER_DOC}）", True),
        (f"{_LOCAL}（{_OTHER_DOC}）", True),
        (f"{_OTHER_DOC} 《{_LOCAL}》", True),
        (f"《{_LOCAL}》（兰农规【２０２２】８号）", False),
        (f"《{_LOCAL}》", False),
    ],
)
def test_conflicting_heading_cannot_become_direct_evidence(name, veto):
    fact = RetrievalHit(
        "a", "a", _LOCAL_BODY, name, "", 1.0, metadata={"document_number": _LOCAL_DOC}
    )
    for subject in (_LOCAL, f"《{_LOCAL}》", _LOCAL_DOC):
        assert revised_fact(subject + _LOCAL_FIELD, [fact], [fact]) is veto


@pytest.mark.parametrize(
    "body,located",
    [
        ("第三条 每户创业场租补贴标准为3600元。", True),
        ("每户创业场租补贴标准为3600元。", False),
        ("第四条 每户创业场租补贴标准为3600元。", False),
        ("第三条之一 每户创业场租补贴标准为3600元。", False),
        ("第三条 之一 每户创业场租补贴标准为3600元。", False),
        ("参见第三条 每户创业场租补贴标准为3600元。", False),
        ("第三条 适用范围。第四条 每户创业场租补贴标准为3600元。", False),
    ],
)
def test_numbered_file_article_requires_a_single_explicit_heading(body, located):
    from app.rag.revision_conflict import direct_sources

    fact = RetrievalHit("c", "a", body, _RENT, "", 1.0, metadata={"document_number": _IDENT})
    notice = RetrievalHit("n", "b", _IDENT + _COST, "修订通知", "", 1.0)
    q = _IDENT + "文件第三条规定的每户创业场租补贴标准是多少"
    assert direct_sources(q, (fact, notice)) == ((fact,) if located else ())
    if located:
        assert revised_fact(q, [fact], [fact, notice])


@pytest.mark.parametrize(
    "frame",
    [
        "文件中规定的",
        "文件所规定的",
        "文件 第三条 规定的",
        "所规定的",
        "的规定，",
        "的规定中",
        "第三条规定的",
        "第三条中规定的",
        "的规定",
    ],
)
def test_provision_terms_never_remove_another_policy_or_field_constraints(frame):
    from app.rag.revision_conflict import provision_terms

    field = "申请什么时候截止"
    for prefix in ("依据其他办法", "经批准", ""):
        for secondary in ("配套实施细则的", "《其他办法》的", "所引用文件的"):
            q = prefix + _IDENT + frame + secondary + field
            assert provision_terms(q) == q
    q = _IDENT + frame + field
    assert provision_terms(q).split() == [_IDENT, *(["第三条"] if "第三条" in frame else []), field]
    for q in (
        frame + field,
        _IDENT + frame + "申请对象有哪些",
        _IDENT + frame + _OTHER_DOC + field,
    ):
        assert provision_terms(q) == q


@pytest.mark.parametrize(
    "field,body,supported",
    [
        ("申请什么时候截止", "申请截止日期为2024年3月31日。", True),
        ("申请什么时候截止", "培训截止日期为2024年3月31日。", False),
        ("申请什么时候截止", "申请材料另见附表。培训截止日期为2024年3月31日。", False),
        ("申请什么时候截止", "原申请截止日期2024年3月31日已取消。", False),
        ("申请什么时候截止", "申请截止日期并非2024年3月31日。", False),
        ("申请什么时候截止", "申请截止日期拟定为2024年3月31日。", False),
        ("申请什么时候截止", "申请截止日期为2024年3月31日，这一消息不属实。", False),
        ("每户创业场租补贴标准是多少", "每户创业场租补贴标准为3600元。", True),
        ("每户创业场租补贴标准是多少", "每人创业场租补贴标准为3600元。", False),
        ("每户创业场租补贴标准是多少", "创业场租补贴预算金额为3600元。", False),
        ("每户创业场租补贴标准是多少", "每户交通补贴标准为3600元。", False),
        ("每户创业场租补贴标准是多少", "每户创业场租补贴标准并非3600元。", False),
        ("每户创业场租补贴标准是多少", "每户创业场租补贴标准拟定为3600元。", False),
        ("每户创业场租补贴标准是多少", "每户创业场租补贴标准3600元已取消。", False),
    ],
)
def test_issued_direct_answer_needs_affirmative_matching_field(field, body, supported):
    from app.rag.revision_conflict import direct_sources

    fact = RetrievalHit("c", "a", body, _RENT, "", 1.0, metadata={"document_number": _IDENT})
    for frame in ("文件中规定的", "文件所载的", ""):
        assert bool(direct_sources(_IDENT + frame + field, (fact,))) is supported


@pytest.mark.parametrize(
    "frame", ["第三条，", "第三条中规定的", "第三条规定", "文件第三条规定", "的第三条中规定的"]
)
def test_detached_and_inline_articles_limit_citable_evidence(frame):
    from dataclasses import replace

    from app.rag.revision_conflict import provision_evidence

    fact = RetrievalHit(
        "c",
        "a",
        "每户创业场租补贴标准为3600元。",
        _RENT,
        "",
        1.0,
        metadata={"document_number": _IDENT},
    )
    query = "依据" + _IDENT + frame + "每户创业场租补贴标准是多少"
    located = replace(fact, content="第三条 " + fact.content)
    other = replace(fact, content="第五条 " + fact.content)
    assert provision_evidence(query, (fact, other)) == ()
    assert provision_evidence(query, (fact, located, other)) == (located,)


@pytest.mark.parametrize(
    "suffix",
    ["另行制定的创业办法每户补贴标准是多少", "《其他办法》申请什么时候截止", "其他文件有哪些"],
)
def test_detached_article_cannot_constrain_a_different_instrument(suffix):
    from app.rag.revision_conflict import provision_evidence

    hit = RetrievalHit("c", "a", "每户创业补贴标准为3600元。", "创业办法", "", 1.0)
    assert provision_evidence("依据" + _IDENT + "第三条，" + suffix, (hit,)) == (hit,)


@pytest.mark.parametrize("region", ["各地", "各市", "各省", "各县"])
@pytest.mark.parametrize("boundary", ["", "2024以前发布的", "2024年以前发布的"])
@pytest.mark.parametrize(
    "field,change",
    [
        ("从什么时候开始适用", "施行日期推迟至2026年9月1日"),
        ("每艘补助标准是多少", AMOUNT),
        ("申请截止日期是哪天", DEADLINE),
    ],
)
def test_collective_query_checks_each_local_notice(region, boundary, field, change):
    local = TITLE.removeprefix("甲市")
    fact = RetrievalHit(
        "t",
        "d",
        "每艘补助标准为5万元。申请截止日期为2024年3月31日。本办法自2024年1月1日起施行。",
        TITLE,
        "",
        1.0,
    )
    notice = RetrievalHit("n", "u", f"《{TITLE}》{change}。", "调整通知", "", 1.0)
    other = RetrievalHit("x", "v", f"《乙市{local}》{change}。", "调整通知", "", 1.0)
    query = f"{boundary}{region}{local}{field}？"
    assert not revised_fact(query, [fact], [fact, other])
    assert not revised_fact(f"乙市{local}{field}？", [fact], [fact, notice])
    assert revised_fact(query, [fact], [fact, other, notice])
