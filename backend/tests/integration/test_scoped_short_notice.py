"""Year bounds identify originals. An unambiguous local reference can challenge them."""

from datetime import date

import pytest

from app.bm25.index import BM25Document
from app.bm25.publication import PublicationIndex
from app.retrieval.analysis import RetrievalQueryAnalyzer

from .test_notice_publication_filter import _index_publications, _publication_answer

LOCAL = "生态林管护补助办法"
FULL = "兰津市" + LOCAL
OLD = "2023年1月1日"
NEW = "2024年7月1日"
CHANGE = f"《{LOCAL}》施行日期推迟至{NEW}。"
QUERY = f"2024年以前发布的《{FULL}》"
BOUNDS = {"publish_date_lte": "2023-12-31"}


def document(key, title, body="", **data):
    metadata = {"publish_date": "2025-01-01" if key != "a" else "2022-05-01", "source_id": 4}
    return BM25Document(key, key, title, body, "https://example.gov/" + key, metadata | data)


@pytest.mark.parametrize(
    "title", [FULL, f"《{FULL}》（试行）", f"关于印发《{FULL}》的通知", FULL + "（2022年修订）"]
)
@pytest.mark.parametrize("reverse", [False, True])
def test_unique_reference_only_challenges_original(title, reverse):
    docs = [document("a", title), document("n", "情况说明", CHANGE)]
    index = PublicationIndex(docs[::-1] if reverse else docs)
    scoped = index.scope(QUERY + "什么时候开始适用？", BOUNDS)
    assert scoped.originals == {"a"} and scoped.references == {"n"}
    assert not scoped.for_listing().references
    assert not index.scope(QUERY + "何时执行？", {"publish_date_lte": "2021-12-31"}).originals


@pytest.mark.parametrize(
    "other",
    [
        "河屿市" + LOCAL,
        FULL + "（试行）",
        FULL + "（2024年修订）",
        LOCAL,
        f"关于印发《{FULL}》的通知",
    ],
)
def test_another_owner_outside_the_window_still_blocks_inference(other):
    index = PublicationIndex(
        [document("a", FULL), document("b", other), document("n", "情况说明", CHANGE)]
    )
    scoped = index.scope(QUERY + "何时执行？", BOUNDS)
    assert scoped.originals == {"a"} and not scoped.references


@pytest.mark.parametrize(
    "notice",
    [
        document("n", "情况说明", CHANGE, source_id=5),
        document("n", "情况说明", CHANGE, source_id=None),
        document("n", "情况说明", CHANGE, city="河屿市"),
        document("n", "情况说明", CHANGE, region="乙省"),
        document("n", "情况说明", CHANGE, issuing_authority="河屿局"),
        document("n", "情况说明", CHANGE, attachment_id=7),
        document("n", "河屿市情况说明", CHANGE),
        document("n", "情况说明", "河屿市" + CHANGE),
        document("n", "情况说明", CHANGE.replace("》", "》（2024年修订）")),
        document("n", "情况说明", CHANGE.replace("》", "》（河林规〔2024〕2号）")),
        document("n", "情况说明", CHANGE.replace("》", "》实施细则")),
        document("n", "情况说明", CHANGE.replace("《", "《河屿市")),
        document("n", "情况说明", CHANGE + "《其他政策》亦有变化。"),
    ],
)
def test_reference_does_not_cross_authority_or_edition(notice):
    owner = document("a", FULL, region="甲省", issuing_authority="兰津局")
    scope = PublicationIndex([owner, notice]).scope(QUERY + "何时执行？", BOUNDS)
    assert scope.originals == {"a"} and not scope.references


@pytest.mark.parametrize("denial", [True, False])
async def test_local_reference_is_never_an_answer_source(app, client, auth_headers, denial):
    body = CHANGE.rstrip("。") + "的说法不属实。" if denial else CHANGE
    await _index_publications(
        app,
        client,
        auth_headers,
        [
            ("a", FULL, date(2022, 5, 1), f"第十条 本办法自{OLD}起施行。"),
            ("n", "情况说明", date(2024, 3, 1), body),
        ],
        metadata={"a": {"document_number": "兰林规〔2022〕7号"}},
    )
    for prefix in (QUERY, f"2024年以前发布的《{LOCAL}》", "2024年以前发布的兰林规〔2022〕7号"):
        answer = await _publication_answer(
            client, auth_headers, prefix + "什么时候开始适用？", {"a", "n"}
        )
        assert NEW not in answer["answer"]
        assert all(c["document_id"] == "a" for c in answer["citations"])
    await _publication_answer(client, auth_headers, QUERY + "有哪些？", {"a"})


