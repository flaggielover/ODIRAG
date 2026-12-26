"""A denial in one sentence must not cancel another instrument's commencement change."""

from dataclasses import replace

import pytest

from app.rag.evidence import EvidenceSufficiencyGate
from app.rag.revision_conflict import _denied_documents, provision_evidence
from app.retrieval.models import RetrievalHit

_CITY = "兰津市"
_NAME = "生态林管护补助办法"
_OTHER = "低保家庭救助办法"
_LOCAL = f"《{_NAME}》"
_PEER = f"《{_OTHER}》"
_META = {"source_id": 1, "city": _CITY, "issuing_authority": "市人民政府"}
_F = RetrievalHit(
    "a", "a", "第十条 本办法自2023年1月1日起施行。", _CITY + _NAME, "", 1.0, metadata=_META
)
_B = replace(_F, document_id="b", chunk_id="b", title=_CITY + _OTHER)
_ACT = "施行日期推迟至2024年9月1日。"
_DENY = _ACT[:-1] + "的说法不属实。"
_NOTE = replace(
    _F, document_id="n", chunk_id="n", title="情况说明", content=_LOCAL + _DENY + _PEER + _ACT
)
_GATE = EvidenceSufficiencyGate()


def _query(fact):
    return f"2024年以前发布的《{fact.title}》什么时候开始适用？"


def _check(fact, notice, expected, *more):
    query = _query(fact)
    source = _GATE.assess(query, [fact])
    assert source.sufficient and source.supported_chunk_ids == (fact.chunk_id,)
    for hits in ([fact, notice, *more], [*more, notice, fact]):
        result = _GATE.assess(query, hits)
        assert result.sufficient is expected
        assert result.supported_chunk_ids == ((fact.chunk_id,) if expected else ())


@pytest.mark.parametrize(
    "first,second",
    [(_LOCAL, _PEER), (_CITY + _LOCAL, _CITY + _PEER), (f"《{_F.title}》", f"《{_B.title}》")],
)
@pytest.mark.parametrize("field", ["施行日期", "生效时间", "执行日期"])
@pytest.mark.parametrize("peer_date", ["2024年9月1日", "2025年1月1日"])
def test_mixed_notice_is_assessed_for_each_instrument(first, second, field, peer_date):
    own = first + _DENY.replace("施行日期", field)
    other = second + _ACT.replace("2024年9月1日", peer_date)
    for body in (own + other, other + own, own + other + own):
        note = replace(_NOTE, content=body)
        _check(_F, note, True)
        _check(_B, note, False)
        assert not _GATE.assess(_query(_F), [note]).sufficient
        assert not provision_evidence(_query(_F), [note])


@pytest.mark.parametrize("order", [True, False])
def test_distinct_named_jurisdictions(order):
    sections = [_CITY + _LOCAL + _DENY, "河屿市" + _LOCAL + _ACT]
    note = replace(_NOTE, content="".join(sections if order else reversed(sections)))
    _check(_F, note, True)


@pytest.mark.parametrize(
    "extra",
    [
        _LOCAL + _ACT,
        _CITY + _LOCAL + _ACT,
        f"《{_F.title}》" + _ACT,
        _LOCAL + _ACT.replace("2024年", "2025年"),
        _LOCAL + _DENY.replace("不属实", "并非不属实"),
        "实际调整至2024年9月1日。",
        "本办法开始执行时间另行通知。",
    ],
)
def test_changes_are_not_cancelled_by_retractions(extra):
    text = _NOTE.content
    for body in (text + extra, extra + text, _LOCAL + _DENY + extra + _PEER + _ACT):
        note = replace(_NOTE, content=body)
        assert not _denied_documents(_F, _F.title, [_F, note])
        _check(_F, note, False)


@pytest.mark.parametrize("doc", ["n", "c"])
def test_separate_change_cannot_be_excused(doc):
    change = replace(_NOTE, document_id=doc, chunk_id="other", content=_LOCAL + _ACT)
    _check(_F, _NOTE, False, change)


@pytest.mark.parametrize(
    "extra",
    [
        "东兰津市" + _LOCAL + _ACT,
        "关于兰津市" + _LOCAL + _ACT,
        _LOCAL + "（试行）" + _ACT,
        "《生态林管护补助办法实施细则》" + _ACT,
        "《林管护补助办法》" + _ACT,
        "《本办法》" + _ACT,
        _LOCAL + "申请截止日期调整为2024年9月1日。",
        _PEER + _ACT.replace("9月1日", "2月31日"),
        _PEER + _ACT.replace("2024年", "20 24年"),
        _LOCAL + "每户标准由3600元调整为5200元。",
        _LOCAL + "、" + _PEER + _ACT,
    ],
)
def test_no_partial_parsing(extra):
    note = replace(_NOTE, content=_LOCAL + _DENY + extra)
    assert not _denied_documents(_F, _F.title, [_F, note])


@pytest.mark.parametrize(
    "note",
    [
        replace(_NOTE, title="关于调整施行日期的通知"),
        replace(_NOTE, title="河屿市情况说明"),
        replace(_NOTE, metadata={"source_id": 1}),
        *(
            replace(_NOTE, metadata={**_META, **change})
            for change in [
                {"city": "河屿市"},
                {"source_id": True},
                {"source_id": 2},
                {"issuing_authority": "其他部门"},
                {"attachment_id": 3},
            ]
        ),
    ],
)
def test_need_consistent_provenance(note):
    assert not _denied_documents(_F, _F.title, [_F, note])


@pytest.mark.parametrize("name", [_F.title + "（试行）", "河屿市" + _NAME, _NAME])
def test_competing_catalogue_entries(name):
    second = replace(_B, title=name)
    assert not _denied_documents(_F, _F.title, [_F, _NOTE, second])


@pytest.mark.parametrize(
    "alias",
    [
        "本市" + _LOCAL,
        "上述市" + _LOCAL,
        "兰津县" + _LOCAL,
        "《生态林管护补助试行办法》",
        "《生态林管护补助规定》",
        "《生态林补助办法》",
        "《生态林管护特别补助办法》",
    ],
)
def test_possible_variant_cannot_be_discarded_as_a_peer(alias):
    note = replace(_NOTE, content=_LOCAL + _DENY + alias + _ACT)
    assert not _denied_documents(_F, _F.title, [_F, note])


@pytest.mark.parametrize(
    "fact",
    [replace(_F, title=_F.title + "（试行）"), replace(_F, title=f"关于印发《{_F.title}》的通知")],
)
def test_normalized_alias_cannot_hide_an_edition(fact):
    assert not _denied_documents(_F, _F.title, [fact, _NOTE])


@pytest.mark.parametrize(
    "real",
    [
        _LOCAL + _ACT,
        _LOCAL + _ACT.replace("9月1日", "10月1日"),
        _LOCAL + _ACT.replace("推迟至", "调整为"),
    ],
)
def test_denial_cannot_restore_an_actual_change_elsewhere(real):
    active = replace(_NOTE, document_id="c", chunk_id="c", content=real)
    for hits in [[_NOTE, _F, active], [active, _F, _NOTE], [_F, active, _NOTE]]:
        result = _GATE.assess(_query(_F), hits)
        assert not result.sufficient and not result.supported_chunk_ids
