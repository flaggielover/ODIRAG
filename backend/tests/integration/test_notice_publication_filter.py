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


async def _index_publications(app, client, auth_headers, records, *, metadata=None):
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
                **(metadata or {}).get(key, {}),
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


@pytest.mark.parametrize(
    ("title", "body"),
    [
        ("丙县" + SUBJECT, f"参照《甲市{SUBJECT}》制定本办法。每艘渔船更新补助标准为9万元。"),
        (f"关于学习《甲市{SUBJECT}》的通知", "丙县每艘渔船更新补助标准为9万元。"),
    ],
)
async def test_incidental_reference_may_challenge_but_not_supply_amount(
    app, client, auth_headers, title, body
):
    # Register the citing document first to catch order-dependent reference indexes.
    await _index_publications(
        app,
        client,
        auth_headers,
        [("x", title, date(2025, 1, 1), body), REGIONAL[0], REGIONAL[2]],
    )
    for boundary in ("2023之前", "2023年之前"):
        query = f"{boundary}发布的{SUBJECT}中，每艘渔船更新补助标准是多少？"
        result = await _publication_answer(client, auth_headers, query, {"a", "x"})
        assert not result["refusal"] and "6万元" in result["answer"]
        assert "9万元" not in result["answer"]
        assert [c["document_id"] for c in result["citations"]] == ["a"]


@pytest.mark.parametrize("include_original", [True, False])
async def test_empty_named_window_never_falls_back_to_sibling_or_reference(
    app, client, auth_headers, include_original
):
    records = [
        REGIONAL[2],
        (
            "n",
            f"关于修改《甲市{SUBJECT}》的通知",
            date(2025, 1, 1),
            "每艘渔船更新补助标准调整为8万元。",
        ),
    ]
    if include_original:
        records.append(REGIONAL[0])
    await _index_publications(app, client, auth_headers, records)
    for boundary in ("2023以后", "2023年以后"):
        for subject in ("甲市" + SUBJECT, f"《甲市{SUBJECT}》"):
            for question in ("中，每艘渔船更新补助标准是多少", "有哪些"):
                query = f"{boundary}发布的{subject}{question}？"
                result = await _publication_answer(client, auth_headers, query, set())
                assert result["refusal"] and not result["citations"]


@pytest.mark.parametrize("sibling", [True, False])
async def test_unquoted_notice_survives_even_with_a_distractor(app, client, auth_headers, sibling):
    target = "甲市" + SUBJECT
    distraction = (
        REGIONAL[2]
        if sibling
        else ("x", f"关于学习《{target}》的通知", date(2024, 1, 1), "请及时宣传政策。")
    )
    records = [
        ("n", "关于调整有关工作的通知", date(2024, 1, 1), f"{target}延期至2025年7月1日起执行。"),
        distraction,
        ("a", target, date(2022, 1, 1), f"本办法自{OLD}起执行。"),
    ]
    await _index_publications(app, client, auth_headers, records)
    expected = {"a", "n"} if sibling else {"a", "n", "x"}
    for boundary in ("2023之前", "2023年之前"):
        for verb in ("执行", "施行"):
            query = f"{boundary}发布的《{target}》何时{verb}？"
            result = await _publication_answer(client, auth_headers, query, expected)
            assert result["refusal"] and "conflicting_evidence" in result["refusal_reasons"]
            assert OLD not in result["answer"] and not result["citations"]


@pytest.mark.parametrize("cited", ["a", "x"])
async def test_reference_excluded_from_generation_and_citations(cited):
    from app.llm import AnswerResult
    from tests.unit.test_chat_grounding import _service

    title = "甲市" + SUBJECT
    amount = "每艘渔船更新补助标准为5万元。"
    service = await _service(
        AnswerResult(answer=amount, cited_chunk_ids=[cited]),
        documents=[
            ("a", amount, title, "https://example.gov/a"),
            (
                "x",
                "丙县每艘渔船更新补助标准为9万元。",
                f"关于学习《{title}》的通知",
                "https://example.gov/x",
            ),
        ],
    )
    query = f"2027之前发布的{SUBJECT}中，每艘渔船更新补助标准是多少？"
    result = await service.answer(query)
    assert set(result.evidence_sufficiency.supported_chunk_ids) == {"a", "x"}
    assert service.orchestrator.calls == 1
    assert [hit["chunk_id"] for hit in service.orchestrator.contexts[0]] == ["a"]
    assert "9万元" not in str(service.orchestrator.contexts)
    assert result.selected_context_chunk_ids == ("a",)
    assert result.refusal == (cited == "x")
    assert [c.chunk_id for c in result.citations] == (["a"] if cited == "a" else [])