@pytest.mark.parametrize(
    "data", [{"source_id": None}, {"source_id": True}, {"source_id": 0}, {"city": "河屿市"}]
)
def test_owner_provenance_must_be_positive_and_consistent(data):
    owner = document("a", FULL, **data)
    index = PublicationIndex([owner, document("n", "情况说明", CHANGE)])
    assert not index.scope(QUERY + "何时执行？", BOUNDS).references


def test_short_name_never_supplies_a_missing_jurisdiction():
    index = PublicationIndex([document("a", LOCAL), document("n", "情况说明", CHANGE)])
    scoped = index.scope(QUERY + "何时执行？", BOUNDS)
    assert not scoped.originals and not scoped.references


@pytest.mark.parametrize(
    "field", ["每户补助金额是多少？", "什么时候开始适用？", "申请截止日是哪天？"]
)
def test_express_conditions_remain_in_force_on_both_channels(field):
    idx = PublicationIndex([document("a", FULL), document("n", "情况说明", CHANGE)])
    analyzer = RetrievalQueryAnalyzer(idx.unique, idx.scope)
    query = f"2021年以后发布的《{FULL}》，限2024年以前发布的文件"
    explicit = {"source_id": 4, "city": "兰津市", "publish_date_lte": "2022-12-31"}
    result = analyzer.analyze(query + "，" + field, explicit)
    assert result.channel_filters() == {**explicit, "_publication_ids": {"a", "n"}}
    assert result.can_cite("a") and not result.can_cite("n")
    assert analyzer.analyze(query + "有哪些？").channel_filters()["_publication_ids"] == {"a"}


@pytest.mark.parametrize("reverse", [True, False])
@pytest.mark.parametrize("key", ["a", "n"])
@pytest.mark.parametrize(
    "field,value",
    [
        ("source_id", 9),
        ("city", "河屿市"),
        ("title", "不相关的文件"),
        ("document_number", "河林规〔2023〕1号"),
        ("publish_date", "2021-10-08"),
        ("issuing_authority", "河屿局"),
        ("region", "乙省"),
        ("document_version", 2),
        ("source_id", 4.0),
    ],
)
def test_inconsistent_chunks_never_link_an_abbreviation(reverse, key, field, value):
    from dataclasses import replace

    owner = document("a", FULL)
    notice = document("n", "情况说明", CHANGE)
    primary = owner if key == "a" else notice
    alternate = replace(primary, chunk_id="alt", content="其他章节。")
    if field == "title":
        alternate = replace(alternate, title=value)
    else:
        alternate = replace(alternate, metadata=primary.metadata | {field: value})
    rows = [owner, notice, alternate]
    index = PublicationIndex(rows[::-1] if reverse else rows)
    assert not index.scope(QUERY + "何时执行？", BOUNDS).references


@pytest.mark.parametrize("reverse", [True, False])
def test_competitor_cannot_disappear_behind_inconsistent_chunks(reverse):
    from dataclasses import replace

    first = document("b", "不相关的文件")
    second = replace(first, title="河屿市" + LOCAL, chunk_id="second")
    rows = [document("a", FULL), first, second, document("n", "情况说明", CHANGE)]
    index = PublicationIndex(rows[::-1] if reverse else rows)
    assert not index.scope(QUERY + "何时执行？", BOUNDS).references


@pytest.mark.parametrize("reverse", [True, False])
def test_matching_chunks_can_differ_by_location_and_attachment(reverse):
    from dataclasses import replace

    owner = document("a", FULL)
    notice = document("n", "情况说明", CHANGE)
    rows = [owner, notice]
    for item in (owner, notice):
        rows.append(
            replace(
                item,
                chunk_id=item.chunk_id + "-extra",
                content="其他章节。",
                metadata=item.metadata | {"page_number": 2, "attachment_id": 8, "chunk_index": 5},
            )
        )
    index = PublicationIndex(rows[::-1] if reverse else rows)
    assert index.scope(QUERY + "何时执行？", BOUNDS).references == {"n"}


