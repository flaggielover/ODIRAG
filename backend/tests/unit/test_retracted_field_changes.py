"""A retracted commencement and retracted field replacements must be checked together."""

from dataclasses import replace
from itertools import permutations

import pytest

from app.rag.evidence import EvidenceSufficiencyGate
from app.rag.revision_conflict import _denied_documents, revised_fact
from app.retrieval.models import RetrievalHit

_TITLE = "兰津市生态林管护补助办法"
_NAME = f"《{_TITLE}》"
_BODY = (
    "每户生态林管护补助标准为3600元。申请截止日期为2023年7月31日。"
    "第十条 本办法自2023年1月1日起施行。"
)
_F = RetrievalHit("a", "a", _BODY, _TITLE, "", 1.0, metadata={"source_id": 1, "city": "兰津市"})
_N = replace(_F, document_id="n", chunk_id="n", title="情况说明")
_ACTIVE = (
    "每户生态林管护补助标准由3600元调整为5200元",
    "申请截止日期由2023年7月31日延长至2024年9月1日",
    "施行日期推迟至2024年9月1日",
)
_ALL = tuple(_NAME + act + "的说法不属实。" for act in _ACTIVE)
_REQUEST = "请列出补助标准和申请截止日期"
_QUERY = f"2024年以前发布的{_NAME}有哪些？" + _REQUEST
_GATE = EvidenceSufficiencyGate()


@pytest.mark.parametrize("order", [*permutations(range(3)), (2, 0), (0, 2), (1, 2), (2, 1)])
def test_all_fields_retracted_keeps_the_original_only(order):
    note = replace(_N, content="".join(_ALL[i] for i in order))
    for pool in ([_F, note], [note, _F]):
        assert _denied_documents(_F, _TITLE, pool) == {"n"}
        for q in [
            _QUERY,
            _QUERY.replace(_REQUEST, "请列出补助标准"),
            _QUERY.replace(_REQUEST, "请列出申请截止日期"),
        ]:
            assert _GATE.assess(q, [_F]).sufficient
            decision = _GATE.assess(q, pool)
            assert decision.sufficient and decision.supported_chunk_ids == ("a",)
        assert not revised_fact("请列出补助标准、申请截止日期和施行日期", [_F], pool)
    assert not _GATE.assess(_QUERY, [note]).sufficient


@pytest.mark.parametrize("index", [0, 1, 2])
@pytest.mark.parametrize("position", [0, 1, 2, 3])
def test_partial_denial_cannot_reinstate_a_superseded_field(index, position):
    parts = list(_ALL)
    parts.insert(position, _NAME + _ACTIVE[index] + "。")
    note = replace(_N, content="".join(parts))
    for pool in ([_F, note], [note, _F]):
        assert not _denied_documents(_F, _TITLE, pool)
        question = ("请列出补助标准", "请列出申请截止日期", "请列出施行日期")[index]
        assert revised_fact(question, [_F], pool)
        assert revised_fact("请列出补助标准、申请截止日期和施行日期", [_F], pool)


@pytest.mark.parametrize(
    "other",
    [
        "实际调整为2025年3月1日。",
        "其余事项另行处理。",
        _ALL[0].replace("不属实", "并非不属实"),
        _ALL[2].replace("不属实", "尚无定论"),
        _ALL[0].replace("3600", "3900"),
        _ALL[0].replace("每户", "每亩"),
        _ALL[1].replace("7月31", "7月30"),
        _ALL[1].replace("2024年9月1日", "2024年13月1日"),
        _ALL[0].replace(_NAME, _NAME + "（试行）"),
        _ALL[2].replace("兰津市", "河屿市"),
        _ALL[2].replace("2024", "20 24"),
        _ALL[1].replace("申请截止日期", "施行日期"),
        _ALL[1].replace("申请截止日期", "施行日期另行通知，申请截止日期"),
        _ALL[0].replace("每户", "按调整后每户"),
        _ALL[0].replace("5200元", "5200元，施行日期不变"),
        _ALL[2].replace("推迟至", "推迟至2025年1月1日，仍推迟至"),
    ],
)
def test_incomplete_or_ambiguous_notices_are_not_discarded(other):
    note = replace(_N, content="".join(_ALL) + other)
    assert not _denied_documents(_F, _TITLE, [_F, note])


@pytest.mark.parametrize(
    "metadata",
    [
        {},
        {"city": "兰津市", "source_id": True},
        {"city": "兰津市", "source_id": 2},
        {"city": "河屿市", "source_id": 1},
        {"city": "兰津市", "source_id": 1, "attachment_id": 7},
    ],
)
def test_requires_unambiguous_origin(metadata):
    note = replace(_N, content="".join(_ALL), metadata=metadata)
    assert not _denied_documents(_F, _TITLE, [_F, note])


@pytest.mark.parametrize("doc", ["n", "x"])
@pytest.mark.parametrize("index", [0, 1, 2])
def test_do_not_erase_real_changes_in_a_different_chunk_or_document(doc, index):
    note = replace(_N, content="".join(_ALL))
    extra = replace(_N, document_id=doc, chunk_id="x", content=_NAME + _ACTIVE[index] + "。")
    pool = [_F, note, extra]
    assert revised_fact("请列出补助标准、申请截止日期和施行日期", [_F], pool)


@pytest.mark.parametrize(
    "fact,note",
    [
        (replace(_F, content=_BODY.replace("3600", "36 00")), _N),
        (_F, replace(_N, title="关于调整施行日期的通知")),
        (_F, replace(_N, title="情况说明（试行）")),
        (replace(_F, title=_TITLE + "（试行）"), _N),
    ],
)
def test_ambiguous_origins_and_headings(fact, note):
    note = replace(note, content="".join(_ALL))
    assert not _denied_documents(fact, fact.title, [fact, note])


@pytest.mark.parametrize("date", ["2024年13月1日", "2024年2月30日", "2025年2月29日"])
def test_date_in_denied_start_must_be_valid(date):
    note = replace(_N, content="".join(_ALL[:2]) + _ALL[2].replace("2024年9月1日", date))
    assert not _denied_documents(_F, _TITLE, [_F, note])


@pytest.mark.parametrize(
    "title", [_TITLE + "（试行）", "河屿市生态林管护补助办法", "生态林管护补助办法"]
)
def test_competing_version_keeps_the_original_veto(title):
    second = replace(_F, title=title, document_id="b", chunk_id="b")
    note = replace(_N, content="".join(_ALL))
    assert not _denied_documents(_F, _TITLE, [_F, note, second])