async def test_only_reference_passes_explicit_filter_never_calls_generation():
    from app.llm import AnswerResult
    from tests.unit.test_chat_grounding import _service

    title = "甲市" + SUBJECT
    amount = "每艘渔船更新补助标准为5万元。"
    service = await _service(
        AnswerResult(answer=amount, cited_chunk_ids=["x"]),
        documents=[
            ("a", amount, title, "https://example.gov/a"),
            ("x", amount, f"关于学习《{title}》的通知", "https://example.gov/x"),
        ],
    )
    query = f"2027之前发布的{SUBJECT}中，每艘渔船更新补助标准是多少？"
    result = await service.answer(query, explicit_filters={"document_id": "document-x"})
    assert {h.document_id for h in result.retrieval_trace.final_results} == {"document-x"}
    assert result.refusal and not result.citations and service.orchestrator.calls == 0


async def test_reference_does_not_reinstate_policy_excluded_by_grounding():
    from dataclasses import replace

    from app.llm import AnswerResult
    from tests.unit.test_chat_grounding import _service

    title = "甲市" + SUBJECT
    amount = "每艘渔船更新补助标准为5万元。"
    service = await _service(
        AnswerResult(answer=amount, cited_chunk_ids=["a"]),
        documents=[
            ("a", amount, title, "https://example.gov/a"),
            ("x", amount, f"关于修改《{title}》的决定", "https://example.gov/x"),
        ],
    )
    query = f"2027之前发布的{SUBJECT}中，每艘渔船更新补助标准是多少？"
    trace = await service.retrieval_engine.search(query)
    hits = [
        replace(
            hit,
            metadata={
                **hit.metadata,
                "policy_key": "shared",
                "publish_date": "2022-01-01" if hit.chunk_id == "a" else "2026-02-01",
            },
        )
        for hit in trace.final_results
    ]
    first = service.grounding.assess(query, hits)
    assert first.sufficient and first.outdated and [c.chunk_id for c in first.citations] == ["x"]
    selected = service._ground_publication(query, trace, hits)
    assert not selected.sufficient and selected.outdated == first.outdated
    assert not selected.citations


RENT = "创业场租补贴办法"
YUN = "云岚市" + RENT
NUMBER = "云人社〔2021〕36号"
RENT_QUESTION = "每户创业场租补贴标准是多少？"
RENT_META = {
    "a": {"city": "云岚市", "document_number": NUMBER},
    "b": {"city": "金梧市", "document_number": "金人社〔2021〕36号"},
    "v": {"city": "云岚市", "document_number": "云人社〔2022〕41号"},
}


@pytest.mark.parametrize("title", [RENT, f"{YUN}（{NUMBER}）", f"{NUMBER} 《{YUN}》"])
async def test_name_and_exact_issuer_resolve_independently(app, client, auth_headers, title):
    records = [
        ("a", title, date(2021, 5, 1), "每户创业场租补贴标准为3600元。"),
        ("b", RENT, date(2021, 5, 1), "每户创业场租补贴标准为7800元。"),
    ]
    await _index_publications(app, client, auth_headers, records, metadata=RENT_META)
    for when in ("2024以前发布的", "2024年以前发布的"):
        for name in (YUN, f"《{YUN}》", f"《{RENT}》（云人社【2021】36号）", NUMBER):
            result = await _publication_answer(
                client, auth_headers, when + name + RENT_QUESTION, {"a"}
            )
            assert not result["refusal"] and "3600元" in result["answer"]
            assert [c["document_id"] for c in result["citations"]] == ["a"]


