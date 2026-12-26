"""A date answer must not silently cancel a separate amount or deadline revision."""

from dataclasses import replace

import pytest

from app.rag.evidence import EvidenceSufficiencyGate
from app.rag.revision_conflict import _denied_documents, commencement_evidence, revised_fact
from app.retrieval.models import RetrievalHit

_CITY = "兰津市"
_NAME = "生态林管护补助办法"
_OTHER = "低保家庭救助办法"
_T = f"《{_NAME}》"
_U = f"《{_OTHER}》"
_META = {"source_id": 1, "city": _CITY, "region": "甲省", "issuing_authority": "市人民政府"}
_TEXT = (
    "每户生态林管护补助标准为3600元。申请截止日期为2023年7月31日。"
    "第十条 本办法自2023年1月1日起施行。"
)
_F = RetrievalHit("a", "a", _TEXT, _CITY + _NAME, "", 1.0, metadata=_META)
_B = replace(_F, title=_CITY + _OTHER, chunk_id="b", document_id="b")
_N = replace(_F, title="情况说明", chunk_id="n", document_id="n")
_M = "每户生态林管护补助标准由3600元调整为5200元"
_D = "申请截止日期由2023年7月31日延长至2024年9月1日"
_S = "施行日期推迟至2024年9月1日"
_NEG = "的说法不属实"
_A = _T + _S + _NEG
_PREFIX = "2024年以前发布的《兰津市生态林管护补助办法》"
_QS = _PREFIX + "什么时候开始适用"
_QM = _PREFIX + "每户生态林管护补助标准是多少"
_QD = _PREFIX + "申请什么时候截止"
_QALL = _PREFIX + "有哪些？请列出补助标准、申请截止日期和施行日期"
_GATE = EvidenceSufficiencyGate()


def _answer(question, pool, expected):
    decision = _GATE.assess(question, pool)
    assert decision.sufficient is expected
    assert decision.supported_chunk_ids == (("a",) if expected else ())


@pytest.mark.parametrize("field,question,unaffected", [(_M, _QM, _QD), (_D, _QD, _QM)])
@pytest.mark.parametrize("delimiter", ["。", "；", ";"])
@pytest.mark.parametrize("owner", [_T, _U, "本办法"])
@pytest.mark.parametrize("reverse", [False, True])
def test_date_alone_can_disregard_a_separate_complete_replacement(
    field, question, unaffected, delimiter, owner, reverse
):
    own = _A
    change = owner + field
    if owner == "本办法" and reverse:
        own = "本办法" + _S + _NEG
        change = _T + field
    notice = replace(_N, content=delimiter.join((change, own) if reverse else (own, change)) + "。")
    for pool in ([_F, notice], [notice, _F]):
        assert not _denied_documents(_F, _F.title, pool)
        for date_question in (_QS, _PREFIX + "施行日期是什么时候"):
            _answer(date_question, pool, True)
            assert not revised_fact(date_question, [_F], pool)
            assert not _GATE.assess(date_question, [notice]).sufficient
        _answer(unaffected, pool, True)
        _answer(question, pool, owner == _U)
        assert notice in commencement_evidence(_QALL, [_F], pool)[1]
        if owner != _U:
            _answer(_QALL, pool, False)
            assert revised_fact("请列出补助标准、申请截止日期和施行日期", [_F], pool)


@pytest.mark.parametrize("field,question", [(_M, _QM), (_D, _QD)])
def test_a_different_title_owns_its_update_even_when_the_original_amount_matches(field, question):
    notice = replace(_N, content=_A + "。" + _U + field + "。")
    pool = [notice, _B, _F]
    _answer(_QS, pool, True)
    _answer(question, pool, True)
    assert not _GATE.assess(question.replace(_NAME, _OTHER), pool).sufficient


@pytest.mark.parametrize(
    "body",
    [
        _T + _S + "。" + _T + _M,
        _A + "。" + _T + _M + "。" + _T + _S,
        _T + _M + "。" + _A + "。本办法" + _S,
        _T + _S + "的消息并非不属实。" + _T + _M,
        _T + _S + "的消息尚无定论。" + _T + _M,
        _A + "。" + _T + "施行日期由2023年1月1日推迟至2024年9月1日",
        _A + "。" + _T + "（试行）" + _M,
        _A + "。" + _T + _M.replace("3600", "3900"),
        _A + "。" + _T + _M.replace("每户", "每亩"),
        _A + "。" + _T + _D.replace("9月1", "13月1"),
        _A + "。" + _T + _D.replace("2023年", "20 23年"),
        _A + "。" + _T + _D + "，另有变动",
        _A + "。" + _T + _D + "，" + _S,
        _A + "。" + "《林管护补助办法》" + _M,
        _A + "。" + "《生态林管护补助办法实施细则》" + _M,
        _A + "。" + "本规定" + _M,
        _A + "。河屿市" + _T + _M,
    ],
)
def test_unresolved_or_real_start_is_not_cleared(body):
    notice = replace(_N, content=body + "。")
    assert notice in commencement_evidence(_QS, [_F], [_F, notice])[1]
    _answer(_QS, [_F, notice], False)


@pytest.mark.parametrize(
    "override",
    [
        {"city": "河屿市"},
        {"city": None},
        {"source_id": True},
        {"source_id": 2},
        {"attachment_id": 7},
        {"issuing_authority": "另一机关"},
        {"region": "乙省"},
        {"target_document_number": "兰政〔2024〕1号"},
    ],
)
def test_authority_and_target_cannot_be_borrowed(override):
    notice = replace(_N, content=_A + "。" + _T + _M + "。", metadata={**_META, **override})
    assert notice in commencement_evidence(_QS, [_F], [_F, notice])[1]


@pytest.mark.parametrize("doc", ["x", "n"])
def test_real_change_in_another_document_or_chunk_always_survives(doc):
    notice = replace(_N, content=_A + "。" + _T + _M + "。")
    actual = replace(_N, content=_T + _S + "。", document_id=doc, chunk_id="x")
    _answer(_QS, [_F, notice, actual], False)


@pytest.mark.parametrize(
    "title", [_NAME, "河屿市" + _NAME, _F.title + "（试行）", f"关于印发《{_F.title}》的通知"]
)
def test_competing_editions_preserve_the_notice(title):
    notice = replace(_N, content=_A + "。" + _T + _M + "。")
    peer = replace(_B, title=title)
    assert notice in commencement_evidence(_QS, [_F], [_F, notice, peer])[1]


@pytest.mark.parametrize(
    "change",
    [
        _M.replace("3600", "3900"),
        _D.replace("7月31日", "6月30日"),
        "每户低保家庭救助补助标准由800元调整为1200元",
    ],
)
def test_a_peer_policy_never_needs_the_first_policy_old_value(change):
    notice = replace(_N, content=_A + "。" + _U + change + "。")
    _answer(_QS, [_F, notice], True)


@pytest.mark.parametrize(
    "change",
    [
        _D.replace("9月1", "13月1"),
        _D.replace("申请截止", "实际施行"),
        _M.replace("5200元", "2024年9月1日"),
        _M.replace("每户", "施行日期每户"),
        _M + "，另有改期",
    ],
)
def test_an_unresolved_peer_is_not_a_verified_separate_change(change):
    notice = replace(_N, content=_A + "。" + _U + change + "。")
    assert notice in commencement_evidence(_QS, [_F], [_F, notice])[1]
