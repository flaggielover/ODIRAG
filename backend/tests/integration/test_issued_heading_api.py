"""The heading veto alone may not suppress otherwise well supported answers."""

from datetime import date
from itertools import product

import pytest

from app.models import Document, Source

TITLE = "甲市老旧渔船更新补助办法"
NUMBER = "甲农规〔2023〕5号"
BODY = "第三条 每艘补助标准为5万元。第四条 补助对象为甲市登记的渔船所有人。"


@pytest.mark.parametrize(
    "heading,catalogue,conflict",
    [
        (NUMBER, NUMBER, False),
        (NUMBER, "甲农规〔2023〕05号", False),
        (NUMBER, "甲农规〔2023〕第5号", False),
        (NUMBER, "甲农规〔2023〕5号、甲财规〔2023〕3号", False),
        (NUMBER, "文号：甲农规〔2023〕5号", False),
        (NUMBER, "甲农规〔2023〕5号文", False),
        ("政府令第12号", "甲市人民政府令第12号", False),
        ("乙农规〔2023〕5号", NUMBER, True),
        ("甲农规〔2023〕6号", NUMBER, True),
        ("甲农规〔2022〕5号", NUMBER, True),
    ],
)
async def test_heading_veto_is_not_a_raw_key_comparison(
    app, client, auth_headers, heading, catalogue, conflict
):
    async with app.state.database.session_factory() as session:
        source = Source(
            source_key="port",
            name="甲市政府",
            domain="example.gov",
            homepage_url="https://example.gov",
            official_status="official",
        )
        doc = Document(
            document_id="boat",
            title=f"{TITLE}（{heading}）",
            document_number=catalogue,
            city="甲市",
            content=BODY,
            source=source,
            source_url="https://example.gov/boat",
            publish_date=date(2023, 1, 1),
            final_status="approved",
        )
        session.add(doc)
        await session.commit()
        response = await client.post(f"/api/documents/{doc.id}/reindex", headers=auth_headers)
        response.raise_for_status()
    errors = []
    for prefix, (field, value) in product(
        ("2024年以前发布的", "2024以前发布的", ""),
        [("每艘补助标准是多少", "5万元"), ("补助对象是谁", "渔船所有人")],
    ):
        query = prefix + TITLE + field + "？"
        response = await client.post("/api/chat", headers=auth_headers, json={"query": query})
        response.raise_for_status()
        data = response.json()
        if conflict:
            ok = data["refusal"] and not data["citations"] and value not in data["answer"]
        else:
            ok = (
                not data["refusal"]
                and value in data["answer"]
                and {c["document_id"] for c in data["citations"]} == {"boat"}
            )
        if not ok:
            errors.append((query, data["answer"], data["refusal_reasons"]))
    assert not errors, errors
