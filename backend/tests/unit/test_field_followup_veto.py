"""A detached field question keeps the selected pool but may lose the policy label."""

from dataclasses import replace

import pytest

from app.rag.evidence import EvidenceSufficiencyGate
from app.rag.revision_conflict import revised_fact
from app.retrieval.models import RetrievalHit

_TITLE = "兰津市生态林管护补助办法"
_NAME = f"《{_TITLE}》"
_OTHER = "兰津市低保家庭救助办法"
_FOREIGN = "河屿市生态林管护补助办法"
_LIST = "2024年以前发布的" + _NAME + "有哪些"
_FIELDS = {
    "money": (
        "每户生态林管护补助标准为3600元。",
        "每户生态林管护补助标准由3600元调整为5200元。",
        "请列出补助标准",
        "每户生态林管护补助标准是多少",
    ),
    "deadline": (
        "申请截止日期为2023年7月31日。",
        "申请截止日期由2023年7月31日延长至2024年9月1日。",
        "请列出申请截止日期",
        "申请什么时候截止",
    ),
    "start": (
        "第十条 本办法自2023年1月1日起施行。",
        "施行日期推迟至2024年9月1日。",
        "请列出施行日期",
        "什么时候开始适用",
    ),
}
_F = RetrievalHit("a", "a", "", _TITLE, "", 1.0, metadata={"source_id": 1, "city": "兰津市"})
_N = replace(_F, document_id="n", chunk_id="n", title="情况说明")
_GATE = EvidenceSufficiencyGate()


@pytest.mark.parametrize("field", _FIELDS)
@pytest.mark.parametrize("index", [2, 3])
def test_bare_field_checks_the_selected_original_in_either_position(field, index):
    old, new, *_ = _FIELDS[field]
    fact = replace(_F, content=old)
    note = replace(_N, content=_NAME + new)
    request = _FIELDS[field][index]
    for pool in ([fact, note], [note, fact]):
        assert revised_fact(request, [fact], pool)
        assert revised_fact(request, pool, pool)
        for question in (request + "？" + _LIST, _LIST + "？" + request):
            decision = _GATE.assess(question, pool)
            assert not decision.sufficient
            assert decision.reason == "conflicting_evidence"


@pytest.mark.parametrize("field,index", [("money", 2), ("money", 3), ("deadline", 2)])
def test_retractions_and_other_fields_preserve_the_answerable_controls(field, index):
    old, new, *_ = _FIELDS[field]
    fact = replace(_F, content=old)
    request = _FIELDS[field][index]
    for question in (request + "？" + _LIST, _LIST + "？" + request):
        original = _GATE.assess(question, [fact])
        assert original.sufficient
        for body in (
            _NAME + new[:-1] + "的说法不属实。",
            _NAME + _FIELDS["start"][1],
            f"《{_OTHER}》" + new,
            f"《{_FOREIGN}》" + new,
        ):
            note = replace(_N, content=body)
            for pool in ([fact, note], [note, fact]):
                decision = _GATE.assess(question, pool)
                assert decision.sufficient and decision.supported_chunk_ids == ("a",)


@pytest.mark.parametrize("field", _FIELDS)
@pytest.mark.parametrize("index", [2, 3])
def test_explicit_peer_and_unselected_source_do_not_inherit_the_wrong_change(field, index):
    old, new, *_ = _FIELDS[field]
    fact = replace(_F, content=old)
    note = replace(_N, content=_NAME + new)
    request = _FIELDS[field][index]
    for title in (_OTHER, _FOREIGN):
        peer = replace(fact, document_id="b", chunk_id="b", title=title)
        pool = [fact, note, peer]
        assert not revised_fact(request, [peer], pool)
        assert not revised_fact(f"《{title}》" + request, pool, pool)
        assert not revised_fact(request, [], pool)


@pytest.mark.parametrize(
    "question",
    [
        _LIST,
        "有哪些",
        "请列出有关文件",
        "有多少份文件",
        "请列出调整前的补助标准",
        "请列出每亩补助标准",
        "每户培训补助标准是多少",
        "申请截止日期",
        "请列出施行日期",
        "请列出受理部门",
        "《另一项目办法》请列出补助标准",
        "请说明后续通知有哪些",
    ],
)
def test_a_field_veto_must_not_be_inferred_from_a_list_or_another_predicate(question):
    old, new, *_ = _FIELDS["money"]
    fact = replace(_F, content=old)
    note = replace(_N, content=_NAME + new)
    assert not revised_fact(question, [fact], [fact, note])


@pytest.mark.parametrize("field", ["money", "deadline"])
def test_a_separate_citation_in_the_original_is_not_a_field_change(field):
    from app.rag.revision_conflict import provision_evidence

    old, new, request, _ = _FIELDS[field]
    original = replace(_F, content=old + "《交通运输补贴规定》施行日期推迟至2025年3月1日。")
    change = replace(_N, content=_NAME + new)
    assert tuple(provision_evidence(request, [original])) == (original,)
    assert revised_fact(request, [original], [original, change])


@pytest.mark.parametrize("field", ["money", "deadline", "start"])
def test_a_retracted_statement_alone_cannot_supply_the_bare_value(field):
    from app.rag.revision_conflict import provision_evidence

    old, new, request, _ = _FIELDS[field]
    for statement in (old, new):
        denial = replace(_N, content=_NAME + statement[:-1] + "的说法不属实。")
        assert not provision_evidence(request, [denial])


@pytest.mark.parametrize("field", ["money", "deadline"])
def test_other_figures_in_a_chunk_do_not_cancel_a_confirmed_revision(field):
    old, new, request, _ = _FIELDS[field]
    fact = replace(
        _F, content=old + ("预算合计100万元。" if field == "money" else "发放截至2023年9月1日。")
    )
    change = replace(_N, content=_NAME + new)
    assert revised_fact(request, [fact], [change, fact])


@pytest.mark.parametrize(
    "request_text",
    [
        "请列出补贴标准",
        "请列出每户补贴标准",
        "请列出金额",
        "每户申请多少钱",
        "每户能补多少",
        "每户创业场租补贴标准是多少",
    ],
)
def test_an_unspecified_allowance_cannot_exempt_a_confirmed_change(request_text):
    title = "兰津市创业就业帮扶办法"
    fact = replace(_F, title=title, content="每户创业场租补贴标准为4800元。")
    notice = replace(_N, content=f"《{title}》每户创业场租补贴标准由4800元调整为7800元。")
    assert revised_fact(request_text, [fact], [fact, notice])
    assert not revised_fact(request_text, [fact], [fact])


@pytest.mark.parametrize(
    "request_text,conflict",
    [
        ("请列出每户补贴标准", True),
        ("请列出每亩补贴标准", False),
        ("每户创业场租补贴标准是多少", True),
        ("每亩育苗补贴标准是多少", False),
    ],
)
def test_only_the_requested_field_can_change(request_text, conflict):
    title = "兰津市创业就业帮扶办法"
    fact = replace(
        _F, title=title, content="每户创业场租补贴标准为4800元。每亩育苗补贴标准为4800元。"
    )
    notice = replace(_N, content=f"《{title}》每户创业场租补贴标准由4800元调整为7800元。")
    assert revised_fact(request_text, [fact], [fact, notice]) is conflict