DENIAL = CHANGE.rstrip("。") + "的说法不属实。"
CORRECTION = CHANGE.replace(NEW, "2024年10月1日")


@pytest.mark.parametrize(
    "body",
    [
        DENIAL + CORRECTION,
        CORRECTION + DENIAL,
        DENIAL.rstrip("。") + "；现将" + CORRECTION,
        DENIAL.rstrip("。") + "，" + CORRECTION,
        "关于" + DENIAL + "经重新核查。" + CORRECTION,
        CHANGE + DENIAL + CORRECTION,
        DENIAL + DENIAL,
    ],
)
@pytest.mark.parametrize("reverse", [False, True])
def test_repeated_local_mentions_retain_challenge_without_deciding_polarity(body, reverse):
    docs = [document("a", FULL), document("n", "情况说明", body)]
    index = PublicationIndex(docs[::-1] if reverse else docs)
    scope = index.scope(QUERY + "何时执行？", BOUNDS)
    assert scope.originals == {"a"} and scope.references == {"n"}
    assert not scope.for_listing().references
    assert not index.scope(QUERY + "何时执行？", {"publish_date_lte": "2021-12-31"}).references


@pytest.mark.parametrize(
    "other",
    [
        "《绿化管护补助办法》调整施行日期。",
        "河屿市" + CORRECTION,
        "《河屿市" + LOCAL + "》调整施行日期。",
        CORRECTION.replace("》", "》（试行）"),
        CORRECTION.replace("》", "》（2024年修订）"),
        CORRECTION.replace("》", "（2024年修订）》"),
        CORRECTION.replace("》", "》实施细则"),
        CORRECTION.replace("》", "》2024年修订版"),
        CORRECTION.replace("》", "》河林规〔2024〕2号"),
        CORRECTION.replace("》", "》（河林规〔2024〕2号）"),
        "《未完整的标题。",
        "《其他》",
    ],
)
@pytest.mark.parametrize("reverse", [False, True])
def test_mixed_mentions_do_not_supply_a_short_name_link(other, reverse):
    body = other + DENIAL if reverse else DENIAL + other
    docs = [document("a", FULL), document("n", "情况说明", body)]
    scope = PublicationIndex(docs).scope(QUERY + "何时执行？", BOUNDS)
    assert scope.originals == {"a"} and not scope.references


@pytest.mark.parametrize("other", ["河屿市" + LOCAL, FULL + "（2024年修订）"])
def test_repetition_cannot_resolve_competing_owners_or_promote_foreign_notice(other):
    docs = [
        document("a", FULL),
        document("n", "情况说明", DENIAL + CORRECTION),
        document("b", other),
    ]
    scope = PublicationIndex(docs).scope(QUERY + "何时执行？", BOUNDS)
    assert scope.originals == {"a"} and not scope.references


@pytest.mark.parametrize("reverse", [False, True])
def test_explicit_full_name_keeps_its_own_link_when_another_city_is_mentioned(reverse):
    actual = CORRECTION.replace(LOCAL, FULL)
    foreign = DENIAL.replace(LOCAL, "河屿市" + LOCAL)
    body = actual + foreign if reverse else foreign + actual
    docs = [document("a", FULL), document("n", "情况说明", body)]
    scope = PublicationIndex(docs).scope(QUERY + "何时执行？", BOUNDS)
    assert scope.originals == {"a"} and scope.references == {"n"}


@pytest.mark.parametrize("reverse", [False, True])
async def test_later_correction_and_denial_both_reach_the_gate(app, client, auth_headers, reverse):
    body = CORRECTION + DENIAL if reverse else DENIAL + CORRECTION
    await _index_publications(
        app,
        client,
        auth_headers,
        [
            ("a", FULL, date(2022, 5, 1), f"第十条 本办法自{OLD}起施行。"),
            ("n", "情况说明", date(2024, 3, 1), body),
        ],
        metadata={"a": {"document_number": "兰林规〔2022〕7号"}},
    )
    for prefix in (QUERY, "2024年以前发布的兰林规〔2022〕7号"):
        answer = await _publication_answer(
            client, auth_headers, prefix + "什么时候开始适用？", {"a", "n"}
        )
        assert all(c["document_id"] == "a" for c in answer["citations"])
        assert NEW not in answer["answer"] and "2024年10月1日" not in answer["answer"]
    await _publication_answer(client, auth_headers, QUERY + "有哪些？", {"a"})
