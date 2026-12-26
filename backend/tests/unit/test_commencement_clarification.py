"""Complete denials must not become either revisions or affirmative evidence."""

from dataclasses import replace

import pytest

from app.rag.evidence import EvidenceSufficiencyGate
from app.retrieval.models import RetrievalHit

_TITLE = "云岚市创业场租补贴办法"
_BOOK = f"《{_TITLE}》"
_NUMBER = "云人社〔2021〕36号"
_FACT = RetrievalHit(
    "c",
    "d",
    "第十条 本办法自2024年1月1日起施行。",
    _TITLE,
    "",
    1.0,
    metadata={"document_number": _NUMBER},
)
_CHANGE = "施行日期调整为2024年7月1日"
_RETRACTED = _BOOK + _CHANGE + "的说法不属实。"
_NOTE = RetrievalHit("n", "u", _RETRACTED, "情况说明", "", 1.0)


@pytest.mark.parametrize("subject", [_BOOK, _NUMBER])
@pytest.mark.parametrize("owner", [_BOOK, _NUMBER])
@pytest.mark.parametrize(
    "pattern",
    [
        "{}" + _CHANGE + "的说法不属实。",
        "关于将{}生效日期调整为2024年7月1日的申请未获批准。",
        "决定不调整{}施行日期。",
        "{}施行日期不作调整。",
    ],
)
@pytest.mark.parametrize("reverse", [False, True])
def test_denial_keeps_only_original_evidence(subject, owner, pattern, reverse):
    gate = EvidenceSufficiencyGate()
    q = subject + "何时执行？"
    notice = replace(_NOTE, content=pattern.format(owner))
    assert not gate.assess(q, [notice]).sufficient
    hits = [notice, _FACT] if reverse else [_FACT, notice]
    result = gate.assess(q, hits)
    assert result.sufficient
    assert result.supported_chunk_ids == ("c",)


@pytest.mark.parametrize("owner", [_BOOK, _NUMBER])
@pytest.mark.parametrize(
    "body",
    [
        "{}" + _CHANGE + "。",
        "{}" + _CHANGE + "的说法不属实，实际调整为2024年9月1日。",
        "{}" + _CHANGE + "的说法不属实。该办法延期至2024年9月1日施行。",
    ],
)
def test_denial_cannot_clear_another_revision(owner, body):
    change = replace(_NOTE, chunk_id="b", document_id="v", content=body.format(owner))
    for hits in ([_NOTE, change, _FACT], [_FACT, change, _NOTE], [change, _FACT]):
        result = EvidenceSufficiencyGate().assess(_BOOK + "何时施行？", hits)
        assert not result.sufficient and not result.supported_chunk_ids


@pytest.mark.parametrize(
    "notices",
    [
        [replace(_NOTE, metadata={"attachment_id": "a"})],
        [replace(_NOTE, title="关于调整" + _BOOK + "施行日期的通知")],
        [_NOTE, replace(_NOTE, chunk_id="n2", content="经研究决定，延期至2024年9月1日施行。")],
    ],
)
def test_only_a_standalone_denial_can_be_discounted(notices):
    result = EvidenceSufficiencyGate().assess(_BOOK + "何时施行？", [_FACT, *notices])
    assert not result.sufficient


@pytest.mark.parametrize(
    "catalog,printed",
    [
        (_NUMBER, _NUMBER.replace("36", "3 6")),
        (_NUMBER.replace("36", "3 6"), _NUMBER),
        (_NUMBER, "北" + _NUMBER),
        (_NUMBER, _NUMBER.replace("36", "37")),
        ("公告", "公告"),
        (_NUMBER, _NUMBER + "及" + _NUMBER),
    ],
)
def test_denial_requires_one_exact_printed_number(catalog, printed):
    from app.rag.revision_conflict import commencement_evidence

    fact = replace(_FACT, metadata={"document_number": catalog})
    notice = replace(_NOTE, content=printed + _CHANGE + "的说法不属实。")
    hits, context = commencement_evidence(_BOOK + "何时执行？", [fact, notice], [fact, notice])
    assert list(hits) == list(context) == [fact, notice]
