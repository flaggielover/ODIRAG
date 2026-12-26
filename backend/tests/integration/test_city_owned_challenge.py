"""A short update may only challenge an independently identified municipal original."""

from dataclasses import replace
from datetime import date

import pytest

from app.bm25.publication import PublicationIndex
from app.retrieval.analysis import RetrievalQueryAnalyzer

from .test_notice_publication_filter import _index_publications
from .test_scoped_short_notice import BOUNDS, CHANGE, FULL, LOCAL, QUERY, document

A = "兰津市"
C = "河屿市"
OFFICE = "市人民政府"


def record(key, city, *, name=None, text="", when="2024-01-01", **data):
    fields = dict(
        city=city,
        issuing_authority=OFFICE,
        source_id=4,
        publish_date=when,
        document_version=1,
        official_status="official",
    )
    return document(key, name or city + LOCAL, text, **(fields | data))


def records(city=A, body=CHANGE):
    return [
        record("a", A, when="2022-12-31"),
        record("c", C),
        record("n", city, name="情况说明", text=body, when="2025-01-01"),
    ]


def scope(docs):
    return PublicationIndex(docs).scope(QUERY + "何时执行？", BOUNDS)


@pytest.mark.parametrize("city", [A, C])
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize(
    "body",
    [
        CHANGE,
        CHANGE[:-1] + "的说法不属实。",
        f"《{LOCAL}》每户补助标准由3600元调整为5200元。",
        f"《{LOCAL}》申请截止日期由2023年7月31日延长至2024年9月1日。",
    ],
)
def test_complete_directory_binds_challenge_without_deciding_polarity(city, reverse, body):
    docs = records(city, body)
    idx = PublicationIndex(docs[::-1] if reverse else docs)
    analyze = RetrievalQueryAnalyzer(idx.unique, idx.scope).analyze
    for name, key, window in [(A, "a", "2024年以前"), (C, "c", "2023年以后")]:
        prefix = f"{window}发布的《{name}{LOCAL}》"
        query = prefix + "何时执行？"
        actual = analyze(query)
        expected = {key, "n"} if name == city else {key}
        assert actual.channel_filters()["_publication_ids"] == expected
        assert actual.can_cite(key) and not actual.can_cite("n")
        assert analyze(prefix + "有哪些？").channel_filters()["_publication_ids"] == {key}
    assert not idx.scope(QUERY.replace(A, C), BOUNDS).originals
    assert not idx.scope(QUERY.replace(A, C), BOUNDS).references


@pytest.mark.parametrize("slot", [0, 1, 2])
@pytest.mark.parametrize(
    "field,value",
    [
        ("city", None),
        ("city", ""),
        ("city", "南郊县"),
        ("city", "兰津省"),
        ("city", "河屿市兰津市"),
        ("source_id", 0),
        ("source_id", False),
        ("source_id", 4.0),
        ("source_id", None),
        ("official_status", None),
        ("official_status", "unofficial"),
        ("issuing_authority", None),
        ("issuing_authority", "  "),
        ("issuing_authority", "外埠市人民政府"),
        ("publish_date", None),
        ("publish_date", "2024-02-30"),
        ("document_version", True),
        ("document_version", None),
        ("document_version", 2),
        ("document_number", "甲林规〔2025〕2号"),
        ("attachment_id", 9),
    ],
)
def test_partial_or_untrusted_identity_never_resolves_a_local_alias(slot, field, value):
    docs = records()
    docs[slot].metadata[field] = value
    assert not scope(docs).references


@pytest.mark.parametrize(
    "field,value",
    [
        ("source_id", 9),
        ("city", "天涯市"),
        ("issuing_authority", "市管理局"),
        ("publish_date", "2022-12-31"),
        ("publish_date", "2022-01-01"),
        ("region", "南河省"),
    ],
)
def test_notice_must_follow_the_identical_source_office_and_city(field, value):
    docs = records()
    docs[-1].metadata[field] = value
    assert not scope(docs).references


@pytest.mark.parametrize(
    "name",
    [
        FULL,
        FULL + "（2025年修订）",
        FULL + "（试行）",
        FULL + "修订版",
        "关于印发《" + FULL + "》的通知",
        "甲省" + FULL,
        LOCAL,
        "西南地区" + LOCAL,
    ],
)
@pytest.mark.parametrize("reverse", [False, True])
def test_duplicate_or_other_edition_outside_the_window_vetoes_short_binding(name, reverse):
    docs = [*records(), record("z", A, name=name, when="2026-01-01")]
    # An explicit heading may already challenge the old article. Preserve
    # that independent link, but never add the ambiguous abbreviated notice.
    expected = {"z"} if name in (FULL + "修订版", "甲省" + FULL) else set()
    assert scope(docs[::-1] if reverse else docs).references == expected


