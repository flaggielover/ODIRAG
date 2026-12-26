"""A catalogue heading and its embedded instrument cannot disagree about a denied event."""

from dataclasses import replace

import pytest

from app.rag.evidence import EvidenceSufficiencyGate
from app.rag.revision_conflict import _denied_documents
from app.retrieval.models import RetrievalHit

_LOCAL = "生态林管护补助办法"
_CITY = "兰津市"
_TITLE = _CITY + _LOCAL
_NAME = f"《{_TITLE}》"
_NUMBER = "兰林规〔2022〕7号"
_ISSUED = f"关于印发{_NAME}的通知"
_EDITION = _TITLE + "（2022年修订）"
_ACT = "施行日期调整为2024年7月1日"
_DENY = _NAME + _ACT + "的说法不属实。"
_FACT = RetrievalHit(
    "a",
    "a",
    "第十条 本办法自2023年1月1日起施行。",
    _ISSUED,
    "",
    1.0,
    metadata={"source_id": 1, "document_number": _NUMBER},
)
_NOTE = RetrievalHit("n", "n", _DENY, "情况说明", "", 1.0, metadata={"source_id": 1})
_LABELS = [
    _ISSUED,
    _CITY + "人民政府" + _ISSUED,
    _CITY + "关于印发《" + _LOCAL + "》的通知",
    _EDITION,
    _NAME + "（试行）",
    _TITLE + "（试行）",
]


@pytest.mark.parametrize("label", _LABELS)
@pytest.mark.parametrize("pattern", ["{}", "《{}》"])
@pytest.mark.parametrize(
    "statement", [_DENY, _NAME + "施行日期不作调整。", "关于将" + _NAME + _ACT + "的申请未获批准。"]
)
def test_standalone_retraction_in_a_catalogue_scope(label, pattern, statement):
    gate = EvidenceSufficiencyGate()
    fact = replace(_FACT, title=label)
    note = replace(_NOTE, content=statement)
    for purpose in ["什么时候开始适用？", "现在开始执行了吗？"]:
        query = f"2024年以前发布的{pattern.format(label)}{purpose}"
        direct = gate.assess(query, [fact])
        assert direct.sufficient and direct.supported_chunk_ids == ("a",)
        for pool in ([fact, note], [note, fact]):
            result = gate.assess(query, pool)
            assert result.sufficient
            assert result.supported_chunk_ids == ("a",)


@pytest.mark.parametrize("label", _LABELS)
@pytest.mark.parametrize(
    "statement",
    [
        _NAME + _ACT + "。",
        _NAME + _ACT + "的说法并非不属实。",
        _DENY + _NAME + "施行日期推迟至2024年9月1日。",
        _NAME + _ACT + "。" + _DENY,
        _DENY + "实际调整至2024年9月1日。",
    ],
)
def test_affirmative_or_uncertain_change_still_blocks(label, statement):
    gate = EvidenceSufficiencyGate()
    fact = replace(_FACT, title=label)
    change = replace(_NOTE, content=statement)
    query = f"2024年以前发布的《{label}》什么时候开始适用？"
    for pool in ([fact, change], [change, fact]):
        result = gate.assess(query, pool)
        assert not result.sufficient and not result.supported_chunk_ids


@pytest.mark.parametrize("label", [_ISSUED, _EDITION])
@pytest.mark.parametrize(
    "notice",
    [
        replace(_NOTE, metadata={}),
        replace(_NOTE, metadata={"source_id": 2}),
        replace(_NOTE, metadata={"source_id": True}),
        replace(_NOTE, metadata={"source_id": 1, "attachment_id": 2}),
        replace(_NOTE, metadata={"source_id": 1, "city": "河屿市"}),
        replace(_NOTE, title="河屿市情况通报"),
        replace(_NOTE, title="关于调整施行日期的通知"),
        replace(_NOTE, content=_DENY.replace("兰津市", "河屿市")),
        replace(_NOTE, content=_DENY.replace("》", "》（2024年修订）")),
        replace(_NOTE, content=_DENY.replace("》", "（2024年修订）》")),
    ],
)
def test_unrelated_or_ambiguous_heading_is_not_cleared(label, notice):
    fact = replace(_FACT, title=label)
    assert not _denied_documents(fact, label, [fact, notice])


@pytest.mark.parametrize("label", [_ISSUED, _EDITION, _CITY + "关于印发《" + _LOCAL + "》的通知"])
@pytest.mark.parametrize("peer", [_NAME + "（试行）", _ISSUED, _TITLE + "（2021年修订）", _LOCAL])
def test_competing_edition_remains_unresolved(label, peer):
    fact = replace(_FACT, title=label)
    other = replace(_FACT, title=peer, document_id="x", chunk_id="x")
    assert not _denied_documents(fact, label, [fact, _NOTE, other])


@pytest.mark.parametrize("label", _LABELS)
@pytest.mark.parametrize("same_document", [True, False])
def test_retraction_never_cancels_a_second_claim(label, same_document):
    gate = EvidenceSufficiencyGate()
    fact = replace(_FACT, title=label)
    update = replace(
        _NOTE, chunk_id="z", document_id="n" if same_document else "z", content=_NAME + _ACT + "。"
    )
    for pool in ([fact, _NOTE, update], [update, _NOTE, fact]):
        result = gate.assess(f"2024年以前发布的{label}现在开始执行了吗？", pool)
        assert not result.sufficient and not result.supported_chunk_ids


@pytest.mark.parametrize(
    "label",
    [
        _LOCAL,
        "河屿市" + _ISSUED,
        "河屿市人民政府" + _ISSUED,
        "兰津市关于印发《" + _LOCAL + "》的通知",
    ],
)
def test_issuing_location_must_not_override_ambiguous_or_contradictory_proof(label):
    fact = replace(_FACT, title=label)
    notice = replace(_NOTE, content=_DENY.replace(_CITY, "")) if label.startswith(_CITY) else _NOTE
    assert not _denied_documents(fact, label, [fact, notice])
