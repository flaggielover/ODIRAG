"""A shortened reference can challenge a value but never supply one."""

from dataclasses import replace

import pytest

from app.rag.revision_conflict import direct_sources, revised_fact
from app.retrieval.models import RetrievalHit

LOCAL = "老旧渔船更新补助办法"
TITLE = "甲市" + LOCAL
NAME = f"《{LOCAL}》"
AMOUNT = "每艘补助标准由5万元调整为8万元。"
LIMIT = "申请截止日期由2024年3月31日延长至2024年9月30日。"
NUMBER = "甲农规〔2023〕5号"
FACT = RetrievalHit(
    "a",
    "a",
    "第三条 每艘补助标准为5万元。第五条 申请截止日期为2024年3月31日。",
    TITLE,
    "",
    1.0,
    metadata={"source_id": 7, "document_number": NUMBER},
)


def _notice(content, title="有关事项的通知", **meta):
    return RetrievalHit("b", "b", content, title, "", 1.0, metadata={"source_id": 7, **meta})


def _check(notice, money, deadline, *more, fact=FACT):
    for suffix, expected in (("每艘补助标准是多少", money), ("申请什么时候截止", deadline)):
        query = fact.title + suffix
        pool = (notice, fact, *more)
        assert revised_fact(query, [fact], pool) is expected
        assert revised_fact(query, [fact], pool[::-1]) is expected
        assert direct_sources(query, pool) == pool


@pytest.mark.parametrize(
    "prefix,expected",
    [
        (f"甲市{NAME}", True),
        (f"现将甲市 {NAME}", True),
        (f"现对甲市{NAME}", True),
        (f"乙市{NAME}", False),
        (f"东甲市{NAME}", False),
        (f"乙市的{NAME}", False),
        (f"根据甲市{NAME}", False),
        (f"拟将甲市{NAME}", False),
        (f"甲市{NAME}（乙农规〔2023〕5号）", False),
        (f"甲市{NAME}（{NUMBER}）", True),
        (f"甲市《{LOCAL}（试行）》", False),
        (f"甲市{NAME}（试行）", False),
        (f"甲市{NAME}（2021年修订）", False),
        (f"甲市{NAME}规定《乙市其他办法》", False),
        (f"甲市{NAME}实施细则", False),
    ],
)
def test_region_outside_the_quotation(prefix, expected):
    _check(_notice(prefix + AMOUNT), expected, False)
    _check(_notice(prefix + LIMIT), False, expected)


@pytest.mark.parametrize(
    "body,expected",
    [
        (AMOUNT, True),
        ("每艘补助标准由6万元调整为8万元。", False),
        ("每艘补助标准调整为8万元。", False),
        ("每户补助标准由5万元调整为8万元。", False),
        ("每艘补助标准由5万元调整为50000元。", False),
        ("每艘补助标准由5万元调整为8万元的消息系误传。", False),
        ("每艘补助标准由5万元调整为8万元，消息不实。", False),
        ("每艘补助标准由5万元调整为8万元的建议未获批准。", False),
        ("其他补助总额由5万元调整为8万元。", False),
        ("每艘补助标准仍为5万元。", False),
        ("每艘补助标准由50000元提高至8万元。", True),
    ],
)
def test_unqualified_short_title_requires_the_same_old_value(body, expected):
    _check(_notice(NAME + body), expected, False)


@pytest.mark.parametrize(
    "metadata,expected",
    [
        ({}, True),
        ({"source_id": 9}, False),
        ({"city": "乙市"}, False),
        ({"attachment_id": 3}, False),
        ({"publish_date": "2020-02-01"}, False),
        ({"issuing_authority": "乙市农业局"}, False),
    ],
)
def test_unqualified_short_name_requires_compatible_provenance(metadata, expected):
    fact = replace(
        FACT,
        metadata={**FACT.metadata, "issuing_authority": "甲市农业局", "publish_date": "2023-02-01"},
    )
    _check(_notice(NAME + LIMIT, **metadata), False, expected, fact=fact)


@pytest.mark.parametrize("sibling", [LOCAL, TITLE, "乙市" + LOCAL, TITLE + "（试行）"])
def test_short_name_does_not_select_among_versions_or_localities(sibling):
    other = replace(FACT, document_id="c", chunk_id="c", title=sibling)
    _check(_notice(NAME + AMOUNT), False, False, other)


def test_explicit_locality_and_city_metadata_without_the_prefix():
    fact = replace(FACT, title=LOCAL, metadata={**FACT.metadata, "city": "甲市"})
    _check(_notice("乙市" + NAME + AMOUNT), False, False, fact=fact)
    _check(_notice("甲市" + NAME + AMOUNT), True, False, fact=fact)


def test_ambiguity_never_grants_a_link_for_an_unknown_number_or_version():
    _check(_notice(NAME + "（乙农规〔2023〕5号）" + AMOUNT), False, False)
    _check(_notice("乙市" + NAME + "（" + NUMBER + "）" + AMOUNT), False, False)
    _check(_notice(NAME + AMOUNT), False, False, fact=replace(FACT, title=TITLE + "（试行）"))
    _check(_notice(NAME + AMOUNT), False, False, fact=replace(FACT, metadata={}))


@pytest.mark.parametrize(
    "body,heading",
    [
        (NAME + AMOUNT, "乙市关于调整扶持标准的通知"),
        (NAME + "第八条" + AMOUNT, "通知"),
        (NAME + "每艘补助标准以前为5万元。每艘培训补助调整为8万元。", "通知"),
        (NAME + AMOUNT + "以上说法不实。", "通知"),
        (NAME + AMOUNT, "政策解读（征求意见稿）"),
        (NAME + "（乙农规〔2023〕第5号）" + AMOUNT, "通知"),
        (NAME + "（乙农规〔2023〕5号）" + AMOUNT, "通知"),
    ],
)
def test_weak_alias_must_not_mix_issuer_article_and_program(body, heading):
    _check(_notice(body, heading), False, False)


@pytest.mark.parametrize(
    "suffix",
    [
        "（乙农规〔2023〕5号）",
        "（乙农规〔2023〕第5号）",
        " （试行）",
        "（2024年修订）",
    ],
)
def test_external_place_alone_cannot_override_an_annotation(suffix):
    original = replace(FACT, metadata={"source_id": 7})
    _check(_notice("甲市" + NAME + suffix + AMOUNT), False, False, fact=original)
