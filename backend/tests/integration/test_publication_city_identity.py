"""A suffix of the supplied jurisdiction is not an interchangeable publication."""

from datetime import date

import pytest

from app.bm25.publication import PublicationIndex

from .test_notice_publication_filter import _index_publications, _publication_answer
from .test_scoped_short_notice import BOUNDS, LOCAL, document

CITY = "兰津市"
OTHER = "东兰津市"
WINDOW = "2024年以前发布的"
FORMS = ["《{city}{name}》", "{city}{name}", "{city}《{name}》"]


def question(fmt, city):
    return WINDOW + fmt.format(city=city, name=LOCAL) + "有哪些？"


@pytest.mark.parametrize("fmt", FORMS)
@pytest.mark.parametrize(
    "stored,wanted",
    [
        (CITY, OTHER),
        (OTHER, CITY),
        (CITY, "西北" + CITY),
        (CITY, "甲省" + CITY),
        ("甲省" + CITY, "乙省" + CITY),
        ("兰津省", "东兰津省"),
        ("乐县", "将乐县"),
        ("市中区", "东市中区"),
    ],
)
@pytest.mark.parametrize("registration", ["title", "metadata", "both"])
def test_absent_place_never_borrows_a_suffix_owner(fmt, stored, wanted, registration):
    title = LOCAL if registration == "metadata" else stored + LOCAL
    metadata = {} if registration == "title" else {"city": stored}
    idx = PublicationIndex([document("a", title, **metadata)])
    query = question(fmt, wanted)
    result = idx.scope(query, BOUNDS)
    assert result is not None and not result.originals and not result.references
    assert not idx.unique(query)
    own = question(fmt, stored)
    assert idx.unique(own) and idx.scope(own, BOUNDS).originals == {"a"}


@pytest.mark.parametrize("fmt", FORMS)
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("pair", [(CITY, OTHER), ("甲省" + CITY, "乙省" + CITY)])
def test_two_registered_places_are_separate_even_if_one_is_out_of_range(fmt, reverse, pair):
    a, b = pair
    rows = [
        document("a", a + LOCAL, city=a),
        document("b", b + LOCAL, city=b, publish_date="2024-01-01"),
        document("n", "实施通知", f"《{a}{LOCAL}》施行日期推迟至2025年1月1日。"),
    ]
    idx = PublicationIndex(rows[::-1] if reverse else rows)
    valid = idx.scope(question(fmt, a).replace("有哪些", "何时执行"), BOUNDS)
    assert valid.originals == {"a"} and valid.references == {"n"}
    outside = idx.scope(question(fmt, b), BOUNDS)
    assert not outside.originals and not outside.references


@pytest.mark.parametrize(
    "prefix", ["请列出", "查询", "关于", "各地", "现行", "根据", "列举", "最新"]
)
@pytest.mark.parametrize("fmt", FORMS)
def test_request_modifiers_are_not_city_prefixes(prefix, fmt):
    idx = PublicationIndex([document("a", CITY + LOCAL)])
    query = question(fmt, CITY).replace(WINDOW, WINDOW + prefix)
    assert idx.scope(query, BOUNDS).originals == {"a"}


@pytest.mark.parametrize("fmt", FORMS)
async def test_unregistered_city_never_leaks_a_regional_sibling(app, client, auth_headers, fmt):
    rows = [
        ("a", CITY + LOCAL, date(2022, 1, 1), "每户生态林管护补助标准为3600元。"),
        ("c", "河屿市" + LOCAL, date(2024, 1, 1), "每户生态林管护补助标准为8000元。"),
        (
            "n",
            "后续通知",
            date(2024, 3, 1),
            f"《{CITY}{LOCAL}》每户生态林管护补助标准由3600元调整为5200元。",
        ),
    ]
    await _index_publications(app, client, auth_headers, rows)
    for ask in ["有哪些", "每户生态林管护补助标准是多少", "申请什么时候截止"]:
        q = question(fmt, OTHER).replace("有哪些", ask)
        answer = await _publication_answer(client, auth_headers, q, set())
        assert answer["refusal"] and not answer["citations"]
        assert "3600元" not in answer["answer"]
    await _publication_answer(client, auth_headers, question(fmt, CITY), {"a"})
    actual = question(fmt, CITY).replace("有哪些", "每户生态林管护补助标准是多少")
    await _publication_answer(client, auth_headers, actual, {"a", "n"})


@pytest.mark.parametrize(
    "prefix", ["请问", "请查一下", "请帮我列出", "请列出现行", "关于印发", "根据最新"]
)
@pytest.mark.parametrize("fmt", FORMS)
def test_composed_request_modifiers_leave_the_subject_intact(prefix, fmt):
    idx = PublicationIndex([document("a", CITY + LOCAL)])
    query = question(fmt, CITY).replace(WINDOW, WINDOW + prefix)
    assert idx.scope(query, BOUNDS).originals == {"a"}
    unknown = question(fmt, OTHER).replace(WINDOW, WINDOW + prefix)
    assert not idx.scope(unknown, BOUNDS).originals


def test_literal_external_catalogue_heading_keeps_its_own_key():
    title = f"{CITY}《{LOCAL}》"
    idx = PublicationIndex([document("a", title)])
    assert idx.scope(WINDOW + title + "有哪些？", BOUNDS).originals == {"a"}
    assert not idx.scope(WINDOW + "东" + title + "有哪些？", BOUNDS).originals


@pytest.mark.parametrize("prefix", ["最新", "现行", "根据", "关于"])
def test_words_inside_the_title_are_never_removed_as_request_modifiers(prefix):
    idx = PublicationIndex([document("a", CITY + LOCAL)])
    query = question(FORMS[0], prefix + CITY)
    assert not idx.scope(query, BOUNDS).originals
