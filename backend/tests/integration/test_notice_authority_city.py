"""Public API probes for a short official title with jurisdiction metadata."""

from datetime import date
from itertools import product

import pytest

from app.models import Document, Source

NAME = "育苗大棚改造补贴办法"
CITY = "兰溪市"
NUMBER = "兰农规〔2022〕8号"
OTHER = "河农规〔2022〕8号"
PRICE = "每户育苗大棚改造补贴标准为4800元。"
LIMIT = "申请截止日期为2024年3月31日。"
EDIT = "每户育苗大棚改造补贴标准由4800元调整为7800元，申请截止日期延长至2024年9月30日。"


async def _load(app, client, headers, title, change):
    rows = [("a", title, NUMBER, CITY, 2022, PRICE + LIMIT)]
    if change:
        rows.append(("n", "关于调整有关事项的通知", None, None, 2025, change + EDIT))
    async with app.state.database.session_factory() as session:
        source = Source(
            source_key="city",
            name="市政府",
            domain="example.gov",
            homepage_url="https://example.gov",
            official_status="official",
        )
        for key, heading, number, city, year, body in rows:
            doc = Document(
                document_id=key,
                title=heading,
                document_number=number,
                city=city,
                content=body,
                source=source,
                source_url=f"https://example.gov/{key}",
                publish_date=date(year, 1, 1),
                final_status="approved",
            )
            session.add(doc)
            await session.commit()
            (
                await client.post(f"/api/documents/{doc.id}/reindex", headers=headers)
            ).raise_for_status()


@pytest.mark.parametrize(
    "heading,change,conflict",
    [
        (NAME, f"《{CITY}{NAME}》", True),
        (NAME, f"《{CITY}{NAME}》（{NUMBER}）", True),
        (NAME, f"《河塘市{NAME}》", False),
        (NAME, f"河塘市{NAME}", False),
        (NAME, f"《{CITY}{NAME}》（{OTHER}）", False),
        (NAME, f"依据{CITY}{NAME}", False),
        (f"《{NAME}》（{OTHER}）", "", True),
        (f"{NAME}（{OTHER}）", "", True),
        (f"{OTHER} 《{NAME}》", "", True),
        (f"《{NAME}》（兰农规【２０２２】８号）", "", False),
    ],
)
async def test_short_title_on_official_document(
    app, client, auth_headers, heading, change, conflict
):
    await _load(app, client, auth_headers, heading, change)
    fields = [("每户育苗大棚改造补贴标准是多少", "4800元"), ("申请什么时候截止", "2024年3月31日")]
    errors = []
    for prefix, (field, old) in product((NUMBER, f"文件（{NUMBER}）"), fields):
        query = prefix + field + "？"
        response = await client.post("/api/chat", headers=auth_headers, json={"query": query})
        response.raise_for_status()
        data = response.json()
        trace = await client.get("/api/chat/traces/" + data["trace_id"], headers=auth_headers)
        trace.raise_for_status()
        for route in ("bm25_results_json", "vector_results_json"):
            assert {h["document_id"] for h in trace.json()[route]} == (
                {"a", "n"} if change else {"a"}
            )
        if conflict:
            correct = (
                data["refusal"]
                and not data["citations"]
                and old not in data["answer"]
                and "conflicting_evidence" in data["refusal_reasons"]
            )
        else:
            correct = (
                not data["refusal"]
                and old in data["answer"]
                and {c["document_id"] for c in data["citations"]} == {"a"}
            )
        if not correct:
            errors.append((query, data["refusal_reasons"], data["answer"]))
    assert not errors, errors