@pytest.mark.parametrize("when", [None, date(2021, 5, 1)])
async def test_year_in_number_never_supplies_missing_publication_date(
    app, client, auth_headers, when
):
    records = [
        ("a", YUN, when, "每户创业场租补贴标准为3600元。"),
        ("v", YUN, date(2022, 7, 1), "每户创业场租补贴标准为6500元。"),
        ("b", "金梧市" + RENT, date(2021, 1, 1), "每户创业场租补贴标准为7800元。"),
    ]
    await _index_publications(app, client, auth_headers, records, metadata=RENT_META)
    for name in (f"《{YUN}》（{NUMBER}）", f"文件（{NUMBER}）", NUMBER):
        query = f"2024年以前发布的{name}{RENT_QUESTION}"
        expected = {"a"} if when else set()
        result = await _publication_answer(client, auth_headers, query, expected)
        assert {c["document_id"] for c in result["citations"]} == expected
        assert result["refusal"] == (not expected)
    wrong = f"2024以前发布的《{YUN}》（金人社〔2021〕36号）{RENT_QUESTION}"
    assert (await _publication_answer(client, auth_headers, wrong, set()))["refusal"]


@pytest.mark.parametrize("published", [None, date(2025, 1, 1)])
async def test_full_document_number_alone_links_a_postponement(
    app, client, auth_headers, published
):
    records = [
        ("n", "关于调整有关事项的通知", published, f"（{NUMBER}）施行日期推迟至2026年1月1日。"),
        ("a", YUN, date(2021, 5, 1), "本办法自2024年6月1日起施行。"),
    ]
    await _index_publications(app, client, auth_headers, records, metadata=RENT_META)
    for when in ("2024以前发布的", "2024年以前发布的"):
        result = await _publication_answer(
            client, auth_headers, f"{when}《{YUN}》何时施行？", {"a", "n"}
        )
        assert result["refusal"] and "conflicting_evidence" in result["refusal_reasons"]
        assert not result["citations"] and "2024年6月1日" not in result["answer"]


async def test_reference_only_in_body_is_never_a_numbered_original(app, client, auth_headers):
    records = [
        (
            "x",
            "创业场租实施方案",
            date(2022, 5, 1),
            f"参照{YUN}（{NUMBER}），本区每户创业场租补贴标准为9000元。",
        ),
    ]
    await _index_publications(app, client, auth_headers, records)
    for name in (YUN, f"《{YUN}》", NUMBER, f"文件（{NUMBER}）"):
        result = await _publication_answer(
            client, auth_headers, f"2024年以前发布的{name}{RENT_QUESTION}", set()
        )
        assert result["refusal"] and not result["citations"]


async def test_effective_window_is_not_a_publication_window(app, client, auth_headers):
    await _index_publications(
        app,
        client,
        auth_headers,
        [
            ("a", YUN, date(2021, 5, 1), "本办法自2024年6月1日起施行。"),
        ],
    )
    for when in ("2023以后施行的", "2023年以后施行的", "2023以后执行的"):
        result = await _publication_answer(
            client, auth_headers, f"{when}《{YUN}》何时施行？", {"a"}
        )
        assert not result["refusal"] and "2024年6月1日" in result["answer"]


@pytest.mark.parametrize(
    "heading",
    [
        f"金人社〔2021〕36号 《{YUN}》",
        f"《{YUN}》（金人社〔2021〕36号）",
        f"{YUN}（金人社〔2021〕36号）",
        f"《{YUN}》（金人社【２０２１】３６号）",
    ],
)
async def test_inconsistent_owner_never_borrows_publication_or_subject(
    app, client, auth_headers, heading
):
    rows = [
        ("a", heading, date(2021, 1, 1), "每户创业场租补贴标准为3600元。"),
        ("b", "金梧市" + RENT, date(2021, 1, 1), "每户创业场租补贴标准为7800元。"),
    ]
    await _index_publications(app, client, auth_headers, rows, metadata=RENT_META)
    for bound in ("2024以前发布的", "2024年以前发布的"):
        for name in (YUN, f"《{YUN}》", f"《{YUN}》（{NUMBER}）", NUMBER):
            for suffix in (RENT_QUESTION, "有哪些？"):
                answer = await _publication_answer(
                    client, auth_headers, bound + name + suffix, set()
                )
                assert answer["refusal"] and not answer["citations"]
        listing = await _publication_answer(client, auth_headers, bound + RENT + "有哪些？", {"b"})
        assert {r["document_id"] for r in listing["citations"]} == {"b"}


