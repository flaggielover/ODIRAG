"""Multiple local instruments must all be independently registered to share a notice."""

import pytest

from app.bm25.publication import PublicationIndex
from app.retrieval.analysis import RetrievalQueryAnalyzer

from .test_scoped_short_notice import BOUNDS, CHANGE, FULL, QUERY, document

CITY = "兰津市"
OTHER = "低保家庭救助办法"
PEER = "《" + OTHER + "》施行日期调整为2024年7月1日。"


def rows(body, **metadata):
    return [
        document("a", FULL, city=CITY),
        document("b", CITY + OTHER, city=CITY, publish_date="2023-12-31"),
        document("n", "情况说明", body, **({"city": CITY} | metadata)),
    ]


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize(
    "body",
    [
        CHANGE + PEER,
        PEER + CHANGE,
        PEER.replace(OTHER, CITY + OTHER) + CHANGE,
        CHANGE + PEER + CHANGE,
    ],
)
def test_same_city_same_source_independent_titles(body, reverse):
    docs = rows(body)
    idx = PublicationIndex(docs[::-1] if reverse else docs)
    for key, title in (("a", FULL), ("b", CITY + OTHER)):
        query = QUERY.replace(FULL, title) + "申请什么时候截止？"
        scope = idx.scope(query, BOUNDS)
        assert scope.originals == {key} and scope.references == {"n"}
        assert not scope.for_listing().references
        ana = RetrievalQueryAnalyzer(idx.unique, idx.scope).analyze(query)
        assert ana.channel_filters()["_publication_ids"] == {key, "n"}
        assert ana.can_cite(key) and not ana.can_cite("n")


@pytest.mark.parametrize("which", [0, 1, 2])
@pytest.mark.parametrize("field,value", [("source_id", 7), ("city", None), ("city", "河屿市")])
def test_all_owners_must_be_known_and_consistent(which, field, value):
    docs = rows(CHANGE + PEER)
    docs[which].metadata[field] = value
    assert not PublicationIndex(docs).scope(QUERY, BOUNDS).references


@pytest.mark.parametrize(
    "peer",
    [
        PEER.replace("》", "》（试行）"),
        PEER.replace("》", "（2024年修订）》"),
        PEER.replace("》", "》兰林规〔2024〕2号"),
        PEER.replace("》", "》2024年修订版"),
        PEER.replace(OTHER, "河屿市" + OTHER),
        PEER.replace(OTHER, "未登记的低保政策"),
        PEER.replace("》", "》附件"),
        "《" + OTHER + "》",
        PEER + "原决定撤销。",
        PEER + "《未结束的通知。",
        PEER[:-1] + "，参照" + CHANGE,
    ],
)
def test_indeterminate_sentence_cannot_authorize_a_short_link(peer):
    assert not PublicationIndex(rows(CHANGE + peer)).scope(QUERY, BOUNDS).references


@pytest.mark.parametrize(
    "other", ["河屿市" + OTHER, CITY + OTHER + "（试行）", FULL + "（2024年修订）"]
)
def test_competing_edition_or_city_outside_window_blocks_multiple_inference(other):
    docs = [*rows(CHANGE + PEER), document("x", other)]
    assert not PublicationIndex(docs).scope(QUERY, BOUNDS).references


def test_co_subject_published_after_boundary_does_not_become_an_original():
    docs = rows(CHANGE + PEER)
    docs[1].metadata["publish_date"] = "2025-01-01"
    idx = PublicationIndex(docs)
    covered = idx.scope(QUERY + "申请什么时候截止？", BOUNDS)
    assert covered.originals == {"a"} and covered.references == {"n"}
    outside = idx.scope(QUERY.replace(FULL, CITY + OTHER) + "申请什么时候截止？", BOUNDS)
    assert not outside.originals and not outside.references
