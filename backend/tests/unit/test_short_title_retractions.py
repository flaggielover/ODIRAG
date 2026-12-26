"""No clause may veto for another field, or cancel it by carrying a local denial."""

from dataclasses import replace

import pytest

from app.rag.evidence import EvidenceSufficiencyGate
from app.rag.revision_conflict import revised_fact
from app.retrieval.models import RetrievalHit

_CITY = "兰津市"
_LOCAL = "生态林管护补助办法"
_SUBJECT = f"《{_LOCAL}》"
_AMOUNT = "每户生态林管护补助标准由3600元调整为5200元"
_LIMIT = "申请截止日期由2023年7月31日延长至2024年9月1日"
_START = "施行日期推迟至2024年9月1日"
_DENIED = "的说法不属实"
_OLD = "每户生态林管护补助标准为3600元。申请截止日期为2023年7月31日。"
_META = {"source_id": 1, "city": _CITY, "issuing_authority": "市人民政府"}
_F = RetrievalHit("a", "a", _OLD, _CITY + _LOCAL, "", 1.0, metadata=_META)
_N = replace(_F, document_id="n", chunk_id="n", title="情况说明")
_PREFIX = f"2024年以前发布的《{_F.title}》"
_GATE = EvidenceSufficiencyGate()


def _check(notice, money, deadline, peers=()):
    for hits in ([_F, notice, *peers], [*peers, notice, _F]):
        for purpose, expected in [
            ("每户生态林管护补助标准是多少", money),
            ("申请什么时候截止", deadline),
        ]:
            assert revised_fact(_PREFIX + purpose, [_F], hits) is expected
        assert revised_fact("请列出补助标准和申请截止日期", [_F], hits) is (money or deadline)


@pytest.mark.parametrize(
    "active,denied",
    [
        (_AMOUNT, _LIMIT),
        (_LIMIT, _AMOUNT),
        (_AMOUNT, _AMOUNT),
        (_LIMIT, _LIMIT),
        (_AMOUNT, _START),
        (_LIMIT, _START),
        (_AMOUNT, _LIMIT.replace("7月31日", "6月30日")),
        (_LIMIT, _AMOUNT.replace("每户", "每亩")),
    ],
)
@pytest.mark.parametrize("sep", ["，", ","])
@pytest.mark.parametrize("tail", [_DENIED, "的消息失实", "的传言并不属实"])
def test_retraction_cannot_cancel_an_independently_stated_replacement(active, denied, sep, tail):
    claim = denied + tail
    for parts in ((active, claim), (claim, active), (claim, active, claim)):
        note = replace(_N, content=_SUBJECT + sep.join(parts) + "。")
        _check(note, active == _AMOUNT, active == _LIMIT)


@pytest.mark.parametrize(
    "body",
    [
        _AMOUNT + _DENIED,
        _LIMIT + _DENIED,
        _AMOUNT + _DENIED + "，" + _LIMIT + _DENIED,
        _LIMIT + _DENIED + "，" + _AMOUNT + _DENIED,
        _AMOUNT + "，" + _LIMIT + "，以上说法不属实",
        _AMOUNT + "，" + _LIMIT + "，上述消息失实",
        _AMOUNT + "，" + _LIMIT + "的上述说法不属实",
        _AMOUNT.replace("每户", "每亩") + "，" + _LIMIT + _DENIED,
        _AMOUNT.replace("5200", "3600") + "，" + _LIMIT + _DENIED,
        _LIMIT.replace("7月31日", "6月30日") + "，" + _AMOUNT + _DENIED,
        _AMOUNT + _DENIED + "，《低保家庭救助办法》" + _LIMIT,
        _AMOUNT + _DENIED + "，河屿市《生态林管护补助办法》" + _LIMIT,
        "（试行）" + _AMOUNT + _DENIED + "，" + _LIMIT,
        _AMOUNT + _DENIED + "，" + _LIMIT + "，另行通知",
        "拟" + _AMOUNT + "，" + _LIMIT + _DENIED,
        _AMOUNT + "，" + _LIMIT + _DENIED + "。上述调整未获批准",
    ],
)
def test_no_new_veto_for_uncertain_ownership_or_another_field(body):
    _check(replace(_N, content=_SUBJECT + body + "。"), False, False)


@pytest.mark.parametrize(
    "metadata",
    [
        {},
        {"source_id": 1},
        {**_META, "source_id": True},
        {**_META, "source_id": 2},
        {**_META, "city": "河屿市"},
        {**_META, "attachment_id": 5},
        {**_META, "issuing_authority": "另一机关"},
    ],
)
def test_matching_provenance_is_required(metadata):
    note = replace(
        _N, metadata=metadata, content=_SUBJECT + _AMOUNT + "，" + _LIMIT + _DENIED + "。"
    )
    _check(note, False, False)


@pytest.mark.parametrize(
    "name", [_F.title + "（试行）", "河屿市" + _LOCAL, _LOCAL, f"关于印发《{_F.title}》的通知"]
)
def test_ambiguous_edition_or_jurisdiction_prevents_the_new_binding(name):
    peer = replace(_F, document_id="b", chunk_id="b", title=name)
    note = replace(_N, content=_SUBJECT + _AMOUNT + "，" + _LIMIT + _DENIED + "。")
    _check(note, False, False, (peer,))


@pytest.mark.parametrize("money,deadline", [(True, False), (False, True), (False, False)])
def test_recovered_veto_does_not_grant_the_notice_ownership(money, deadline):
    body = _AMOUNT + ("" if money else _DENIED) + "，" + _LIMIT + ("" if deadline else _DENIED)
    note = replace(_N, content=_SUBJECT + body + "。")
    query = _PREFIX + "有哪些？请列出补助标准和申请截止日期"
    assert _GATE.assess(query, [_F]).sufficient
    for hits in ([_F, note], [note, _F]):
        decision = _GATE.assess(query, hits)
        if money or deadline:
            assert not decision.sufficient and decision.reason == "conflicting_evidence"
        else:
            assert decision.sufficient and decision.supported_chunk_ids == ("a",)


@pytest.mark.parametrize(
    "prefix", ["河屿市", "其他政策", "低保家庭救助办法", "依据其他文件", "另行规定", "培训", "拟"]
)
@pytest.mark.parametrize("active,denied", [(_LIMIT, _AMOUNT), (_AMOUNT, _LIMIT)])
def test_unquoted_change_of_scope_cannot_borrow_the_initial_title(prefix, active, denied):
    for clauses in ((prefix + active, denied + _DENIED), (denied + _DENIED, prefix + active)):
        note = replace(_N, content=_SUBJECT + "，".join(clauses) + "。")
        _check(note, False, False)


@pytest.mark.parametrize("active,denied", [(_LIMIT, _AMOUNT), (_AMOUNT, _LIMIT)])
@pytest.mark.parametrize("prefix", ["本办法", "本办法规定的", ""])
def test_same_instrument_reference_can_bind_an_exact_field(prefix, active, denied):
    note = replace(_N, content=_SUBJECT + denied + _DENIED + "，" + prefix + active + "。")
    _check(note, active == _AMOUNT, active == _LIMIT)


@pytest.mark.parametrize("prefix", ["本通知规定的", "本细则规定的", "本规定明确的", "本方案规定的"])
def test_other_instrument_types_do_not_borrow_the_local_title(prefix):
    note = replace(_N, content=_SUBJECT + _AMOUNT + _DENIED + "，" + prefix + _LIMIT + "。")
    _check(note, False, False)
