"""A single local owner may scope a list only when every claim is retracted."""

from dataclasses import replace
from itertools import permutations

import pytest

from app.rag.evidence import EvidenceSufficiencyGate
from app.rag.revision_conflict import _denied_documents, commencement_evidence, revised_fact
from app.retrieval.models import RetrievalHit

_T = "生态林管护补助办法"
_CITY = "兰津市"
_FULL = f"《{_CITY}{_T}》"
_SHORT = f"《{_T}》"
_META = {"source_id": 1, "city": _CITY, "issuing_authority": "市人民政府"}
_ORIGINAL = (
    "每户生态林管护补助标准为3600元。申请截止日期为2023年7月31日。"
    "第十条 本办法自2023年1月1日起施行。"
)
_F = RetrievalHit("a", "a", _ORIGINAL, _CITY + _T, "", 1.0, metadata=_META)
_N = replace(_F, document_id="n", chunk_id="n", title="情况说明")
_M = "每户生态林管护补助标准由3600元调整为5200元"
_D = "申请截止日期由2023年7月31日延长至2024年9月1日"
_S = "施行日期推迟至2024年9月1日"
_NEG = "的说法不属实"
_DENIED = tuple(x + _NEG for x in (_M, _D, _S))
_BODY = _SHORT + "，".join(_DENIED) + "。"
_PREFIX = "2024年以前发布的" + _FULL
_MD = "请列出补助标准和申请截止日期"
_ALL = "请列出补助标准、申请截止日期和施行日期"
_START = _PREFIX + "什么时候开始适用"
_GATE = EvidenceSufficiencyGate()


@pytest.mark.parametrize("name", [_SHORT, _FULL])
@pytest.mark.parametrize("order", list(permutations(_DENIED)))
@pytest.mark.parametrize("sep", ["，", ",", "。"])
def test_only_the_original_can_supply_a_completely_retracted_group(name, order, sep):
    notice = replace(_N, content=name + (sep + name if sep == "。" else sep).join(order) + "。")
    for pool in ([_F, notice], [notice, _F]):
        assert _denied_documents(_F, _F.title, pool) == {"n"}
        for query in (
            _START,
            _PREFIX + "有哪些？" + _MD,
            _PREFIX + "有哪些？" + _ALL,
            _ALL + "？" + _PREFIX + "有哪些",
        ):
            original = _GATE.assess(query, [_F])
            assert original.sufficient and original.supported_chunk_ids == ("a",)
            decision = _GATE.assess(query, pool)
            assert decision.sufficient and decision.supported_chunk_ids == ("a",)
            assert not _GATE.assess(query, [notice]).sufficient
        for aspect in (_ALL, "请列出施行日期"):
            sources, context = commencement_evidence(aspect, [_F], pool)
            assert list(sources) == [_F] and list(context) == [_F]
            assert not revised_fact(aspect, [_F], pool)


@pytest.mark.parametrize("field", [_M, _D, _S])
@pytest.mark.parametrize("index", [0, 1, 2, 3])
def test_no_retraction_cancels_an_independent_change_in_any_position(field, index):
    claims = list(_DENIED)
    claims.insert(index, field)
    notice = replace(_N, content=_SHORT + "，".join(claims) + "。")
    for pool in ([_F, notice], [notice, _F]):
        assert not _denied_documents(_F, _F.title, pool)
        assert revised_fact(_ALL, [_F], pool)
        assert not _GATE.assess(_PREFIX + "有哪些？" + _ALL, pool).sufficient
        assert list(commencement_evidence(_ALL, [_F], pool)[1]) == pool


