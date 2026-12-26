"""A field enumeration must keep its candidate pool and check every requested claim."""

from dataclasses import replace
from itertools import permutations

import pytest

from app.rag.evidence import EvidenceSufficiencyGate
from app.rag.revision_conflict import revised_fact
from app.retrieval.models import RetrievalHit

_TITLE = "兰津市生态林管护补助办法"
_NAME = f"《{_TITLE}》"
_OTHER = "《兰津市低保家庭救助办法》"
_FIELDS = ("补助标准", "申请截止日期", "施行日期")
_ASK = ("每户生态林管护补助标准是多少", "申请什么时候截止", "什么时候开始适用")
_BODY = (
    "每户生态林管护补助标准为3600元。申请截止日期为2023年7月31日。"
    "第十条 本办法自2023年1月1日起施行。"
)
_ACTIONS = (
    "每户生态林管护补助标准由3600元调整为5200元",
    "申请截止日期由2023年7月31日延长至2024年9月1日",
    "施行日期推迟至2024年9月1日",
)
_LIST = f"2024年以前发布的{_NAME}有哪些？"
_F = RetrievalHit("a", "a", _BODY, _TITLE, "", 1.0, metadata={"source_id": 1, "city": "兰津市"})
_N = replace(_F, document_id="n", chunk_id="n", title="情况说明")


def _notice(*fields, owner=_NAME):
    return replace(_N, content="".join(owner + _ACTIONS[i] + "。" for i in fields))


@pytest.mark.parametrize("order", [*permutations(range(3)), *permutations(range(3), 2)])
@pytest.mark.parametrize("changed", [(0,), (1,), (2,), (0, 1), (0, 2), (1, 2), (0, 1, 2)])
def test_every_requested_field_checks_only_its_own_notices(order, changed):
    notice = _notice(*changed)
    wanted = bool(set(order) & set(changed))
    for sep in ("和", "及", "、", "以及", "，"):
        questions = [
            "请列出" + sep.join(_FIELDS[i] for i in order),
            sep.join(_ASK[i] for i in order),
        ]
        for question in questions:
            assert not revised_fact(question, [_F], [_F])
            for pool in ([_F, notice], [notice, _F]):
                assert revised_fact(question, [_F], pool) is wanted
                assert revised_fact(question, pool, pool) is wanted


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize("request_text", ["请列出补助标准和申请截止日期", "，".join(_ASK)])
def test_followup_disallows_stale_fields_in_an_answerable_chunk(index, request_text):
    gate = EvidenceSufficiencyGate()
    q = _LIST + request_text
    original = gate.assess(q, [_F])
    assert original.sufficient and original.supported_chunk_ids == ("a",)
    for pool in ([_F, _notice(index)], [_notice(index), _F]):
        result = gate.assess(q, pool)
        assert not result.sufficient and result.reason == "conflicting_evidence"


@pytest.mark.parametrize("owner", [_OTHER, "《河屿市生态林管护补助办法》"])
@pytest.mark.parametrize("index", [0, 1, 2])
def test_cross_subject_negatives(owner, index):
    note = _notice(index, owner=owner)
    peer = replace(_F, document_id="b", chunk_id="b", title=owner[1:-1])
    q = "请列出补助标准、申请截止日期和施行日期"
    assert not revised_fact(q, [_F], [_F, peer, note])
    assert not revised_fact(q, [], [_F, peer, note])
    assert revised_fact(q, [peer], [_F, peer, note])


@pytest.mark.parametrize(
    "text",
    [
        "请列出文件和申请材料",
        "请列出调整前的补助标准和申请截止日期",
        "请列出每亩补助标准和申请截止日期",
        "请列出培训补助标准及申请截止日期",
        _OTHER + "补助标准和申请截止日期",
        "请列出补助标准及其他文件",
        "请列出年度文件和日期",
    ],
)
def test_history_units_and_unrelated_lists_are_not_plain_field_groups(text):
    assert not revised_fact(text, [_F], [_F, _notice(0)])


@pytest.mark.parametrize("index", [0, 1])
def test_specific_retractions_and_later_changes(index):
    statement = _NAME + _ACTIONS[index]
    denied = statement + "的说法不属实。"
    active = statement + "。"
    q = "请列出补助标准和申请截止日期"
    for text, expected in ((denied, False), (denied + active, True), (active + denied, True)):
        notice = replace(_N, content=text)
        assert revised_fact(q, [_F], [_F, notice]) is expected
