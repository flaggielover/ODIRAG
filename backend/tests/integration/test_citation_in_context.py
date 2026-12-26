"""Check that the fallback answer and its citation share the same intact sentence."""

from datetime import date

import pytest

from tests.integration.test_notice_publication_filter import _index_publications

_TITLE = "青湖市低碳出行补贴办法"
_PAYMENT = "每人低碳出行补贴标准为600元。"
_END = "申请截止日期为2024年2月29日。"
_START = "第七条 本办法自2023年6月1日起施行。"


@pytest.mark.parametrize(
    "question,expected",
    [
        ("申请什么时候截止？", _END),
        ("每人低碳出行补贴标准是多少？", _PAYMENT),
        ("什么时候开始适用？", _START),
    ],
)
@pytest.mark.parametrize("year", ["", "2024年以前发布的"])
async def test_grounding_keeps_only_the_requested_independent_fact(
    app, client, auth_headers, question, expected, year
):
    statements = [_END, _START, _PAYMENT]
    rows = [("a", _TITLE, date(2023, 5, 1), "".join(statements))]
    await _index_publications(
        app,
        client,
        auth_headers,
        rows,
        metadata={"a": {"city": "青湖市", "issuing_authority": "市人民政府"}},
    )
    response = await client.post(
        "/api/chat",
        headers=auth_headers,
        json={"query": f"{year}《{_TITLE}》{question}"},
    )
    response.raise_for_status()
    result = response.json()
    assert not result["refusal"]
    assert [(c["document_id"], c["quote"]) for c in result["citations"]] == [("a", expected)]
    assert expected in result["answer"]
    assert all(s not in result["answer"] for s in statements if s != expected)