@pytest.mark.parametrize("leading", ["现将", "决定将", "根据金人社〔2021〕36号，现将"])
async def test_dynamic_notice_keeps_issuer_boundary(app, client, auth_headers, leading):
    original = "每户创业场租补贴标准为3600元。"
    change = "每户创业场租补贴标准由3600元调整为9600元。"
    rows = [
        ("n", "调整有关事项的公告", date(2025, 1, 1), leading + NUMBER + change),
        ("x", "修改补贴的决定", date(2025, 1, 1), "现将东" + NUMBER + change),
        ("y", "修订补贴的决定", date(2025, 1, 1), "现将金人社〔2021〕36号" + change),
        ("a", YUN, date(2021, 1, 1), original),
        ("b", "金梧市" + RENT, date(2021, 1, 1), original),
    ]
    await _index_publications(app, client, auth_headers, rows, metadata=RENT_META)
    for bound in ("2024以前发布的", "2024年以前发布的"):
        for name in (f"《{YUN}》", NUMBER):
            result = await _publication_answer(
                client, auth_headers, bound + name + RENT_QUESTION, {"a", "n"}
            )
            assert all(c["document_id"] == "a" for c in result["citations"])
        await _publication_answer(client, auth_headers, bound + YUN + "有哪些？", {"a"})


@pytest.mark.parametrize(
    "year,region",
    [
        ("2023", ""),
        ("2023", "各地渔船补助政策解读：甲市"),
        ("2023年", "各地渔船补助政策解读：甲市"),
    ],
)
async def test_list_topic_can_also_be_an_older_documents_full_name(
    app, client, auth_headers, year, region
):
    topic = "渔船补助政策解读"
    records = [
        ("a", topic, date(2021, 2, 1), "每艘渔船补助5万元。补助对象为甲类。"),
        (
            "b",
            f"甲市{topic}（三）",
            date(2024, 1, 1),
            f"{region}每艘渔船补助8万元。补助对象为乙类。",
        ),
    ]
    await _index_publications(app, client, auth_headers, records)
    for question in (f"{topic}有哪些？", f"各地{topic}中，每艘补助多少万元？"):
        result = await _publication_answer(
            client, auth_headers, f"{year}以后发布的{question}", {"b"}
        )
        assert not result["refusal"] and "5万元" not in result["answer"], (
            question,
            result["refusal_reasons"],
            result["answer"],
        )
        assert {c["document_id"] for c in result["citations"]} == {"b"}
        if "补助多少" in question:
            assert "8万元" in result["answer"]
    for question in (f"《{topic}》有哪些？", f"{topic}每艘补助多少万元？"):
        result = await _publication_answer(
            client, auth_headers, f"{year}以后发布的{question}", set()
        )
        assert result["refusal"] and not result["citations"]


@pytest.mark.parametrize(
    "heading,metadata",
    [
        ("甲农规〔2023〕5号", "甲农规〔2023〕05号"),
        ("甲农规〔2023〕5号", "甲农规〔2023〕第5号"),
        ("甲农规〔2023〕5号", "甲农规〔2023〕5号、甲财规〔2023〕3号"),
        ("甲农规〔2023〕5号", "文号：甲农规〔2023〕5号"),
        ("甲农规〔2023〕5号", "甲农规〔2023〕5号文"),
        ("政府令第12号", "甲市人民政府令第12号"),
    ],
)
async def test_issued_number_renderings_do_not_hide_same_dated_policy(
    app, client, auth_headers, heading, metadata
):
    rows = [
        (
            "a",
            f"{TITLE}（{heading}）",
            date(2023, 5, 1),
            "每艘补助标准为5万元。补助对象为本市渔民。",
        ),
        (
            "b",
            TITLE.replace("甲市", "乙市"),
            date(2023, 2, 1),
            "每艘补助标准为9万元。补助对象为企业。",
        ),
    ]
    await _index_publications(
        app, client, auth_headers, rows, metadata={"a": {"document_number": metadata}}
    )
    for year in ("2024", "2024年"):
        for question, value in [("每艘补助标准是多少", "5万元"), ("补助对象是谁", "本市渔民")]:
            query = f"{year}以前发布的{TITLE}{question}？"
            result = await _publication_answer(client, auth_headers, query, {"a"})
            assert not result["refusal"] and value in result["answer"]
            assert {c["document_id"] for c in result["citations"]} == {"a"}


