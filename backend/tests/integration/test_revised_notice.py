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


@pytest.mark.parametrize(
    "change",
    [
        "第三条规定的补助标准由5万元调整为8万元。",
        "第三条中的“5万元”修改为“8万元”。",
        "第三条修改为：“每艘补助标准为8万元。”",
        "规定的补助标准提高到每艘8万元。",
        "的补助标准由每艘5万元提高至8万元。",
        "作如下修改：每艘补助标准改为8万元。",
        "每艘补助标准现为8万元。",
        "的补助标准上调为人民币8万元。",
        "第三条所列的每艘补助由5万元改为8万元。",
        "的补助标准经研究确定为8万元。",
    ],
)
async def test_amount_evidence_diff(app, client, auth_headers, change):
    await test_later_notice_vetoes_old_fact(
        "amount",
        "每艘补助标准为5万元。",
        change,
        "5万元",
        ["每艘补助标准是多少", "每艘补助金额是多少", "每艘补助标准为多少元"],
        app,
        client,
        auth_headers,
    )


@pytest.mark.parametrize(
    "change",
    [
        "第五条规定的申请截止日期延至2024年9月30日。",
        "的申请受理时间延长至2024年9月30日。",
        "申请期限调整到2024年9月30日。",
        "第五条改为：受理申请至2024年9月30日止。",
        "规定的申报期限延后至2024年9月30日。",
        "的申请截止日期为2024年9月30日。",
        "申请截止时间现为2024年9月30日。",
        "规定的申请截止日期，现延长至2024年9月30日。",
        "第五条申报期限，由2024年3月31日延至2024年9月30日。",
        "申请截止时间，经研究决定，调整为2024年9月30日。",
    ],
)
async def test_deadline_evidence_diff(app, client, auth_headers, change):
    await test_later_notice_vetoes_old_fact(
        "deadline",
        "申请截止日期为2024年3月31日。",
        change,
        "2024年3月31日",
        ["申请截止日期是哪天", "申请什么时候截止"],
        app,
        client,
        auth_headers,
    )


async def test_execution_evidence_diff(app, client, auth_headers):
    await test_later_notice_vetoes_old_fact(
        "execution",
        "本办法自2024年1月1日起执行。",
        "延期至2024年7月1日起执行。",
        "2024年1月1日",
        [
            "到底哪天开始适用",
            "是哪天开始适用的",
            "开始适用的日期是哪天",
            "（2024年之前发布的）哪天开始适用",
            "何时开始适用",
            "现在开始执行了吗",
            "什么时候开始",
            "什么时候启用",
            "什么时候开始执行",
            "从哪天起实行",
            "到底哪天启用",
            "何时执行",
        ],
        app,
        client,
        auth_headers,
    )


@pytest.mark.parametrize(
    "issued,update",
    [
        (date(2022, 1, 1), "的补助标准由3万元调整为5万元。"),
        (date(2024, 2, 1), "的补助标准调整为8万元的说法不属实。"),
        (date(2024, 2, 1), "的补助标准拟调整为8万元。"),
        (date(2024, 2, 1), "第三条补助标准调整至8万元，该说法不属实。"),
        (date(2024, 2, 1), "的补助标准提高到8万元，系谣言。"),
        (date(2024, 2, 1), "的申请截止日期延长至2024年9月30日。"),
    ],
)
async def test_non_conflicting_notification_keeps_supported_answer(
    app, client, auth_headers, issued, update
):
    async with app.state.database.session_factory() as session:
        source = Source(
            source_key="native",
            name="市政府",
            domain="example.gov",
            homepage_url="https://example.gov",
            official_status="official",
        )
        for i, (name, when, content) in enumerate(
            [
                (TITLE, date(2023, 12, 1), "每艘补助标准为5万元。"),
                ("调整通知", issued, f"《{TITLE}》{update}"),
            ]
        ):
            doc = Document(
                document_id=f"doc-{i}",
                title=name,
                publish_date=when,
                source=source,
                content=content,
                source_url=f"https://example.gov/{i}",
                final_status="approved",
            )
            session.add(doc)
            await session.commit()
            (
                await client.post(f"/api/documents/{doc.id}/reindex", headers=auth_headers)
            ).raise_for_status()
    response = await client.post(
        "/api/chat", headers=auth_headers, json={"query": TITLE + "每艘补助标准是多少？"}
    )
    response.raise_for_status()
    answer = response.json()
    assert not answer["refusal"] and "5万元" in answer["answer"]
    assert any("5万元" in cite["quote"] for cite in answer["citations"])