@pytest.mark.parametrize(
    "body",
    [
        _BODY.replace(_M, "每亩生态林管护补助标准由3600元调整为5200元"),
        _BODY.replace("3600", "3900"),
        _BODY.replace("7月31", "7月30"),
        _BODY.replace("2024年9月", "2024年13月"),
        _BODY.replace("2024年", "20 24年"),
        _BODY.replace("施行日期", "河屿市施行日期"),
        _BODY.replace(_S, "《低保家庭救助办法》" + _S),
        _BODY.replace(_SHORT, _SHORT + "（试行）"),
        _BODY.replace(_SHORT, "河屿市" + _SHORT),
        _BODY.replace(_NEG, "的消息并非不属实", 1),
        _BODY.replace(_NEG, "的申请尚无定论"),
        _BODY.replace("，", "。", 1),
        _BODY.replace("，", "；", 1),
        _BODY.replace("，", "，，", 1),
        _BODY + "实际推迟至2025年3月1日。",
        _BODY + "另有变动。",
        _BODY.replace("，", "，并非", 1),
        _SHORT + "，".join((_M, _D, _S)) + "，上述说法不属实。",
        _SHORT + "，".join((_M, _D, _S)) + _NEG + "。",
    ],
)
def test_no_partially_parsed_or_uncertain_denial(body):
    notice = replace(_N, content=body)
    assert not _denied_documents(_F, _F.title, [_F, notice])


@pytest.mark.parametrize(
    "metadata",
    [
        {},
        {"source_id": 1},
        {**_META, "city": "河屿市"},
        {**_META, "source_id": True},
        {**_META, "source_id": 2},
        {**_META, "attachment_id": 7},
        {**_META, "issuing_authority": "其他部门"},
    ],
)
def test_notice_authority_must_be_compatible(metadata):
    note = replace(_N, content=_BODY, metadata=metadata)
    assert not _denied_documents(_F, _F.title, [_F, note])


@pytest.mark.parametrize(
    "title", [_T, "河屿市" + _T, _F.title + "（试行）", f"关于印发{_FULL}的通知"]
)
def test_competing_titles_keep_the_veto(title):
    peer = replace(_F, document_id="b", chunk_id="b", title=title)
    note = replace(_N, content=_BODY)
    pool = [_F, note, peer]
    assert not _denied_documents(_F, _F.title, pool)
    assert list(commencement_evidence(_ALL, [_F], pool)[1]) == pool


@pytest.mark.parametrize("doc", ["n", "x"])
@pytest.mark.parametrize("change", [_M, _D, _S])
def test_another_chunk_or_document_is_still_checked(doc, change):
    note = replace(_N, content=_BODY)
    extra = replace(note, document_id=doc, chunk_id="x", content=_SHORT + change + "。")
    pool = [note, _F, extra]
    assert extra in commencement_evidence(_ALL, [_F], pool)[1]
    assert revised_fact(_ALL, [_F], pool)
    assert not _GATE.assess(_PREFIX + "有哪些？" + _ALL, pool).sufficient


def test_real_postponement_remains_blocked_in_a_catalogue_question():
    note = replace(_N, content=_SHORT + _S + "。")
    pool = [_F, note]
    assert not revised_fact(_MD, [_F], pool)
    assert revised_fact(_PREFIX + "有哪些", [_F], pool)
    assert not _GATE.assess(_PREFIX + "有哪些？" + _MD, pool).sufficient
    assert not _GATE.assess(_START, pool).sufficient


@pytest.mark.parametrize("sep", ["，", ","])
def test_previously_supported_punctuation_inside_the_event_is_not_a_new_field(sep):
    parts = (_DENIED[0], _DENIED[1], _S + sep + "该说法不属实")
    note = replace(_N, content="".join(_FULL + part + "。" for part in parts))
    assert _denied_documents(_F, _F.title, [_F, note]) == {"n"}
    assert _GATE.assess(_START, [_F, note]).sufficient


@pytest.mark.parametrize("other", ["另有情况说明", "河屿市低保家庭救助办法"])
def test_no_inheritance_for_ambiguous_positive_pools(other):
    note = replace(_N, content=_BODY)
    peer = replace(_N, document_id="b", chunk_id="b", title=other, content="请咨询主管部门。")
    pool = [_F, note, peer]
    sources, context = commencement_evidence(_ALL, pool, pool)
    assert list(sources) == pool and list(context) == pool


@pytest.mark.parametrize(
    "request_text",
    [
        "请列出适用对象",
        "请列出补助标准和施行日期及其他事项",
        "《其他办法》何时施行",
        "请列出本次所涉全部文件",
    ],
)
def test_no_implicit_owner_for_an_unrecognized_followup(request_text):
    note = replace(_N, content=_BODY)
    pool = [_F, note]
    sources, context = commencement_evidence(request_text, pool, pool)
    assert list(sources) == pool and list(context) == pool