@pytest.mark.parametrize(
    "topic",
    ["市场摊位补助政策解读", "社区养老补助政策解读", "地区交通补助政策解读", "账号管理政策解读"],
)
@pytest.mark.parametrize("first,second", [("（一）", "（二）"), ("(1)", "（第２期）")])
async def test_regional_issues_of_a_list_topic_keep_non_geographic_words(
    app, client, auth_headers, topic, first, second
):
    old = f"{topic}每户补助5万元。"
    new = f"各地{topic}中，甲市每户补助8万元。"
    rows = [
        ("old", topic, date(2021, 3, 1), old),
        ("edge", "乙市" + topic + first, date(2023, 12, 31), old),
        ("new", "甲市" + topic + second, date(2024, 1, 1), new),
        ("noise", "甲市人事管理通知", date(2024, 1, 2), "其他补助为9万元。"),
    ]
    await _index_publications(app, client, auth_headers, rows)
    for year in ("2023", "2023年"):
        prefix = year + "以后发布的"
        for question in (f"{topic}有哪些？", f"各地{topic}中，每户补助多少万元？"):
            answer = await _publication_answer(client, auth_headers, prefix + question, {"new"})
            assert not answer["refusal"]
            assert {c["document_id"] for c in answer["citations"]} == {"new"}
            if "多少" in question:
                assert "8万元" in answer["answer"]
        for question in (
            f"《{topic}》有哪些？",
            f"乙市{topic}有哪些？",
            f"{topic}每户补助多少万元？",
        ):
            answer = await _publication_answer(client, auth_headers, prefix + question, set())
            assert answer["refusal"] and not answer["citations"]


FOREST = "生态林管护补助办法"
FOREST_CITY = "兰津市" + FOREST
FOREST_ID = "兰林规〔2022〕7号"
OTHER_ID = "河林规〔2022〕7号"
DEFER = "施行日期推迟至2026年9月1日。"


@pytest.mark.parametrize(
    "catalogue,notice",
    [
        ("文号：" + FOREST_ID, FOREST_ID),
        (FOREST_ID + "文", FOREST_ID),
        (FOREST_ID + "、兰财规〔2022〕6号", FOREST_ID),
        ("兰财规〔2022〕6号、" + FOREST_ID, FOREST_ID),
        (FOREST_ID.replace("7号", "第7号"), FOREST_ID),
        (FOREST_ID, FOREST_ID.replace("7号", "第7号")),
    ],
)
async def test_catalogue_components_recall_a_challenge_only(
    app, client, auth_headers, catalogue, notice
):
    rows = [
        ("n", "调整有关事项的通知", date(2025, 1, 1), notice + DEFER),
        ("x", "调整其他事项的公告", date(2025, 1, 1), OTHER_ID + DEFER),
        ("a", FOREST_CITY, date(2022, 5, 1), f"本办法自{OLD}起施行。"),
        ("b", "河屿市" + FOREST, date(2023, 5, 1), f"本办法自{OLD}起施行。"),
    ]
    metadata = {"a": {"document_number": catalogue}, "b": {"document_number": OTHER_ID}}
    await _index_publications(app, client, auth_headers, rows, metadata=metadata)
    for year in ("2024", "2024年"):
        prefix = f"{year}以前发布的《{FOREST_CITY}》"
        result = await _publication_answer(client, auth_headers, prefix + "何时施行？", {"a", "n"})
        assert result["refusal"] and "conflicting_evidence" in result["refusal_reasons"]
        assert OLD not in result["answer"] and not result["citations"]
        listing = await _publication_answer(client, auth_headers, prefix + "有哪些？", {"a"})
        assert [c["document_id"] for c in listing["citations"]] == ["a"]
        if catalogue != FOREST_ID:
            mismatch = await _publication_answer(
                client, auth_headers, prefix + f"（{FOREST_ID}）有哪些？", set()
            )
            assert mismatch["refusal"] and not mismatch["citations"]


