"""A genuine revision can be the sole positive source for an unqualified field."""

from dataclasses import replace

import pytest

from app.rag.evidence import EvidenceSufficiencyGate
from app.rag.revision_conflict import provision_evidence
from app.retrieval.models import RetrievalHit

_FACT = RetrievalHit(
    "a", "a", "", "兰津市生态林管护补助办法", "", 1.0, metadata={"source_id": 1, "city": "兰津市"}
)
_OTHER = "《兰津市低保家庭救助办法》"
_FIELDS = [
    (
        "请列出补助标准",
        "每户生态林管护补助标准为3600元。",
        "每户生态林管护补助标准调整为5200元。",
        "每户生态林管护补助标准由3600元调整为5200元。",
    ),
    (
        "请列出申请截止日期",
        "申请截止日期为2023年7月31日。",
        "申请截止日期调整为2024年9月1日。",
        "申请截止日期由2023年7月31日延长至2024年9月1日。",
    ),
    (
        "请列出施行日期",
        "第十条 本办法自2023年1月1日起施行。",
        "施行日期推迟至2024年9月1日。",
        "施行日期由2023年1月1日推迟至2024年9月1日。",
    ),
]


@pytest.mark.parametrize("question,old,new,dual", _FIELDS)
@pytest.mark.parametrize("index", range(10))
def test_unqualified_sources_keep_positive_statements(question, old, new, dual, index):
    foreign = _FIELDS[0 if "施行" in question else 2][2]
    body = [
        old,
        new,
        _OTHER + new,
        _OTHER + dual,
        old + _OTHER + new,
        _OTHER + new + old,
        "参照" + _OTHER + "规定，" + new,
        old + _OTHER + foreign,
        old + _OTHER + new[:-1] + "的说法不属实。",
        "依照" + _OTHER + "规定，" + old,
    ][index]
    fact = replace(_FACT, content=body)
    assert tuple(provision_evidence(question, [fact])) == (fact,)
    # Preserve the pre-change gate for all 30 controls, including its
    # refusals when the original alone lacks relevance or answer shape.
    decision = EvidenceSufficiencyGate().assess(question, [fact])
    accepted = (
        "补助" in question
        or ("施行" in question and index in (4, 5, 8))
        or ("截止" in question and index in (0, 1))
    )
    if accepted:
        assert decision.sufficient and decision.supported_chunk_ids == ("a",)
        assert decision.reason == "evidence_covers_all_query_aspects"
    else:
        assert not decision.sufficient and not decision.supported_chunk_ids
        reason = "evidence_missing_required_answer_shape"
        if "施行" in question and index in (0, 7, 9):
            reason = "insufficient_evidence_relevance"
        if "施行" in question and index == 1:
            reason = "conflicting_evidence"
        assert decision.reason == reason


@pytest.mark.parametrize("question,old,new,dual", _FIELDS)
def test_a_sole_retraction_is_never_a_source(question, old, new, dual):
    for claim in (old, new, dual):
        fact = replace(_FACT, content=_OTHER + claim[:-1] + "的说法不属实。")
        assert not provision_evidence(question, [fact])
        assert not EvidenceSufficiencyGate().assess(question, [fact]).sufficient


@pytest.mark.parametrize("question,old,new,dual", _FIELDS)
def test_secondary_positive_statement_is_not_silently_dropped(question, old, new, dual):
    source = replace(_FACT, content=old)
    secondary = replace(
        _FACT, document_id="n", chunk_id="n", title="执行情况专报", content=_OTHER + new
    )
    for hits in ([source, secondary], [secondary, source]):
        assert tuple(provision_evidence(question, hits)) == tuple(hits)


@pytest.mark.parametrize("question,old,new,dual", _FIELDS)
@pytest.mark.parametrize("body", ["请参见附件。", "有关培训日期另行通知。", "预算总额100万元。"])
def test_irrelevant_source_does_not_compete_with_a_direct_revision(question, old, new, dual, body):
    revision = replace(_FACT, content=_OTHER + dual)
    unrelated = replace(_FACT, document_id="b", chunk_id="b", title="业务提示", content=body)
    for hits in ([revision, unrelated], [unrelated, revision]):
        assert tuple(provision_evidence(question, hits)) == tuple(hits)
