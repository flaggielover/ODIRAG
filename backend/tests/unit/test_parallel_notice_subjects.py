"""Each isolated local transition must replace the right original fact in its own sentence."""

from dataclasses import replace

import pytest

from app.rag.revision_conflict import revised_fact
from app.retrieval.models import RetrievalHit

_CITY = "兰津市"
_TITLE = "生态林管护补助办法"
_NAME = f"《{_TITLE}》"
_PEER = "《城乡救助补贴办法》"
_OLD = "每户生态林管护补助标准为3600元。申请截止日期为2023年7月31日。"
_MONEY = "每户生态林管护补助标准由3600元调整为5200元。"
_END = "申请截止日期由2023年7月31日延长至2024年9月1日。"
_F = RetrievalHit("a", "a", _OLD, _CITY + _TITLE, "", 1.0, metadata={"source_id": 1, "city": _CITY})
_N = replace(_F, document_id="n", chunk_id="n", title="情况说明")


def _check(body, money, deadline, *, fact=_F, note=_N, peers=()):
    notice = replace(note, content=body)
    for purpose, expect in [
        ("每户生态林管护补助标准是多少？", money),
        ("申请什么时候截止？", deadline),
    ]:
        query = f"2024年以前发布的《{fact.title}》{purpose}"
        pool = [fact, notice, *peers]
        assert revised_fact(query, [fact], pool) is expect
        assert revised_fact(query, [fact], pool[::-1]) is expect


@pytest.mark.parametrize("peer", [_PEER, "《兰津市城乡救助补贴办法》"])
@pytest.mark.parametrize("other", [_MONEY, _END, "申请截止日期不作调整。"])
@pytest.mark.parametrize(
    "own,money,deadline",
    [
        (_MONEY, True, False),
        (_END, False, True),
        (_MONEY.replace("3600元", "5600元"), False, False),
        (_MONEY.replace("5200元", "3600元"), False, False),
        (_END.replace("7月31日", "7月30日"), False, False),
        (_MONEY.replace("每户", "每亩"), False, False),
        (_MONEY.replace("。", "的说法不属实。"), False, False),
        (_END.replace("。", "的申请未获批准。"), False, False),
        ("仍按原标准发放。", False, False),
    ],
)
def test_replacements_do_not_inherit_another_subjects_values(peer, other, own, money, deadline):
    target = _NAME + own
    neighbor = peer + other
    for body in [target + neighbor, neighbor + target, neighbor + target + neighbor]:
        _check(body, money, deadline)


@pytest.mark.parametrize("field", [_MONEY, _END])
def test_change_survives_another_denial_of_the_same_subject(field):
    denial = _NAME + field.replace("。", "的说法不属实。")
    change = _NAME + field
    for body in (change + denial, denial + change, denial + change + denial):
        _check(body, field == _MONEY, field == _END)


@pytest.mark.parametrize(
    "body",
    [
        _NAME + _MONEY + "上述调整未获批准。",
        _NAME + _MONEY + "仍维持现行补贴标准。",
        _NAME + _MONEY + "另案处理。" + _PEER + _END,
        _NAME + _MONEY + "以上说法不属实。",
        _NAME + "（2021年修订）" + _MONEY + _PEER + _END,
        _NAME + "实施细则" + _MONEY + _PEER + _END,
        _NAME + "（兰林规〔2024〕7号）" + _END + _PEER + _MONEY,
        _NAME + "规定" + _PEER + _MONEY + _PEER + _END,
        _NAME + _MONEY + _PEER + "参照" + _NAME + _END,
        "依据" + _NAME + _MONEY + _PEER + _END,
    ],
)
def test_incomplete_or_qualified_references_remain_unresolved(body):
    _check(body, False, False)


@pytest.mark.parametrize(
    "metadata",
    [
        {"source_id": 1},
        {"city": _CITY},
        {"source_id": 2, "city": _CITY},
        {"source_id": 1, "city": "河屿市"},
        {"source_id": 1, "city": _CITY, "attachment_id": 3},
    ],
)
def test_shared_short_name_requires_explicit_common_origin(metadata):
    _check(_NAME + _MONEY + _PEER + _END, False, False, note=replace(_N, metadata=metadata))


@pytest.mark.parametrize("label", [_TITLE, "河屿市" + _TITLE, _CITY + _TITLE + "（试行）"])
def test_conflicting_owner_cannot_be_selected_by_a_transition(label):
    other = replace(_F, document_id="b", chunk_id="b", title=label)
    _check(_NAME + _MONEY + _PEER + _END, False, False, peers=(other,))


@pytest.mark.parametrize(
    "label",
    [
        "关于印发《兰津市生态林管护补助办法》的通知",
        "《兰津市生态林管护补助办法》（试行）",
        "兰津市人民政府关于印发《生态林管护补助办法》的通知",
    ],
)
def test_indirect_competitor_cannot_be_ignored(label):
    sibling = replace(_F, document_id="b", chunk_id="b", title=label)
    _check(_NAME + _MONEY + _PEER + _END, False, False, peers=(sibling,))


@pytest.mark.parametrize(
    "suffix",
    [
        "（试行）",
        "（兰林规〔2024〕1号）",
        "（修订版）",
        "实施细则",
        "2023年修订版",
        "兰林规〔2024〕1号",
    ],
)
def test_no_weak_expansion_from_annotated_parallel_statements(suffix):
    _check(_NAME + _MONEY + _PEER + suffix + _END, False, False)


@pytest.mark.parametrize("tail", ["的说法不属实。", "的建议未获批准。", "的传言失实。"])
def test_only_a_retracted_amount_does_not_protect_a_real_deadline(tail):
    deny = _NAME + _MONEY.removesuffix("。") + tail
    for notice in (deny + _NAME + _END, _NAME + _END + deny):
        _check(notice, False, True)