@pytest.mark.parametrize("selector", ["city", "number"])
@pytest.mark.parametrize("with_change", [False, True])
async def test_same_title_separate_issuers_cannot_share_qualified_notice(
    app, client, auth_headers, selector, with_change
):
    def mark(city, number):
        return f"《{city}{FOREST}》" if selector == "city" else f"《{FOREST}》（{number}）"

    original = f"本办法自{OLD}起施行。"
    rows = [
        ("a", FOREST, date(2022, 5, 1), original),
        ("b", FOREST, date(2023, 5, 1), original),
        ("x", "其他调整通知", date(2025, 1, 1), mark("河屿市", OTHER_ID) + DEFER),
    ]
    if with_change:
        rows.append(("n", "本市调整通知", date(2025, 1, 1), mark("兰津市", FOREST_ID) + DEFER))
    metadata = {
        "a": {"city": "兰津市", "document_number": FOREST_ID},
        "b": {"city": "河屿市", "document_number": OTHER_ID},
    }
    await _index_publications(app, client, auth_headers, rows, metadata=metadata)
    query = f"2024年以前发布的《{FOREST}》（{FOREST_ID}）何时施行？"
    expected = {"a", "n"} if with_change else {"a"}
    answer = await _publication_answer(client, auth_headers, query, expected)
    assert answer["refusal"] is with_change
    assert (OLD in answer["answer"]) is not with_change


@pytest.mark.parametrize("quoted", [False, True])
async def test_revision_year_selects_one_original_and_its_notice(app, client, auth_headers, quoted):
    title = f"《{FOREST_CITY}》" if quoted else FOREST_CITY
    rows = []
    for key, year in (("a", 2022), ("b", 2023)):
        rows.extend(
            [
                (key, f"{title}（{year}年修订）", date(year, 5, 1), f"本办法自{OLD}起施行。"),
                (
                    "n" + key,
                    "调整事项的通知",
                    date(2025, 1, 1),
                    f"《{FOREST_CITY}（{year}年修订）》" + DEFER,
                ),
            ]
        )
    await _index_publications(app, client, auth_headers, rows)
    for name in (
        f"《{FOREST_CITY}（2022年修订）》",
        f"《{FOREST_CITY}》（2022年修订）",
        f"{FOREST_CITY}(2022年修订)",
    ):
        prefix = f"2024年以前发布的{name}"
        listing = await _publication_answer(client, auth_headers, prefix + "有哪些？", {"a"})
        assert all(c["document_id"] == "a" for c in listing["citations"])
        answer = await _publication_answer(client, auth_headers, prefix + "何时施行？", {"a", "na"})
        assert answer["refusal"] and OLD not in answer["answer"]
        missing = await _publication_answer(
            client, auth_headers, prefix.replace("2022", "2021") + "有哪些？", set()
        )
        assert missing["refusal"] and not missing["citations"]


async def test_regional_word_alone_does_not_make_a_fact_question_a_list(app, client, auth_headers):
    rows = [
        ("a", FOREST_CITY, date(2022, 5, 1), f"本办法自{OLD}起施行。"),
        ("n", "后续调整公告", date(2025, 1, 1), f"《{FOREST_CITY}》" + DEFER),
    ]
    await _index_publications(app, client, auth_headers, rows)
    for when in ("2024以前", "2024年以前"):
        prefix = f"{when}发布的各地《{FOREST_CITY}》"
        for question in ("何时执行？", "执行日期是什么时候？", "清单，何时执行？"):
            answer = await _publication_answer(client, auth_headers, prefix + question, {"a", "n"})
            assert answer["refusal"] and "conflicting_evidence" in answer["refusal_reasons"]
        for suffix in ("有哪些？", "？"):
            await _publication_answer(client, auth_headers, prefix + suffix, {"a"})


