"""A decision must still name an independently verifiable municipal instrument."""

from datetime import date

import pytest

from app.bm25.publication import PublicationIndex
from app.retrieval.analysis import RetrievalQueryAnalyzer

from .test_city_owned_challenge import OFFICE, A, C, records, scope
from .test_notice_publication_filter import _index_publications
from .test_repeated_municipal_title import AMOUNT, END, NAME, NEGATIVE, ORIGINAL, START
from .test_scoped_short_notice import FULL, LOCAL, QUERY

DENIAL = NAME + AMOUNT + NEGATIVE
DELAY = NAME + START


@pytest.mark.parametrize("city", [A, C])
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize(
    "text",
    [
        "经研究决定，" + DELAY,
        "经审议决定,现将" + NAME + END,
        DENIAL + "；" + DELAY,
        DELAY + ";" + DENIAL,
        DENIAL + "。本办法" + START,
        DELAY + "；本办法" + END + NEGATIVE,
    ],
)
def test_only_the_local_substantive_query_recalls_a_notice(text, city, reverse):
    docs = records(city, text + "。")
    idx = PublicationIndex(docs[::-1] if reverse else docs)
    analyze = RetrievalQueryAnalyzer(idx.unique, idx.scope).analyze
    for place, key, window in [(A, "a", "2024年以前"), (C, "c", "2023年以后")]:
        question = f"{window}发布的《{place}{LOCAL}》"
        for suffix in ["何时实施？", "申请什么时候截止？", "每户补助标准是多少？"]:
            result = analyze(question + suffix)
            assert result.channel_filters()["_publication_ids"] == (
                {key, "n"} if place == city else {key}
            )
            assert result.can_cite(key) and not result.can_cite("n")
        assert analyze(question + "有哪些？").channel_filters()["_publication_ids"] == {key}


@pytest.mark.parametrize(
    "text",
    [
        "经河屿市研究决定，" + DELAY,
        "经研究决定，不适用" + DELAY,
        "经研究决定，" + NAME + "（2025年修订）" + START,
        "经研究决定，" + NAME + "附件" + START,
        "经研究决定，" + NAME + "甲林规〔2023〕9号" + START,
        "本办法" + START + "；" + DENIAL,
        DENIAL + "。本规定" + START,
        DENIAL + "。本办法" + END + "。本办法" + START,
        DENIAL + "。本办法（试行）" + START,
        DENIAL + "。本办法实施细则" + START,
        DENIAL + "。本办法附件" + START,
        DENIAL + "。本办法甲林规[2023]1号" + START,
        DENIAL + "；" + NAME + "试行版" + START,
        DENIAL + "；；" + DELAY,
        DENIAL + "；" + "《低保家庭救助办法》" + END + "。本办法" + START,
        DENIAL + "；" + "《异地" + LOCAL + "》" + START,
    ],
)
def test_identity_cannot_cross_a_qualifier_or_a_change_of_subject(text):
    assert not scope(records(body=text + "。")).references


@pytest.mark.parametrize("field,bad", [("source_id", 8), ("document_version", 2), ("city", C)])
@pytest.mark.parametrize("text", ["经研究决定，" + DELAY, DENIAL + "；本办法" + END])
def test_a_formula_or_self_reference_is_not_proof_of_ownership(field, bad, text):
    docs = records(body=text + "。")
    docs[-1].metadata[field] = bad
    assert not scope(docs).references


@pytest.mark.parametrize("city", [A, C])
@pytest.mark.parametrize(
    "text", ["经研究决定，" + DELAY, DENIAL + "；" + DELAY, DENIAL + "。本办法" + START]
)
async def test_dispatched_sections_do_not_become_citations(app, client, auth_headers, city, text):
    rows = [
        ("a", FULL, date(2022, 1, 1), ORIGINAL),
        ("c", C + LOCAL, date(2024, 1, 1), ORIGINAL),
        ("n", "情况说明", date(2024, 3, 1), text + "。"),
    ]
    meta = {
        key: dict(city=place, issuing_authority=OFFICE)
        for key, place in (("a", A), ("c", C), ("n", city))
    }
    await _index_publications(app, client, auth_headers, rows, metadata=meta)
    for suffix in ["什么时候开始适用？", "有哪些？"]:
        x = await client.post("/api/chat", headers=auth_headers, json={"query": QUERY + suffix})
        x.raise_for_status()
        answer = x.json()
        trace = (
            await client.get("/api/chat/traces/" + answer["trace_id"], headers=auth_headers)
        ).json()
        expected = {"a", "n"} if city == A and suffix != "有哪些？" else {"a"}
        for lane in ("bm25_results_json", "vector_results_json", "final_context_json"):
            assert {h["document_id"] for h in trace[lane]} == expected
        assert all(c["document_id"] == "a" for c in answer["citations"])
        if city == C and suffix != "有哪些？":
            assert not answer["refusal"] and "2023年1月1日" in answer["answer"]
