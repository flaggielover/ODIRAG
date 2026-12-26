"""A shared official portal may serve two fully identified local authorities."""

from datetime import date

import pytest

from app.bm25.publication import PublicationIndex
from app.retrieval.analysis import RetrievalQueryAnalyzer

from .test_city_owned_challenge import OFFICE, A, C, records
from .test_notice_publication_filter import _index_publications
from .test_scoped_short_notice import BOUNDS, CHANGE, FULL, LOCAL, QUERY

PROVINCE = "甲省"


def published(city=A, portal="甲省人民政府"):
    docs = records(city)
    for doc in docs:
        doc.metadata.update(region=PROVINCE, source_name=portal)
    return docs


@pytest.mark.parametrize("city", [A, C])
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("portal", ["政府", "甲省人民政府", "甲省政务公开平台"])
def test_full_identity_selects_one_city_not_every_owner_in_a_province(city, reverse, portal):
    docs = published(city, portal)
    idx = PublicationIndex(docs[::-1] if reverse else docs)
    analyze = RetrievalQueryAnalyzer(idx.unique, idx.scope).analyze
    for place, key, window in [(A, "a", "2024年以前"), (C, "c", "2023年以后")]:
        prefix = f"{window}发布的《{place}{LOCAL}》"
        fact = analyze(prefix + "申请什么时候截止？")
        assert fact.channel_filters()["_publication_ids"] == (
            {key, "n"} if place == city else {key}
        )
        assert fact.can_cite(key) and not fact.can_cite("n")
        assert analyze(prefix + "有哪些？").channel_filters()["_publication_ids"] == {key}


@pytest.mark.parametrize("slot", [0, 1, 2])
@pytest.mark.parametrize(
    "field,value",
    [
        ("source_id", 8),
        ("source_name", None),
        ("source_name", ""),
        ("source_name", "其他官方平台"),
        ("issuing_authority", None),
        ("issuing_authority", "市民政局"),
        ("city", None),
        ("city", "江川区"),
        ("official_status", "unknown"),
        ("region", None),
        ("document_version", 2),
    ],
)
def test_same_province_cannot_fill_absent_or_incompatible_fields(slot, field, value):
    docs = published()
    docs[slot].metadata[field] = value
    assert not PublicationIndex(docs).scope(QUERY + "何时适用？", BOUNDS).references


@pytest.mark.parametrize(
    "portal", [None, "", "  ", "乙省政府", "甲省河屿市门户", "河屿市政府", False]
)
def test_ambiguous_or_inconsistent_shared_source_is_not_a_provincial_portal(portal):
    assert not PublicationIndex(published(portal=portal)).scope(QUERY, BOUNDS).references


@pytest.mark.parametrize("region", ["甲市", "未知", "甲省河屿市", "甲省 ", ""])
def test_same_malformed_area_never_binds_a_notice(region):
    docs = published()
    for doc in docs:
        doc.metadata["region"] = region
    assert not PublicationIndex(docs).scope(QUERY, BOUNDS).references


@pytest.mark.parametrize("which", [A, C])
@pytest.mark.parametrize("denial", [True, False])
async def test_shared_source_names_never_replace_explicit_cities(
    app, client, auth_headers, which, denial
):
    raw = "第十条 本办法自2023年1月1日起施行。"
    body = CHANGE[:-1] + "的说法不属实。" if denial else CHANGE
    rows = [
        ("a", FULL, date(2022, 1, 1), raw),
        ("c", C + LOCAL, date(2024, 1, 1), raw),
        ("n", "情况说明", date(2024, 3, 1), body),
    ]
    meta = {
        k: dict(region=PROVINCE, city=city, issuing_authority=OFFICE)
        for k, city in (("a", A), ("c", C), ("n", which))
    }
    await _index_publications(app, client, auth_headers, rows, metadata=meta)
    for city, key, window in [(A, "a", "2024年以前"), (C, "c", "2023年以后")]:
        prefix = f"{window}发布的《{city}{LOCAL}》"
        for suffix in ("什么时候开始适用？", "有哪些？"):
            resp = await client.post(
                "/api/chat", headers=auth_headers, json={"query": prefix + suffix}
            )
            resp.raise_for_status()
            result = resp.json()
            trace = (
                await client.get("/api/chat/traces/" + result["trace_id"], headers=auth_headers)
            ).json()
            active = city == which and suffix != "有哪些？"
            expected = {key, "n"} if active else {key}
            for channel in ("bm25_results_json", "vector_results_json", "final_context_json"):
                assert {h["document_id"] for h in trace[channel]} == expected
            assert all(c["document_id"] == key for c in result["citations"])


@pytest.mark.parametrize("portal", ["甲省", "甲省-", "...", "甲省123", "未知", "甲省不详"])
def test_province_alone_or_placeholder_cannot_identify_a_portal(portal):
    assert not PublicationIndex(published(portal=portal)).scope(QUERY, BOUNDS).references
