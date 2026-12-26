"""A procedural closing cannot identify a policy or change an edition."""

from itertools import product

import pytest

from app.bm25.publication import PublicationIndex
from app.retrieval.analysis import RetrievalQueryAnalyzer

from .test_city_owned_challenge import A, C, records, scope
from .test_repeated_municipal_title import AMOUNT, END, NAME, NEGATIVE, START
from .test_scoped_short_notice import LOCAL

CLOSINGS = ("该事项另行通知", "具体安排将另行公布", "相关事宜另行发布", "其他事项另行通知")


@pytest.mark.parametrize("field,closing", product((AMOUNT, END), CLOSINGS))
@pytest.mark.parametrize("city", [A, C])
@pytest.mark.parametrize("punctuation", ["。", "；", ";"])
def test_explicit_substitution_remains_a_local_challenge(city, field, closing, punctuation):
    text = NAME + field + punctuation + closing + "。"
    for docs in (records(city, text), records(city, text)[::-1]):
        idx = PublicationIndex(docs)
        analyze = RetrievalQueryAnalyzer(idx.unique, idx.scope).analyze
        for place, key, window in [(A, "a", "2024年以前"), (C, "c", "2023年以后")]:
            prefix = f"{window}发布的《{place}{LOCAL}》"
            assert analyze(prefix + "有哪些？").channel_filters()["_publication_ids"] == {key}
            for question in ["每户补助标准是多少？", "申请什么时候截止？"]:
                result = analyze(prefix + question)
                assert result.channel_filters()["_publication_ids"] == (
                    {key, "n"} if city == place else {key}
                )
                assert result.can_cite(key) and not result.can_cite("n")


@pytest.mark.parametrize("field", [AMOUNT, END])
@pytest.mark.parametrize(
    "suffix",
    [
        "以上说法不属实",
        "该调整已撤销",
        "有关事项另行研究",
        "另行通知",
        "全部事项另行通知",
        "申请截止日期另行通知",
        "施行日期另行通知",
        "该事项另行通知后执行",
        "其他事项另行通知。以上说法不实",
        "河屿市另行通知",
        "该事项另行通知；",
        "另见后续通知",
        "其他事项另行处理",
        "《低保家庭救助办法》另行通知",
        "该事项另行通知（以附件为准）",
    ],
)
def test_no_arbitrary_unheaded_clause(field, suffix):
    assert not scope(records(body=NAME + field + "。" + suffix + "。")).references


@pytest.mark.parametrize(
    "text",
    [
        NAME + AMOUNT + NEGATIVE,
        NAME + END + "的建议未获批准",
        NAME + "（试行）" + END,
        NAME + "附件" + AMOUNT,
        NAME + "兰林〔2024〕2号" + AMOUNT,
        NAME + START,
        NAME + "申请截止日期为2024年8月2日",
        NAME + "补助标准由500元调整为2024年1月1日",
        "拟将" + NAME + AMOUNT,
        NAME + END + "。" + NAME + AMOUNT,
    ],
)
def test_no_proof_from_a_missing_or_qualified_decision(text):
    assert not scope(records(body=text + "。该事项另行通知。")).references


@pytest.mark.parametrize(
    "field,value",
    [
        ("source_id", 29),
        ("city", C),
        ("document_version", 2),
        ("attachment_id", 8),
        ("issuing_authority", "外埠市人民政府"),
        ("publish_date", "2021-12-30"),
    ],
)
def test_closing_never_substitutes_for_identity(field, value):
    docs = records(body=NAME + AMOUNT + "。该事项另行通知。")
    docs[-1].metadata[field] = value
    assert not scope(docs).references


@pytest.mark.parametrize("field", [AMOUNT, END])
def test_typed_reference_is_still_dispatched_but_not_citable(field):
    # This is the existing explicit self-reference rule. A pointer to
    # another notice does not authorize slicing the first clause for a veto.
    docs = records(body=NAME + field + "。本办法另见后续通知。")
    actual = scope(docs)
    assert actual.originals == {"a"} and actual.references == {"n"}
    assert not actual.for_listing().references
    idx = PublicationIndex(docs)
    result = RetrievalQueryAnalyzer(idx.unique, idx.scope).analyze(
        f"2024年以前发布的《{A}{LOCAL}》申请什么时候截止？"
    )
    assert result.channel_filters()["_publication_ids"] == {"a", "n"}
    assert result.can_cite("a") and not result.can_cite("n")
