"""Directly revised facts must not survive as unqualified answers (NEW-24/25)."""

from datetime import date

import pytest

from app.models import Document, Source

TITLE = "甲市老旧渔船更新补助办法"


@pytest.mark.parametrize(
    "kind,original,update,old,queries",
    [
        (
            "execution",
            "本办法自2024年1月1日起执行。",
            "延期至2024年7月1日起执行。",
            "2024年1月1日",
            ["从什么时候开始适用", "哪天启用", "什么时候开始", "现在开始执行了吗"],
        ),
        (
            "amount",
            "每艘补助标准为5万元。",
            "每艘补助标准由5万元调整为8万元。",
            "5万元",
            ["每艘补助标准是多少", "每艘补助金额是多少"],
        ),
        (
            "deadline",
            "申请截止日期为2024年3月31日。",
            "申请截止日期延长至2024年9月30日。",
            "2024年3月31日",
            ["申请截止日期是哪天", "申请什么时候截止"],
        ),
    ],
)
async def test_later_notice_vetoes_old_fact(
    kind, original, update, old, queries, app, client, auth_headers
):
    async with app.state.database.session_factory() as session:
        source = Source(
            source_key="notices",
            name="市政府",
            domain="example.gov",
            homepage_url="https://example.gov",
            official_status="official",
        )
        for i, (name, when, body) in enumerate(
            [
                (TITLE, date(2023, 12, 1), original),
                ("关于调整有关工作的通知", date(2024, 3, 1), f"《{TITLE}》{update}"),
            ]
        ):
            doc = Document(
                document_id=f"record-{i}",
                title=name,
                source=source,
                content=body,
                source_url=f"https://example.gov/{i}",
                publish_date=when,
                final_status="approved",
            )
            session.add(doc)
            await session.commit()
            (
                await client.post(f"/api/documents/{doc.id}/reindex", headers=auth_headers)
            ).raise_for_status()
    stale = []
    for suffix in queries:
        q = TITLE + suffix + "？"
        r = await client.post("/api/chat", headers=auth_headers, json={"query": q})
        r.raise_for_status()
        a = r.json()
        tr = (await client.get("/api/chat/traces/" + a["trace_id"], headers=auth_headers)).json()
        docs = [
            [v["document_id"] for v in tr[c]] for c in ("bm25_results_json", "vector_results_json")
        ]
        assert all(set(z) == {"record-0", "record-1"} for z in docs)
        if not (
            a["refusal"]
            and not a["citations"]
            and old not in a["answer"]
            and "conflicting_evidence" in a["refusal_reasons"]
        ):
            stale.append((suffix, a["answer"]))
    assert not stale, (kind, stale)
