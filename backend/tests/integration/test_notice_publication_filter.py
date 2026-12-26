"""Publication metadata must not hide notices affecting the named policy."""

from datetime import date

import pytest

from app.models import Document, Source
from app.retrieval.analysis import RetrievalQueryAnalyzer

TITLE = "甲市老旧渔船更新补助办法"
OLD = "2024年1月1日"


@pytest.mark.parametrize("year", ["2024", "2024年"])
@pytest.mark.parametrize(
    "question",
    [
        "之前发布的《{}》自什么时候起施行？",
        "以前发布的《{}》施行日期是哪天？",
        "之前发布的《{}》何时施行？",
    ],
)
@pytest.mark.parametrize(
    "change",
    [
        "延期至2024年7月1日施行",
        "推迟至2024年7月1日施行",
        "的施行日期调整为2024年7月1日",
        "自即日起废止",
    ],
)
async def test_later_notice_prevents_obsolete_answer(
    app, client, auth_headers, year, question, change
):
    async with app.state.database.session_factory() as session:
        source = Source(
            source_key="notices",
            name="市政府",
            domain="example.gov",
            homepage_url="https://example.gov",
        )
        for i, (name, when, body) in enumerate(
            [
                (TITLE, date(2023, 12, 1), f"本办法自{OLD}起施行。"),
                ("关于调整有关工作的通知", date(2024, 3, 1), f"《{TITLE}》{change}。"),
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
            response = await client.post(f"/api/documents/{doc.id}/reindex", headers=auth_headers)
            response.raise_for_status()
    query = year + question.format(TITLE)
    response = await client.post("/api/chat", headers=auth_headers, json={"query": query})
    response.raise_for_status()
    result = response.json()
    assert result["refusal"] and OLD not in result["answer"] and not result["citations"], result[
        "answer"
    ]
    assert "conflicting_evidence" in result["refusal_reasons"]
    trace = (
        await client.get("/api/chat/traces/" + result["trace_id"], headers=auth_headers)
    ).json()
    for channel in ("bm25_results_json", "vector_results_json"):
        assert {h["document_id"] for h in trace[channel]} == {"record-0", "record-1"}


@pytest.mark.parametrize(
    "query",
    [
        "不要2024年以后发布的文件",
        "排除2024之前发布的办法",
        "《2020年之前发布的文件清理目录》",
        "2020年之前发布的《甲办法》有没有被2024年以后发布的公告废止",
        "2020年之前发布的政策和2024年以后发布的通知",
        "2022年之前发布的政策还有效吗",
        "2022年前发布的政策是否失效",
        "2020年之前发布的文件在2026年以后发布的公告中是否被撤销",
    ],
)
def test_no_inferred_year_restriction_on_ambiguous_queries(query):
    explicit = {"publish_date_gte": "2018-05-01"}
    result = RetrievalQueryAnalyzer().analyze(query, explicit)
    assert result.inferred_filters == {}
    assert result.applied_filters == explicit


@pytest.mark.parametrize(
    "query",
    [
        "2021年以后发布的政策和2024年之前发布的通知",
        "2021年以后发布的限额和2024年之前发布的通知",
        "2021年之前发布的政策，限2024年以后发布的文件",
        "2021年之后发布的和2023年之后发布的文件",
    ],
)
def test_distinct_or_impossible_windows_are_not_combined(query):
    assert not RetrievalQueryAnalyzer().analyze(query).inferred_filters


@pytest.mark.parametrize(
    "template", ["{t}（{b}发布的）", "{b}发布的，{t}", "{b}发布的文件里，{t}", "{t}是{b}发布的，"]
)
async def test_unquoted_policy(app, client, auth_headers, template):
    async with app.state.database.session_factory() as session:
        source = Source(
            source_key="notices",
            name="市政府",
            domain="example.gov",
            homepage_url="https://example.gov",
        )
        for i, (name, when, body) in enumerate(
            [
                (TITLE, date(2023, 12, 1), f"本办法自{OLD}起执行。"),
                (
                    "关于调整有关工作的通知",
                    date(2024, 3, 1),
                    f"《{TITLE}》延期至2024年7月1日起执行。",
                ),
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
            response = await client.post(f"/api/documents/{doc.id}/reindex", headers=auth_headers)
            response.raise_for_status()
    for boundary in ("2024年之前", "2024年以前", "2024之前", "2024以前"):
        for phrase in ("什么时候开始执行", "从哪天起实行", "何时执行"):
            query = template.format(b=boundary, t=TITLE) + phrase + "？"
            response = await client.post("/api/chat", headers=auth_headers, json={"query": query})
            response.raise_for_status()
            result = response.json()
            assert (
                result["refusal"] and OLD not in result["answer"] and not result["citations"]
            ), result["answer"]
            assert "conflicting_evidence" in result["refusal_reasons"]
            trace = (
                await client.get("/api/chat/traces/" + result["trace_id"], headers=auth_headers)
            ).json()
            for channel in ("bm25_results_json", "vector_results_json"):
                assert {h["document_id"] for h in trace[channel]} == {"record-0", "record-1"}


def test_title_matching_tracks_current_snapshot_and_keeps_explicit_filters(tmp_path):
    from app.bm25 import BM25Document, BM25Index

    index = BM25Index()
    query = f"2024年之前发布的{TITLE}从哪天算起？"
    analyzer = RetrievalQueryAnalyzer(index.mentions_title)
    inferred = {"publish_date_lte": "2023-12-31"}
    assert analyzer.analyze(query).applied_filters == inferred
    index.rebuild([BM25Document("c", "d", "《" + TITLE + "》", "正文", "https://example.gov", {})])
    assert analyzer.analyze(query).applied_filters == {}
    assert analyzer.analyze(query, inferred).applied_filters == inferred
    assert analyzer.analyze("2024年之前发布的老旧渔船政策").applied_filters == inferred
    snapshot = tmp_path / "index.json"
    index.save(snapshot)
    assert BM25Index.load(snapshot).mentions_title(query.replace("老旧", "老 旧"))
    index.rebuild([])
    assert analyzer.analyze(query).applied_filters == inferred


@pytest.mark.parametrize(
    "indexed,asked",
    [
        (f"关于印发《{TITLE}》的通知", TITLE),
        (TITLE + "（试行）", TITLE),
        (TITLE, TITLE.removeprefix("甲市")),
        (f"关于印发《{TITLE}（试行）》的通知", TITLE.removeprefix("甲市")),
    ],
)
def test_named_instruments_preserve_notice_recall(indexed, asked):
    from app.bm25 import BM25Document, BM25Index

    index = BM25Index()
    index.rebuild([BM25Document("c", "d", indexed, "正文", "https://example.gov", {})])
    analyzer = RetrievalQueryAnalyzer(index.mentions_title)
    for phrasing in ("何时执行", "什么时候开始适用", "已经开始执行了吗"):
        query = f"2024年以前发布的{asked}{phrasing}？"
        assert not analyzer.analyze(query).applied_filters
        exact = {"publish_date_lte": "2023-12-31"}
        assert analyzer.analyze(query, exact).applied_filters == exact


@pytest.mark.parametrize("title", ["通知", "办法", "公告", "文件", "管理办法", "实施细则"])
def test_generic_snapshot_titles_do_not_cancel_year_filter(title):
    from app.bm25 import BM25Document, BM25Index

    index = BM25Index()
    index.rebuild([BM25Document("c", "d", title, "正文", "https://example.gov", {})])
    query = f"2024以后发布的渔船补助{title}有哪些？"
    assert RetrievalQueryAnalyzer(index.mentions_title).analyze(query).applied_filters == {
        "publish_date_gte": "2025-01-01"
    }


async def _index_publications(app, client, auth_headers, records):
    async with app.state.database.session_factory() as session:
        source = Source(
            source_key="years",
            name="政府",
            domain="example.gov",
            homepage_url="https://example.gov",
        )
        for key, title, when, body in records:
            doc = Document(
                document_id=key,
                title=title,
                source=source,
                content=body,
                source_url=f"https://example.gov/{key}",
                publish_date=when,
                final_status="approved",
            )
            session.add(doc)
            await session.commit()
            (
                await client.post(f"/api/documents/{doc.id}/reindex", headers=auth_headers)
            ).raise_for_status()


async def _publication_answer(client, auth_headers, query, expected):
    response = await client.post("/api/chat", headers=auth_headers, json={"query": query})
    response.raise_for_status()
    result = response.json()
    trace = (
        await client.get("/api/chat/traces/" + result["trace_id"], headers=auth_headers)
    ).json()
    for channel in ("bm25_results_json", "vector_results_json"):
        assert {h["document_id"] for h in trace[channel]} == expected, (query, channel)
    return result


SUBJECT = "渔船更新补助办法"
REGIONAL = [
    (key, region + SUBJECT, when, f"每艘渔船更新补助标准为{amount}万元。")
    for key, region, when, amount in [
        ("a", "甲市", date(2021, 12, 31), 6),
        ("b", "乙市", date(2022, 1, 1), 7),
        ("c", "丙县", date(2024, 1, 1), 9),
    ]
]


@pytest.mark.parametrize("suffix", ["", "年"])
async def test_regional_publication_window(app, client, auth_headers, suffix):
    await _index_publications(app, client, auth_headers, REGIONAL)
    for year, boundary, expected, amount in [
        (2023, "以后", {"c"}, "9万元"),
        (2022, "以前", {"a"}, "6万元"),
        (2024, "以后", set(), None),
        (2021, "之前", set(), None),
    ]:
        for question in ["有哪些", "中，每艘渔船更新补助标准是多少"]:
            query = f"{year}{suffix}{boundary}发布的{SUBJECT}{question}？"
            result = await _publication_answer(client, auth_headers, query, expected)
            assert result["refusal"] == (not expected), (query, result["answer"])
            assert {c["document_id"] for c in result["citations"]} == expected, query
            if amount and "多少" in question:
                assert amount in result["answer"]


async def test_single_regional_policy_still_respects_list_window(app, client, auth_headers):
    await _index_publications(app, client, auth_headers, REGIONAL[:1])
    for question in [
        f"{SUBJECT}有哪些",
        f"各地{SUBJECT}",
        f"《甲市{SUBJECT}》有哪些",
        f"甲市{SUBJECT}清单",
    ]:
        result = await _publication_answer(
            client, auth_headers, f"2024年以后发布的{question}？", set()
        )
        assert result["refusal"] and not result["citations"]


async def test_regional_policy_with_later_notices(app, client, auth_headers):
    records = [
        (key, region + SUBJECT, date(year, 12, 1), f"本办法自{OLD}起执行。")
        for key, region, year in [("a", "甲市", 2023), ("b", "乙市", 2024)]
    ] + [
        (
            "change-" + key,
            "关于调整有关工作的通知",
            date(2025, 3, 1),
            f"《{region}{SUBJECT}》延期至2025年7月1日起执行。",
        )
        for key, region in [("a", "甲市"), ("b", "乙市")]
    ]
    await _index_publications(app, client, auth_headers, records)
    for year in ["2024", "2024年"]:
        for title in [SUBJECT, "甲市" + SUBJECT, f"《甲市{SUBJECT}》"]:
            query = f"{year}之前发布的，{title}何时执行？"
            result = await _publication_answer(client, auth_headers, query, {"a", "change-a"})
            assert result["refusal"] and OLD not in result["answer"] and not result["citations"]
        query = f"{year}之前发布的{SUBJECT}有哪些？"
        result = await _publication_answer(client, auth_headers, query, {"a"})
        assert {c["document_id"] for c in result["citations"]} == {"a"}