@pytest.mark.parametrize("slot", [0, 1, 2])
@pytest.mark.parametrize("reverse", [False, True])
def test_inconsistent_source_chunk_never_disappears(slot, reverse):
    docs = records()
    doc = docs[slot]
    docs.append(
        replace(doc, chunk_id="extra", metadata=doc.metadata | {"official_status": "other"})
    )
    assert not scope(docs[::-1] if reverse else docs).references


@pytest.mark.parametrize(
    "body",
    [
        CHANGE.replace("》", "》（2024年修订）"),
        CHANGE.replace("》", "》兰林规〔2024〕11号"),
        CHANGE.replace("》", "》兰林规[2024]11号"),
        CHANGE.replace("》", "》试行"),
        CHANGE.replace("》", "》河屿市"),
        CHANGE + "《另一政策的题名》调整标准。",
        CHANGE + "参照外地政策办理。",
        CHANGE + "》",
    ],
)
def test_competing_scope_or_edition_is_not_bare(body):
    assert not scope(records(body=body)).references


def test_shared_province_never_substitutes_for_a_distinct_directory():
    docs = records()
    for doc in docs:
        doc.metadata["region"] = "甲省"
    assert not scope(docs).references


def test_explicit_filters_never_grant_original_status_to_an_update():
    idx = PublicationIndex(records())
    supplied = {"source_id": 4, "city": A, "publish_date_lte": "2023-12-31"}
    actual = RetrievalQueryAnalyzer(idx.unique, idx.scope).analyze(QUERY + "何时执行？", supplied)
    assert actual.channel_filters() == {**supplied, "_publication_ids": {"a", "n"}}
    assert not actual.can_cite("n")


@pytest.mark.parametrize("slot", [0, 1, 2])
def test_partial_province_data_cannot_disambiguate_an_office(slot):
    docs = records()
    docs[slot].metadata["region"] = "乙省"
    assert not scope(docs).references


def test_different_source_labels_never_bind_despite_equal_numeric_ids():
    docs = records()
    docs[0].metadata["source_name"] = "市民政局"
    docs[2].metadata["source_name"] = "省政府"
    assert not scope(docs).references


@pytest.mark.parametrize("altered", [LOCAL + "（试行）", LOCAL + "修订版", "东台市" + LOCAL])
def test_a_qualified_name_is_not_a_bare_heading(altered):
    docs = records()
    docs = [
        replace(
            doc,
            title=doc.title.replace(LOCAL, altered),
            content=doc.content.replace(LOCAL, altered),
        )
        for doc in docs
    ]
    q = QUERY.replace(LOCAL, altered)
    assert not PublicationIndex(docs).scope(q, BOUNDS).references


@pytest.mark.parametrize("updated", [A, C])
@pytest.mark.parametrize("denied", [False, True])
async def test_year_bounds_keep_the_other_city_and_catalogue_separate(
    app, client, auth_headers, updated, denied
):

    body = CHANGE[:-1] + "的说法不属实。" if denied else CHANGE
    old = "第十条 本办法自2023年1月1日起施行。"
    rows = [
        ("a", FULL, date(2022, 12, 31), old),
        ("c", C + LOCAL, date(2024, 1, 1), old),
        ("n", "情况说明", date(2024, 3, 1), body),
    ]
    meta = {
        k: dict(city=place, issuing_authority=OFFICE)
        for k, place in (("a", A), ("c", C), ("n", updated))
    }
    await _index_publications(app, client, auth_headers, rows, metadata=meta)
    for city, key, year in [(A, "a", "2024年以前"), (C, "c", "2023年以后")]:
        prefix = f"{year}发布的《{city}{LOCAL}》"
        for suffix in ("有哪些？", "什么时候开始适用？"):
            resp = await client.post(
                "/api/chat", headers=auth_headers, json={"query": prefix + suffix}
            )
            resp.raise_for_status()
            answer = resp.json()
            trace = (
                await client.get("/api/chat/traces/" + answer["trace_id"], headers=auth_headers)
            ).json()
            expected = {key, "n"} if city == updated and suffix != "有哪些？" else {key}
            for channel in ("bm25_results_json", "vector_results_json", "final_context_json"):
                assert {hit["document_id"] for hit in trace[channel]} == expected
            assert all(c["document_id"] == key for c in answer["citations"])
