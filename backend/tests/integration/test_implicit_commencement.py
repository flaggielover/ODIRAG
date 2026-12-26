"""An implicit start-date question may veto a result, never promote a later notice."""

from datetime import date

import pytest

from app.rag.revision_conflict import revised_fact
from app.retrieval.models import RetrievalHit
from tests.integration.test_revised_notice import _index_rent

_LOCAL = "生态林管护补助办法"
_TITLE = "兰津市" + _LOCAL
_ISSUED = f"兰津市人民政府关于印发《{_TITLE}》的通知"
_EDITION = "（2022年修订）"
_NUMBER = "兰林规〔2022〕7号"
_OLD = "2023年1月1日"
_NEW = "2024年7月1日"
_EVENT = f"施行日期推迟至{_NEW}。"
_QUESTIONS = ("什么时候开始适用？", "现在开始执行了吗？")


@pytest.mark.parametrize(
    "heading,subject,notice",
    [
        (_TITLE, "请问" + _LOCAL, f"《{_TITLE}》" + _EVENT),
        (_ISSUED, "请问" + _LOCAL, f"《{_TITLE}》" + _EVENT),
        (f"兰津市关于印发《{_LOCAL}》的通知", _LOCAL, f"《{_TITLE}》" + _EVENT),
        (_ISSUED, _TITLE, f"《{_LOCAL}》" + _EVENT),
        (_TITLE + _EDITION, _TITLE + "(2022年修订)", f"《{_TITLE}{_EDITION}》" + _EVENT),
        (f"《{_TITLE}》{_EDITION}", _TITLE, f"《{_TITLE}{_EDITION}》" + _EVENT),
    ],
)
async def test_implicit_start_preserves_notice_veto(
    app, client, auth_headers, heading, subject, notice
):
    await _prepare(app, client, auth_headers, heading, notice)
    for suffix in _QUESTIONS:
        answer = await _chat(client, auth_headers, subject + suffix)
        assert answer["refusal"] and "conflicting_evidence" in answer["refusal_reasons"]
        assert not answer["citations"]
        assert _OLD not in answer["answer"] and _NEW not in answer["answer"]


@pytest.mark.parametrize(
    "notice",
    [
        f"《河屿市{_LOCAL}》" + _EVENT,
        f"《{_TITLE}》申请截止日期推迟至{_NEW}。",
        f"《{_TITLE}》施行日期调整为{_NEW}的说法不属实。",
        f"《{_TITLE}》施行日期不作调整。",
        f"《{_TITLE}》施行日期不变，仍自{_OLD}起施行。",
    ],
)
async def test_implicit_start_preserves_controls(app, client, auth_headers, notice):
    await _prepare(app, client, auth_headers, _ISSUED, notice)
    for suffix in _QUESTIONS:
        answer = await _chat(client, auth_headers, f"《{_TITLE}》" + suffix)
        assert not answer["refusal"] and _OLD in answer["answer"]
        assert {c["document_id"] for c in answer["citations"]} == {"rent-0"}


async def _prepare(app, client, headers, heading, notice):
    docs = [
        (heading, _NUMBER, date(2022, 5, 1), f"第十条 本办法自{_OLD}起施行。"),
        ("情况说明", None, date(2024, 3, 1), notice),
    ]
    await _index_rent(app, client, headers, docs)


async def _chat(client, headers, query):
    response = await client.post("/api/chat", headers=headers, json={"query": query})
    response.raise_for_status()
    answer = response.json()
    trace = (await client.get("/api/chat/traces/" + answer["trace_id"], headers=headers)).json()
    for channel in ("bm25_results_json", "vector_results_json"):
        assert {hit["document_id"] for hit in trace[channel]} == {"rent-0", "rent-1"}
    return answer


@pytest.mark.parametrize("form", ["起适用", "起试行", "起暂缓执行", "起不得执行"])
async def test_unresolved_date_never_overrides_direct_change(app, client, auth_headers, form):
    await _index_rent(
        app,
        client,
        auth_headers,
        [
            (_TITLE, _NUMBER, date(2022, 5, 1), f"第十条 本办法自{_OLD}{form}。"),
            ("情况说明", None, date(2024, 3, 1), f"《{_TITLE}》" + _EVENT),
        ],
    )
    for suffix in _QUESTIONS:
        answer = await _chat(client, auth_headers, _TITLE + suffix)
        assert answer["refusal"] and "conflicting_evidence" in answer["refusal_reasons"]
        assert not answer["citations"] and _OLD not in answer["answer"]


@pytest.mark.parametrize(
    "body,meta,expected",
    [
        (f"《{_LOCAL}》" + _EVENT, {}, True),
        (f"《{_LOCAL}》" + _EVENT, {"source_id": 2}, False),
        (f"《{_LOCAL}》" + _EVENT, {"city": "河屿市"}, False),
        (f"《{_LOCAL}》" + _EVENT, {"attachment_id": 1}, False),
        (f"《{_LOCAL}》施行日期调整为{_NEW}的说法不属实。", {}, False),
        (f"《{_TITLE}》施行日期调整为{_NEW}的说法不属实。《{_TITLE}》" + _EVENT, {}, True),
        (f"《{_TITLE}》施行日期待定。", {}, True),
        (f"《{_TITLE}（2023年修订）》" + _EVENT, {}, False),
        (f"《{_TITLE}》（2023年修订）" + _EVENT, {}, False),
        (f"《{_TITLE}》（2022年修订）" + _EVENT, {}, True),
        (f"《{_TITLE}（2022年修订）》" + _EVENT, {}, True),
        (f"《{_TITLE}》(2022年修订)" + _EVENT, {}, True),
        (f"《{_TITLE}》申请截止日期待定。", {}, False),
    ],
)
def test_scope_and_version(body, meta, expected):
    fact = RetrievalHit(
        "a", "a", f"本办法自{_OLD}起施行。", _TITLE + _EDITION, "", 1.0, metadata={"source_id": 1}
    )
    notice = RetrievalHit("b", "b", body, "情况说明", "", 1.0, metadata={"source_id": 1, **meta})
    for suffix in _QUESTIONS:
        for pool in [(fact, notice), (notice, fact)]:
            assert revised_fact(_TITLE + suffix, [fact], pool) is expected


@pytest.mark.parametrize(
    "sibling",
    [
        "河屿市" + _LOCAL,
        f"关于印发《河屿市{_LOCAL}》的通知",
        f"《河屿市{_LOCAL}》（试行）",
        _TITLE + "（2023年修订）",
    ],
)
def test_omitted_city_does_not_select_between_policies(sibling):
    meta = {"source_id": 1}
    fact = RetrievalHit("a", "a", f"本办法自{_OLD}起施行。", _ISSUED, "", 1.0, metadata=meta)
    other = RetrievalHit("c", "c", fact.content, sibling, "", 1.0, metadata=meta)
    notice = RetrievalHit("b", "b", f"《{_LOCAL}》" + _EVENT, "情况说明", "", 1.0, metadata=meta)
    for suffix in _QUESTIONS:
        for pool in [(fact, notice, other), (other, notice, fact)]:
            assert not revised_fact(_TITLE + suffix, [fact], pool)
