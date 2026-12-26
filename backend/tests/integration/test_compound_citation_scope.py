"""A later challenge may not be in the subset selected as positive evidence."""

from datetime import date

import pytest

from .test_notice_publication_filter import _index_publications

CITY = "湖川市"
NAME = "水土保持补助办法"
TITLE = CITY + NAME
BODY = (
    "每户水土保持补助标准为3200元。申请截止日期为2023年10月15日。"
    "第七条 本办法自2023年1月1日起施行。"
)
QUERY = f"2024年以前发布的《{TITLE}》有哪些？请列出补助标准、申请截止日期和施行日期。"


@pytest.mark.parametrize(
    "change",
    [
        "",
        "每户水土保持补助标准由3200元调整为4200元。",
        "申请截止日期由2023年10月15日延长至2025年2月3日。",
        "施行日期推迟至2024年9月1日。",
    ],
)
@pytest.mark.parametrize("short", [False, True])
async def test_compound_quote_does_not_reinstate_disputed_facts(
    app, client, auth_headers, change, short
):
    docs = [("a", TITLE, date(2022, 1, 1), BODY), ("b", "邻川市" + NAME, date(2024, 1, 1), BODY)]
    if change:
        docs.append(("n", "情况说明", date(2024, 3, 1), f"《{NAME if short else TITLE}》" + change))
    meta = {
        key: dict(city="邻川市" if key == "b" else CITY, issuing_authority="市人民政府")
        for key, *_ in docs
    }
    await _index_publications(app, client, auth_headers, docs, metadata=meta)
    response = await client.post("/api/chat", headers=auth_headers, json={"query": QUERY})
    response.raise_for_status()
    result = response.json()
    trace = (
        await client.get("/api/chat/traces/" + result["trace_id"], headers=auth_headers)
    ).json()
    for lane in ("bm25_results_json", "vector_results_json", "final_context_json"):
        assert {row["document_id"] for row in trace[lane]} == ({"a", "n"} if change else {"a"})
    if change:
        assert result["refusal"] and not result["citations"]
        assert all(v not in result["answer"] for v in ("3200元", "2023年10月15日", "2023年1月1日"))
    else:
        assert not result["refusal"]
        assert [(c["document_id"], c["quote"]) for c in result["citations"]] == [("a", BODY)]
        assert BODY in result["answer"]
