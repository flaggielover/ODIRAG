"""Every separate assertion needs its own unqualified local title."""

from datetime import date
from itertools import permutations

import pytest

from app.bm25.publication import PublicationIndex
from app.retrieval.analysis import RetrievalQueryAnalyzer

from .test_city_owned_challenge import OFFICE, A, C, records, scope
from .test_notice_publication_filter import _index_publications
from .test_scoped_short_notice import CHANGE, FULL, LOCAL, QUERY

NAME = f"《{LOCAL}》"
AMOUNT = "每户生态林管护补助标准由3600元调整为5200元"
END = "申请截止日期由2023年7月31日延长至2024年9月1日"
START = "施行日期推迟至2024年9月1日"
NEGATIVE = "的说法不属实"
DENIAL = NAME + "，".join(c + NEGATIVE for c in (AMOUNT, END, START)) + "。"
ORIGINAL = (
    "每户生态林管护补助标准为3600元。申请截止日期为2023年7月31日。"
    "第十条 本办法自2023年1月1日起施行。"
)


@pytest.mark.parametrize("parts", list(permutations([DENIAL, CHANGE, NAME + END + "。"])))
@pytest.mark.parametrize("city", [A, C])
@pytest.mark.parametrize("province", [None, "甲省"])
def test_repeated_assertions_are_bound_by_the_directory_not_order(parts, city, province):
    docs = records(city, body="".join(parts))
    for doc in docs:
        doc.metadata.update(region=province, source_name="政务公开平台")
    index = PublicationIndex(docs)
    analyze = RetrievalQueryAnalyzer(index.unique, index.scope).analyze
    for place, key, year in ((A, "a", "2024年以前"), (C, "c", "2023年以后")):
        q = f"{year}发布的《{place}{LOCAL}》"
        answer = analyze(q + "申请什么时候截止？")
        assert answer.channel_filters()["_publication_ids"] == (
            {key, "n"} if city == place else {key}
        )
        assert answer.can_cite(key) and not answer.can_cite("n")
        assert analyze(q + "有哪些？").channel_filters()["_publication_ids"] == {key}


@pytest.mark.parametrize(
    "part",
    [
        "《异地生态林管护补助办法》施行日推迟。",
        "《其他规定》调整。",
        "上述规定不适用。",
        NAME + "。",
        NAME + "（试行）调整。",
        NAME + "2025年修订版调整。",
        NAME + "兰林规[2023]1号有误。",
        NAME + "条例/11调整。",
        NAME + "附件另行说明。",
        NAME + "兰津市规定调整。",
        "《" + LOCAL + "施行日延后。",
        NAME + "《另一办法》延长。",
        "。",
        NAME + "实施细则调整。",
        NAME + "试行版更正。",
    ],
)
@pytest.mark.parametrize("position", [0, 1, 2])
def test_one_unbound_sentence_disqualifies_the_repeated_alias(part, position):
    parts = [DENIAL, CHANGE]
    parts.insert(position, part)
    assert not scope(records(body="".join(parts))).references


@pytest.mark.parametrize(
    "field,value",
    [
        ("source_id", 9),
        ("document_version", 2),
        ("city", C),
        ("issuing_authority", "异地机关"),
        ("publish_date", "2022-12-31"),
        ("attachment_id", 5),
    ],
)
def test_repetition_cannot_resolve_conflicting_metadata(field, value):
    docs = records(body=DENIAL + CHANGE)
    docs[-1].metadata[field] = value
    assert not scope(docs).references


@pytest.mark.parametrize("city", [A, C])
@pytest.mark.parametrize("province", [None, "甲省"])
@pytest.mark.parametrize(
    "change,question,old",
    [
        (START, "什么时候开始适用？", "2023年1月1日"),
        (END, "申请什么时候截止？", "2023年7月31日"),
        (AMOUNT, "每户生态林管护补助标准是多少？", "3600元"),
    ],
)
async def test_notice_reaches_both_channels_after_clarification(
    app, client, auth_headers, city, province, change, question, old
):
    rows = [
        ("a", FULL, date(2022, 1, 1), ORIGINAL),
        ("c", C + LOCAL, date(2024, 1, 1), ORIGINAL),
        ("n", "情况说明", date(2024, 3, 1), DENIAL + NAME + change + "。"),
    ]
    meta = {
        key: dict(city=place, issuing_authority=OFFICE, region=province)
        for key, place in (("a", A), ("c", C), ("n", city))
    }
    await _index_publications(app, client, auth_headers, rows, metadata=meta)
    x = await client.post("/api/chat", headers=auth_headers, json={"query": QUERY + question})
    x.raise_for_status()
    answer = x.json()
    trace = (
        await client.get("/api/chat/traces/" + answer["trace_id"], headers=auth_headers)
    ).json()
    for lane in ("bm25_results_json", "vector_results_json", "final_context_json"):
        assert {h["document_id"] for h in trace[lane]} == ({"a", "n"} if city == A else {"a"})
    assert all(c["document_id"] == "a" for c in answer["citations"])
    if city != A:
        assert not answer["refusal"]
        assert old in answer["answer"]