@pytest.mark.parametrize(
    "suffix,fact",
    [
        ("清单，请附来源。", False),
        ("有哪些，注明文号和来源。", False),
        ("目录，按发布时间排序。", False),
        ("清单并说明何时执行？", True),
        ("何时执行，请列出依据？", True),
        ("请列出执行日期。", True),
    ],
)
async def test_listing_with_format_or_fact_requests(app, client, auth_headers, suffix, fact):
    rows = [
        ("a", FOREST_CITY, date(2022, 5, 1), f"本办法自{OLD}起施行。"),
        ("n", "后续调整公告", date(2025, 1, 1), f"《{FOREST_CITY}》" + DEFER),
    ]
    await _index_publications(app, client, auth_headers, rows)
    for prefix in ("2024以前发布的各地", "2024年以前发布的"):
        result = await _publication_answer(
            client,
            auth_headers,
            prefix + f"《{FOREST_CITY}》" + suffix,
            {"a", "n"} if fact else {"a"},
        )
        if fact:
            assert result["refusal"] and not result["citations"] and OLD not in result["answer"]
        else:
            assert not result["refusal"] and {c["document_id"] for c in result["citations"]} == {
                "a"
            }


@pytest.mark.parametrize("year", ["", "年"])
@pytest.mark.parametrize("reverse", [False, True])
async def test_bounded_publications_keep_later_challenges_only_for_fields(
    app, client, auth_headers, year, reverse
):
    original = f"本办法自{OLD}起施行。"
    rows = [
        ("early", "湖州市" + FOREST, date(2021, 12, 31), original),
        ("a", FOREST_CITY, date(2022, 1, 1), original),
        ("late", "河屿市" + FOREST, date(2024, 1, 1), original),
        ("n", "本地调整通知", date(2025, 1, 1), f"《{FOREST_CITY}》{DEFER}"),
        ("x", "外地调整通知", date(2025, 1, 1), f"《河屿市{FOREST}》{DEFER}"),
    ]
    await _index_publications(app, client, auth_headers, rows[::-1] if reverse else rows)
    bounds = [f"2021{year}以后发布的", f"2024{year}以前发布的"]
    if reverse:
        bounds.reverse()
    for name in (f"《{FOREST_CITY}》", FOREST):
        prefix = f"{bounds[0]}{name}，限{bounds[1]}文件"
        await _publication_answer(client, auth_headers, prefix + "有哪些？", {"a"})
        for question in ("何时施行？", "请列出清单并说明何时施行？"):
            result = await _publication_answer(
                client, auth_headers, prefix + "，" + question, {"a", "n"}
            )
            assert result["refusal"] and OLD not in result["answer"] and not result["citations"]


@pytest.mark.parametrize("reverse", [False, True])
async def test_two_bounds_default_to_recalling_notices_for_unclassified_requests(
    app, client, auth_headers, reverse
):
    title = "兰津市渔船更新补助办法"
    rows = [
        ("o", title, date(2022, 12, 1), "每艘渔船补助3600元，船龄应满十年，申请由县交通局受理。"),
        ("b", "河屿市渔船更新补助办法", date(2023, 1, 1), "每艘渔船补助1200元。"),
        (
            "n",
            "补助事项调整通知",
            date(2024, 3, 1),
            f"《{title}》调整补助金额、比例、上限、申请期限、船龄和受理部门。",
        ),
        ("x", "外地调整通知", date(2024, 3, 1), "《河屿市渔船更新补助办法》调整补助标准。"),
    ]
    await _index_publications(app, client, auth_headers, rows[::-1] if reverse else rows)
    left, right = "2021年以后发布的", "2024年以前发布的"
    if reverse:
        left, right = right, left
    for question in (
        "每艘渔船能补多少？",
        "每艘渔船可以领取多少资金？",
        "最晚什么时候申请？",
        "申请到什么时候为止？",
        "补助比例是多少？",
        "按购置费用的百分之多少补助？",
        "每家企业最高补助多少？",
        "每家企业补助上限是多少？",
        "申请补助的渔船船龄应当满多少年？",
        "渔船船龄有什么要求？",
        "申请由哪个部门受理？",
        "向谁提出申请？",
    ):
        for name, listing in [(title, ""), (f"《{title}》", ""), (title, "有哪些")]:
            query = f"{left}{name}，限{right}文件{listing}，{question}"
            await _publication_answer(client, auth_headers, query, {"o", "n"})
