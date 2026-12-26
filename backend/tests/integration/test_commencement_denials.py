"""A generic heading is not a change when its only claim explicitly denies it."""

from dataclasses import replace
from datetime import date

import pytest

from app.rag.evidence import EvidenceSufficiencyGate
from app.retrieval.models import RetrievalHit
from tests.integration.test_revised_notice import _index_rent

_T = "兰津市生态林管护补助办法"
_R = f"《{_T}》"
_N = "兰林规〔2022〕7号"
_OLD = "2023年1月1日"
_NEW = "2024年7月1日"
_G = "关于调整有关事项的通知"
_CHANGE = f"施行日期调整为{_NEW}"
_DENY = _CHANGE + "的说法不属实。"
_ASK = ("何时执行？", "什么时候开始适用？", "现在开始执行了吗？")
_FACT = RetrievalHit(
    "a", "a", f"本办法自{_OLD}起施行。", _T, "", 1.0, metadata={"document_number": _N}
)
_NOTE = RetrievalHit("b", "b", _R + _DENY, _G, "", 1.0)


@pytest.mark.parametrize("heading", [_G, "关于变更相关事项的公告", "关于调整部分工作事项的通知"])
@pytest.mark.parametrize("owner", [_N, _R])
async def test_denial_is_never_an_answer(app, client, auth_headers, heading, owner):
    await _index_rent(
        app,
        client,
        auth_headers,
        [
            (_T, _N, date(2022, 5, 1), _FACT.content),
            (heading, None, date(2024, 3, 1), owner + _DENY),
        ],
    )
    for subject in (_R, _N):
        for ask in _ASK:
            response = await client.post(
                "/api/chat", headers=auth_headers, json={"query": subject + ask}
            )
            response.raise_for_status()
            answer = response.json()
            trace = (
                await client.get("/api/chat/traces/" + answer["trace_id"], headers=auth_headers)
            ).json()
            for channel in ("bm25_results_json", "vector_results_json"):
                assert {h["document_id"] for h in trace[channel]} == {"rent-0", "rent-1"}
            # Without a policy name these two lexical questions already fail
            # relevance for the original alone. A denial cannot fix that.
            if subject == _N and ask != "何时执行？":
                assert answer["refusal_reasons"] == ["insufficient_evidence_relevance"]
                assert not answer["citations"] and _OLD not in answer["answer"]
                continue
            assert not answer["refusal"] and _OLD in answer["answer"], (subject, ask, answer)
            assert _NEW not in answer["answer"]
            assert {c["document_id"] for c in answer["citations"]} == {"rent-0"}


@pytest.mark.parametrize("subject", [_R, _N])
@pytest.mark.parametrize(
    "note",
    [
        replace(_NOTE, title="关于调整实施日期的通知"),
        replace(_NOTE, title="关于调整" + _R + "施行日期的通知"),
        replace(_NOTE, title="关于调整有关事项的通知（延期）"),
        replace(_NOTE, metadata={"attachment_id": 2}),
        replace(_NOTE, content=_R + _CHANGE + "。"),
        replace(_NOTE, content=_R + _CHANGE + "的说法并非不属实。"),
        replace(_NOTE, content=_R + _DENY + "实际延期至2024年9月1日施行。"),
        replace(_NOTE, content="关于将" + _R + _CHANGE + "的申请已获批准。"),
        replace(_NOTE, content="关于将" + _R + _CHANGE + "的申请未获批准，暂缓施行。"),
    ],
)
def test_positive_and_uncertain_signals_keep_the_veto(subject, note):
    gate = EvidenceSufficiencyGate()
    for ask in _ASK:
        for pool in [[_FACT, note], [note, _FACT]]:
            decision = gate.assess(subject + ask, pool)
            assert not decision.sufficient and not decision.supported_chunk_ids


@pytest.mark.parametrize("same_doc", [True, False])
def test_denial_does_not_cancel_another_change(same_doc):
    gate = EvidenceSufficiencyGate()
    update = replace(
        _NOTE, chunk_id="c", document_id="b" if same_doc else "c", content=_R + _CHANGE + "。"
    )
    for ask in _ASK:
        for pool in [[_FACT, _NOTE, update], [update, _NOTE, _FACT]]:
            decision = gate.assess(_R + ask, pool)
            assert not decision.sufficient and not decision.supported_chunk_ids


