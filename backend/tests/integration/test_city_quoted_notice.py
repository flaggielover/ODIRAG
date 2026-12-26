"""Publication-bound lookups must retain the city outside book title marks."""

from datetime import date

import pytest

from app.bm25.publication import PublicationIndex

from .test_notice_publication_filter import _index_publications, _publication_answer
from .test_scoped_short_notice import BOUNDS, FULL, LOCAL, QUERY, document

CITY = "兰津市"
FOREIGN = "河屿市"
EXTERNAL = f"{CITY}《{LOCAL}》"
DATE = "施行日期推迟至2024年9月1日。"
AMOUNT = "每户生态林管护补助标准由3600元调整为5200元。"
NEXT = "兰津市《低保家庭救助办法》" + DATE
RIVAL = "河屿市《生态林管护补助办法》" + DATE


def catalogue(text, *, authority=None, other=None, reverse=False):
    rows = [
        document("a", FULL, city=CITY),
        document("b", FOREIGN + LOCAL, city=FOREIGN),
        document("n", "情况说明", text, **(authority or {})),
    ]
    if other:
        rows.append(other)
    return PublicationIndex(rows[::-1] if reverse else rows)


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize(
    "text",
    [
        EXTERNAL + DATE,
        "现将" + EXTERNAL + DATE,
        EXTERNAL + DATE + NEXT,
        NEXT + EXTERNAL + DATE,
        RIVAL + EXTERNAL + DATE,
        EXTERNAL + DATE + RIVAL,
    ],
)
def test_challenge_tied_to_each_explicit_owner(text, reverse):
    idx = catalogue(text, reverse=reverse)
    query = QUERY + "什么时候开始适用？"
    scoped = idx.scope(query, BOUNDS)
    assert scoped.originals == {"a"} and scoped.references == {"n"}
    assert not scoped.for_listing().references
    excluded = idx.scope(query, {"publish_date_lte": "2021-12-31"})
    assert not excluded.originals and not excluded.references
    foreign = idx.scope(query.replace(CITY, FOREIGN), {"publish_date_gte": "2024-01-01"})
    assert foreign.originals == {"b"}
    assert foreign.references == ({"n"} if RIVAL in text else set())


@pytest.mark.parametrize(
    "text",
    [
        RIVAL,
        NEXT,
        "东" + EXTERNAL + DATE,
        "本市《" + LOCAL + "》" + DATE,
        "《" + LOCAL + "》" + DATE,
        EXTERNAL + "（试行）" + DATE,
        EXTERNAL + "（2024年修订）" + DATE,
        EXTERNAL + "2024年修订版" + DATE,
        EXTERNAL + "（兰林规〔2024〕11号）" + DATE,
        EXTERNAL + "兰林规〔2024〕11号" + DATE,
        EXTERNAL + "实施细则" + DATE,
        EXTERNAL + "配套规定" + DATE,
        EXTERNAL + "附件" + DATE,
        "《" + EXTERNAL + "》" + DATE,
    ],
)
def test_no_implicit_promotion_of_rival_or_qualified_edition(text):
    assert not catalogue(text).scope(QUERY + "何时执行？", BOUNDS).references


@pytest.mark.parametrize("authority", [{"source_id": 5}, {"attachment_id": 1}, {"city": FOREIGN}])
def test_provenance_still_required(authority):
    assert (
        not catalogue(EXTERNAL + DATE, authority=authority)
        .scope(QUERY + "何时执行？", BOUNDS)
        .references
    )


def test_competing_edition_outside_window_blocks_inference():
    idx = catalogue(EXTERNAL + DATE, other=document("edition", FULL + "（2025年修订）"))
    assert not idx.scope(QUERY + "何时执行？", BOUNDS).references


