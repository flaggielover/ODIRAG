"""Only a bound, original-matching substitution can veto a local answer."""

from dataclasses import replace

import pytest

from app.rag.evidence import EvidenceSufficiencyGate
from app.rag.revision_conflict import revised_fact
from app.retrieval.models import RetrievalHit

_T = "生态林管护补助办法"
_CITY = "兰津市"
_SHORT = f"《{_T}》"
_OTHER = "《低保家庭救助办法》"
_META = {"source_id": 1, "city": _CITY, "region": "甲省", "issuing_authority": "市人民政府"}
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
_PREFIX = "2024年以前发布的《兰津市生态林管护补助办法》"
_QM = _PREFIX + "每户生态林管护补助标准是多少？"
_QD = _PREFIX + "申请什么时候截止？"
_QS = _PREFIX + "什么时候开始适用？"
_MD = _PREFIX + "有哪些？请列出补助标准和申请截止日期。"
_GATE = EvidenceSufficiencyGate()
_FIELDS = [(_M, _QM, _QD), (_D, _QD, _QM)]
_DENIAL = _SHORT + _S + _NEG
_PREAMBLE = "经研究决定，"
_FRAMES = [
    _PREAMBLE + _SHORT + "{}",
    "经审议同意," + _SHORT + "{}",
    _DENIAL + "；" + _SHORT + "{}",
    _SHORT + "{};" + _DENIAL,
    _OTHER + "申请受理工作另行安排；" + _SHORT + "{}",
    _SHORT + "{}；" + _OTHER + "申请受理工作另行安排",
    _DENIAL + "。本办法{}",
    _DENIAL + "；本办法规定的{}",
    _SHORT + _S + "。本办法{}",
    _SHORT + "{}。本办法" + _S + _NEG,
]


def _original_only(question, pool):
    decision = _GATE.assess(question, pool)
    assert decision.sufficient and decision.supported_chunk_ids == ("a",)


@pytest.mark.parametrize("frame", _FRAMES)
@pytest.mark.parametrize("change,question,independent", _FIELDS)
def test_only_the_changed_field_vetoes_the_original(frame, change, question, independent):
    notice = replace(_N, content=frame.format(change) + "。")
    _original_only(question, [_F])
    for pool in ([_F, notice], [notice, _F]):
        _original_only(independent, pool)
        assert revised_fact(question, [_F], pool)
        for request in (question, _MD):
            decision = _GATE.assess(request, pool)
            assert not decision.sufficient and decision.reason == "conflicting_evidence"


@pytest.mark.parametrize("frame", _FRAMES)
@pytest.mark.parametrize("change,question,independent", _FIELDS)
def test_no_denied_change_or_wrong_old_value_can_be_borrowed(frame, change, question, independent):
    for body in (
        change + _NEG,
        change.replace("3600", "3400").replace("7月31", "7月30"),
        change.replace("每户", "每亩").replace("申请", "培训"),
    ):
        notice = replace(_N, content=frame.format(body) + "。")
        _original_only(question, [_F, notice])
        _original_only(independent, [notice, _F])


@pytest.mark.parametrize("change,question,independent", _FIELDS)
@pytest.mark.parametrize(
    "frame",
    [
        "经研究拟将，" + _SHORT + "{}",
        _PREAMBLE + _OTHER + "{}",
        _OTHER + _S + _NEG + "。本办法{}",
        _DENIAL + "。" + _OTHER + _S + "。本办法{}",
        _DENIAL + "。本规定{}",
        _DENIAL + "；" + _SHORT + "（试行）{}",
        _SHORT + "{}；以上说法不属实",
        _SHORT + "{}；" + _SHORT + _S + "的说法均不属实",
        _SHORT + "{}。本办法" + _S + "的说法均不属实",
        _SHORT + "{}。本办法另见后续通知",
        _SHORT + "{}。本办法" + _S + _NEG + "。另有变更",
        _SHORT + "（2024年修订）" + _S + _NEG + "。本办法{}",
    ],
)
def test_no_inheritance_for_a_new_subject_or_incomplete_frame(frame, change, question, independent):
    notice = replace(_N, content=frame.format(change) + "。")
    _original_only(question, [_F, notice])
    _original_only(independent, [notice, _F])


@pytest.mark.parametrize("change,question,independent", _FIELDS)
@pytest.mark.parametrize("frame", [_FRAMES[0], _FRAMES[2], _FRAMES[6]])
def test_only_a_unique_local_source_may_challenge_the_value(frame, change, question, independent):
    notice = replace(_N, content=frame.format(change) + "。")
    for override in (
        {"city": None},
        {"city": "河屿市"},
        {"source_id": 2},
        {"attachment_id": 8},
        {"issuing_authority": "其他机关"},
        {"region": "乙省"},
    ):
        other = replace(notice, metadata={**_META, **override})
        _original_only(question, [_F, other])
    for title in (_T, "河屿市" + _T, _F.title + "（试行）", f"关于印发《{_F.title}》的通知"):
        peer = replace(_F, document_id="b", chunk_id="b", title=title)
        assert not revised_fact(question, [_F], [_F, notice, peer])


@pytest.mark.parametrize("change,question,independent", _FIELDS)
def test_actual_commencement_change_still_vetoes(change, question, independent):
    for sep in ("。", "；"):
        notice = replace(_N, content=_SHORT + change + _NEG + sep + "本办法" + _S + "。")
        _original_only(question, [_F, notice])
        _original_only(independent, [_F, notice])
        assert not _GATE.assess(_QS, [_F, notice]).sufficient


@pytest.mark.parametrize("suffix", ["的消息并非不属实", "的消息尚无定论"])
def test_uncertain_continuation_cannot_reinstate_the_old_value(suffix):
    for change, question in ((_S, _QS), (_M, _QM), (_D, _QD)):
        lead = _S if change == _D else _D
        notice = replace(_N, content=_SHORT + lead + _NEG + "。本办法" + change + suffix + "。")
        assert not _GATE.assess(question, [_F, notice]).sufficient


@pytest.mark.parametrize("suffix", [_S + _NEG, _S.replace("2024年9", "2023年1")])
def test_no_new_conflict_for_a_denial_or_the_original_date(suffix):
    notice = replace(_N, content=_SHORT + _D + _NEG + "。本办法" + suffix + "。")
    _original_only(_QS, [_F, notice])


@pytest.mark.parametrize("change,question,independent", _FIELDS)
def test_unparsed_later_statement_does_not_hide_prior_explicit_transition(
    change, question, independent
):
    notice = replace(_N, content=_SHORT + change + "。" + _OTHER + _D + "；另有变化。")
    assert not _GATE.assess(question, [_F, notice]).sufficient
    _original_only(independent, [_F, notice])
