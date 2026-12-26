"""An unowned alias is a reason to keep the crop, never a positive source."""

from datetime import date

import pytest

from .test_compound_citation_scope import BODY, CITY, NAME, QUERY, TITLE
from .test_notice_publication_filter import _index_publications


@pytest.mark.parametrize(
    "note",
    [
        f"《{NAME}》施行日期推迟至2025年3月1日。《其他托育支持办法》延续。",
        f"《其他托育支持办法》延续。《{NAME}》每户水土保持补助标准由3200元调整为4200元。",
        f"经研究决定，《{NAME}》申请截止日期由2023年10月15日延长至2025年2月3日。",
        f"《{NAME}》原调整传闻不属实。本办法施行日期推迟至2025年3月1日。",
    ],
)
async def test_catalogue_ambiguity_must_not_unlock_all_three_facts(app, client, auth_headers, note):
    docs = [
        ("a", TITLE, date(2022, 1, 1), BODY),
        ("b", "邻川市" + NAME, date(2024, 1, 1), BODY),
        ("n", "情况说明", date(2024, 3, 1), note),
    ]
    meta = {
        key: dict(city="邻川市" if key == "b" else CITY, issuing_authority="市人民政府")
        for key, *_ in docs
    }
    await _index_publications(app, client, auth_headers, docs, metadata=meta)
    response = await client.post("/api/chat", headers=auth_headers, json={"query": QUERY})
    response.raise_for_status()
    result = response.json()
    assert result["refusal"] and not result["citations"]
    assert all(v not in result["answer"] for v in ("3200元", "2023年10月15日", "2023年1月1日"))