@pytest.mark.parametrize(
    "change,body,ask,old",
    [
        (AMOUNT, "每户生态林管护补助标准为3600元。", "每户生态林管护补助标准是多少？", "3600元"),
        (
            "申请截止日期由2023年7月31日延长至2024年9月1日。",
            "申请截止日期为2023年7月31日。",
            "申请什么时候截止？",
            "2023年7月31日",
        ),
        (DATE, "第十条 本办法自2023年1月1日起施行。", "什么时候开始适用？", "2023年1月1日"),
    ],
)
async def test_catalogue_and_values_keep_distinct_candidates(
    app, client, auth_headers, change, body, ask, old
):
    await _index_publications(
        app,
        client,
        auth_headers,
        [
            ("a", FULL, date(2022, 1, 1), body),
            ("b", FOREIGN + LOCAL, date(2024, 1, 1), body),
            ("n", "情况说明", date(2024, 3, 1), EXTERNAL + change),
        ],
        metadata={"a": {"city": CITY}, "b": {"city": FOREIGN}, "n": {"city": CITY}},
    )
    answer = await _publication_answer(client, auth_headers, QUERY + ask, {"a", "n"})
    assert all(c["document_id"] == "a" for c in answer["citations"])
    if answer["refusal"]:
        assert old not in answer["answer"] and not answer["citations"]
    await _publication_answer(client, auth_headers, QUERY + "有哪些？", {"a"})
    await _publication_answer(client, auth_headers, QUERY.replace("2024年", "2022年") + ask, set())


@pytest.mark.parametrize(
    "text",
    [
        EXTERNAL + "》" + DATE,
        "《异题标题。" + EXTERNAL + DATE,
        "《异题标题。" + EXTERNAL + DATE + "》",
        "《兰津市《未完成题名》。" + EXTERNAL + DATE,
        EXTERNAL + "兰林规[2024]11号" + DATE,
    ],
)
def test_damaged_or_serial_qualified_citation_does_not_supply_challenge(text):
    assert not catalogue(text).scope(QUERY + "何时执行？", BOUNDS).references


def test_outer_prefix_must_not_erase_a_registered_county():
    docs = [
        document("a", "乐县" + LOCAL),
        document("b", "将乐县" + LOCAL),
        document("n", "说明", "将乐县《" + LOCAL + "》" + DATE),
    ]
    idx = PublicationIndex(docs)
    assert not idx.scope(QUERY.replace(CITY, "乐县") + "何时执行？", BOUNDS).references


@pytest.mark.parametrize("other", ["东兰津市", "新兰津市"])
@pytest.mark.parametrize("ref", ["heading", "body", "both", "none"])
def test_similar_city_title_does_not_challenge_but_explicit_mentions_can(other, ref):
    heading = other + LOCAL
    content = ""
    if ref in ("heading", "both"):
        heading = "关于调整" + FULL
    if ref in ("body", "both"):
        content = "《" + FULL + "》" + DATE
    idx = PublicationIndex([document("a", FULL), document("b", heading, content)])
    scope = idx.scope(QUERY + "何时执行？", BOUNDS)
    assert scope.originals == {"a"}
    assert scope.references == ({"b"} if ref != "none" else set())


@pytest.mark.parametrize("action", ["暂停执行", "转发", "执行", "停止适用", "申报", "继续实施"])
def test_non_geographic_action_before_a_city_may_still_be_a_challenge(action):
    docs = [document("a", FULL), document("n", action + FULL)]
    assert PublicationIndex(docs).scope(QUERY + "何时执行？", BOUNDS).references == {"n"}


@pytest.mark.parametrize(
    "metadata,linked", [({"city": "西北兰津市"}, False), ({"city": "兰津市"}, True), ({}, True)]
)
def test_longer_prefix_requires_independent_catalogue_identity(metadata, linked):
    docs = [document("a", FULL), document("n", "西北" + FULL, **metadata)]
    assert bool(PublicationIndex(docs).scope(QUERY + "何时执行？", BOUNDS).references) == linked
