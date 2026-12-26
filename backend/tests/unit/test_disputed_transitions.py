"""The scope of a denial matters both for the report and its independent neighbor."""

from dataclasses import replace

import pytest

from app.rag.evidence import EvidenceSufficiencyGate
from app.rag.revision_conflict import revised_fact
from app.retrieval.models import RetrievalHit

_CITY = "兰津市"
_LOCAL = "生态林管护补助办法"
_FULL = f"《{_CITY}{_LOCAL}》"
_SHORT = f"《{_LOCAL}》"
_AMT = "每户生态林管护补助标准由3600元调整为5200元"
_END = "申请截止日期由2023年7月31日延长至2024年9月1日"
_OLD = "每户生态林管护补助标准为3600元。申请截止日期为2023年7月31日。"
_F = RetrievalHit("a", "a", _OLD, _CITY + _LOCAL, "", 1.0, metadata={"source_id": 1, "city": _CITY})
_N = replace(_F, document_id="n", chunk_id="n", title="情况说明")
_PREFIX = f"2024年以前发布的{_FULL}"
_GATE = EvidenceSufficiencyGate()
_FIELDS = ("每户生态林管护补助标准是多少", "申请什么时候截止")


def _check(body, expected, *, fact=_F, note=_N):
    report = replace(note, content=body + "。")
    for query, wanted in zip(_FIELDS, expected, strict=True):
        q = _PREFIX + query
        assert not revised_fact(q, [fact], [fact])
        for pool in ([fact, report], [report, fact]):
            assert revised_fact(q, [fact], pool) is wanted


@pytest.mark.parametrize("name", [_SHORT, _FULL])
@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize(
    "modifier,disputed",
    [
        ("的说法不属实", False),
        ("的消息并不属实", False),
        ("的申请未获批准", False),
        ("的消息是谣言", False),
        ("的传言失实", False),
        ("的说法并非不属实", True),
        ("的说法不是不实", True),
        ("的消息不是谣言", True),
        ("的表述并非失实", True),
        ("的传言并不是误传", True),
        ("的说法尚无定论", True),
        ("的说法没有定论", True),
        ("的消息属实", True),
        ("", True),
    ],
)
def test_verdict_does_not_transfer_to_a_neighbor(name, index, modifier, disputed):
    fields = (_AMT, _END)
    qualified = fields[index] + modifier
    target = fields[1 - index]
    expected = [False, False]
    expected[index] = disputed
    _check(name + qualified, expected)
    expected[1 - index] = True
    for parts in ((qualified, target), (target, qualified)):
        _check(name + "，".join(parts), expected)


@pytest.mark.parametrize("name", [_FULL, _SHORT])
@pytest.mark.parametrize("change", [_AMT, _END])
def test_double_negation_does_not_make_an_old_or_a_new_value_authoritative(name, change):
    notice = replace(_N, content=name + change + "的说法并非不属实。")
    q = _PREFIX + _FIELDS[0 if change == _AMT else 1]
    assert _GATE.assess(q, [_F]).sufficient
    for hits in ([_F, notice], [notice, _F]):
        decision = _GATE.assess(q, hits)
        assert not decision.sufficient and decision.reason == "conflicting_evidence"
        assert not decision.supported_chunk_ids


@pytest.mark.parametrize("name", [_SHORT, _FULL])
@pytest.mark.parametrize(
    "action",
    [
        _AMT.replace("3600", "3500"),
        _AMT.replace("每户", "每亩"),
        _AMT.replace("5200", "3600"),
        _END.replace("7月31日", "6月30日"),
        _END.replace("2024年9月1日", "2023年7月31日"),
        "拟" + _AMT,
        "另案处理，拟" + _END,
    ],
)
def test_disputed_claim_still_needs_a_replacement_for_this_original(name, action):
    _check(name + action + "的说法并非不属实", [False, False])


@pytest.mark.parametrize(
    "name", ["《河屿市生态林管护补助办法》", "《兰津市低保家庭救助办法》", _SHORT + "（试行）"]
)
def test_another_proposal_cannot_veto_the_source(name):
    _check(name + _AMT + "的说法并非不属实，" + _END, [False, False])


@pytest.mark.parametrize(
    "metadata",
    [
        {},
        {"source_id": 1},
        {"source_id": 1, "city": "河屿市"},
        {"source_id": 2, "city": _CITY},
        {"source_id": 1, "city": _CITY, "attachment_id": 8},
    ],
)
def test_disputed_short_scope_does_not_relax_provenance(metadata):
    _check(
        _SHORT + _AMT + "的说法并非不属实，" + _END,
        [False, False],
        note=replace(_N, metadata=metadata),
    )


@pytest.mark.parametrize("name", [_SHORT, _FULL])
@pytest.mark.parametrize("prefix", ["河屿市", "低保家庭救助办法", "其他政策", "据外地文件", "培训"])
@pytest.mark.parametrize("action", [_AMT, _END])
def test_an_unquoted_scope_switch_does_not_veto_the_local_value(name, prefix, action):
    _check(name + prefix + action + "的说法并非不属实", [False, False])


@pytest.mark.parametrize("name", [_SHORT, _FULL])
@pytest.mark.parametrize(
    "suffix",
    [
        "的说法不属实",
        "的消息并非不属实",
        "的传言并不属实",
        "的申请未获批准",
        "的消息不是谣言",
        "的消息尚无定论",
    ],
)
def test_an_isolated_verdict_cannot_supply_an_amount(name, suffix):
    for statement in (_AMT, _AMT + "，" + _END):
        body = name + statement.replace("，", suffix + "，") + suffix + "。"
        report = replace(_N, content=body)
        for question in (_PREFIX + _FIELDS[0], _FIELDS[0], "请列出补助标准"):
            result = _GATE.assess(question, [report])
            assert not result.sufficient and not result.supported_chunk_ids


@pytest.mark.parametrize("name", [_SHORT, _FULL])
@pytest.mark.parametrize(
    "text",
    [
        _AMT,
        _AMT.replace("由3600元", ""),
        _AMT + "的消息属实",
        _AMT + "的说法不属实。实际每户生态林管护补助标准为5800元",
    ],
)
def test_positive_new_value_remains_eligible_without_an_old_provision(name, text):
    notice = replace(_N, content=name + text + "。")
    result = _GATE.assess(_PREFIX + _FIELDS[0], [notice])
    assert result.sufficient and result.supported_chunk_ids == ("n",)


@pytest.mark.parametrize(
    "question",
    ["2024年以前发布的《补助标准管理办法》有哪些", "《申请截止日期调整办法》有哪些配套文件"],
)
def test_a_field_in_a_catalogue_heading_is_not_a_value_request(question):
    from app.rag.revision_conflict import provision_evidence

    notice = replace(_N, content=_FULL + _AMT + "的消息不属实。")
    assert tuple(provision_evidence(question, [notice])) == (notice,)


@pytest.mark.parametrize(
    "suffix", ["的 说 法 不 属 实", "的 表 述 并 非 失 实", "的 申 请 未 获 批 准"]
)
def test_layout_whitespace_cannot_make_a_denial_positive(suffix):
    report = replace(_N, content=_FULL + _AMT + suffix + "。")
    result = _GATE.assess(_PREFIX + _FIELDS[0], [report])
    assert not result.sufficient and not result.supported_chunk_ids