@pytest.mark.parametrize("label", [_T, f"关于印发{_R}的通知", _T + "（2022年修订）"])
@pytest.mark.parametrize(
    "body,expect_veto",
    [
        (_DENY, False),
        ("施行日期不作调整。", False),
        (_CHANGE + "。", True),
        (_CHANGE + "的说法并非不属实。", True),
        (_CHANGE + "的说法不属实，实际推迟至2024年10月1日施行。", True),
        (_DENY + f"《{_T[3:]}》施行日期推迟至2024年10月1日。", True),
    ],
)
def test_short_title_denial_scope(label, body, expect_veto):
    gate = EvidenceSufficiencyGate()
    fact = replace(_FACT, title=label, metadata={"source_id": 1})
    note = replace(_NOTE, content=f"《{_T[3:]}》" + body, metadata={"source_id": 1})
    for ask in _ASK[1:]:
        for hits in [[fact, note], [note, fact]]:
            decision = gate.assess(_R + ask, hits)
            assert decision.sufficient is not expect_veto
            assert decision.supported_chunk_ids == (() if expect_veto else ("a",))


@pytest.mark.parametrize(
    "body",
    [
        "关于将" + _N + _CHANGE + "的申请未获批准。",
        "决定不调整" + _N + "施行日期。",
        _R.replace("生态", "生 态") + _DENY,
        _N.replace("〔", " 〔") + _DENY,
    ],
)
def test_retraction_does_not_establish_an_implicit_date(body):
    gate = EvidenceSufficiencyGate()
    for suffix in _ASK[1:]:
        notice = replace(_NOTE, content=body)
        assert not gate.assess(_N + suffix, [notice]).sufficient
        decision = gate.assess(_N + suffix, [notice, _FACT])
        assert not decision.sufficient
        assert not decision.supported_chunk_ids


_SHORT = f"《{_T[3:]}》"
_SAME = _SHORT + _DENY
_ACTUAL = _SHORT + "施行日期推迟至2024年10月1日。"


@pytest.mark.parametrize("label", [_T, f"关于印发{_R}的通知", _T + "（2022年修订）"])
@pytest.mark.parametrize(
    "statements,denied",
    [
        (_SAME * 2, True),
        (_SAME + _SHORT + "施行日期不作调整。", True),
        (_SAME + _SHORT + _DENY.replace(_NEW, "2024年11月1日"), True),
        (_SAME + _ACTUAL, False),
        (_ACTUAL + _SAME, False),
        (_SAME + _ACTUAL + _SAME, False),
        (_SAME + _SHORT + _DENY.replace("不属实", "并非不属实"), False),
        (_SAME + _SAME + "上述决定已撤销。", False),
        (_SAME + _SAME + "实际改至2024年12月1日。", False),
        (_SAME + "另有调整。" + _SAME, False),
    ],
)
def test_all_statements_must_deny_the_same_policy(label, statements, denied):
    fact = replace(_FACT, title=label, metadata={"source_id": 1})
    note = replace(_NOTE, content=statements, metadata={"source_id": 1})
    for ask in _ASK[1:]:
        for pool in ([fact, note], [note, fact]):
            result = EvidenceSufficiencyGate().assess(_R + ask, pool)
            assert result.sufficient is denied
            assert result.supported_chunk_ids == (("a",) if denied else ())


@pytest.mark.parametrize("same_doc", [True, False])
def test_multiple_retractions_cannot_cancel_another_chunk(same_doc):
    fact = replace(_FACT, metadata={"source_id": 1})
    note = replace(_NOTE, content=_SAME * 2, metadata={"source_id": 1})
    changed = replace(note, chunk_id="c", document_id="b" if same_doc else "c", content=_ACTUAL)
    for ask in _ASK[1:]:
        for pool in ([fact, note, changed], [changed, note, fact]):
            result = EvidenceSufficiencyGate().assess(_R + ask, pool)
            assert not result.sufficient and not result.supported_chunk_ids
