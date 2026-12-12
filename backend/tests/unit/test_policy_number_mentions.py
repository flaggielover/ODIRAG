"""Round 7 (PR #9): 文号 in a question are parsed as whole entities.

Contract (``document_number_mentions`` and ``PolicyKnowledgeBase.link_matches``):

* a mention is found in the original question with its span; only the mention
  is normalised, and it is compared by its full key, never as a substring;
* recognition needs no knowledge base and no table of region or issuer
  abbreviations - a prefix nobody listed (蓉, 甲乙) is part of the issuer;
* natural-language modifiers (最新, 此前, 请查阅, ...) are cut off the issuer's
  left end, whole word by whole word, never from inside an issuer;
* an issuer that cannot be delimited makes the mention ``ambiguous``: no key,
  no exact score;
* title and fuzzy linking still work, and every score says where it came from.

Synthetic text only.
"""

from __future__ import annotations

from itertools import pairwise

import pytest

from app.policy_intelligence import PolicyFactExtractor, PolicyKnowledgeBase
from app.policy_intelligence.identity import document_number_mentions
from app.policy_intelligence.models import PolicyRecord

SHORT = "财预〔2023〕5号"
LONG = "川财预〔2023〕5号"


def _keys(text: str) -> list[str | None]:
    return [mention.key for mention in document_number_mentions(text)]


def _record(doc: str, number: str, title: str) -> PolicyRecord:
    text = (
        f"某某厅关于印发《{title}》的通知\n{number}\n各单位：\n现将《{title}》印发给你们。"
        "本办法自2023年3月1日起施行。\n某某厅\n2023年2月1日"
    )
    return PolicyFactExtractor().extract(doc, text, title=f"《{title}》", kind="normative_document")


def _kb(*numbers: str) -> PolicyKnowledgeBase:
    kb = PolicyKnowledgeBase()
    for index, number in enumerate(numbers):
        kb.add(_record(f"d{index}", number, TITLES[number]))
    return kb


TITLES = {SHORT: "国家预算办法", LONG: "四川预算办法"}


@pytest.mark.parametrize("separator", ["—", ".", "．", " – "])
def test_a_possible_issuer_connector_never_exact_links_the_suffix(
    separator: str,
) -> None:
    query = f"川{separator}{SHORT}"
    (mention,) = document_number_mentions(query)
    assert (mention.status, mention.key) == ("ambiguous", None)
    (link,) = _kb(SHORT).link_matches(query)
    assert link.source != "document_number" and link.score < 1.0


def test_title_and_fuzzy_links_keep_their_own_provenance() -> None:
    kb = _kb(SHORT)
    assert document_number_mentions("预算管理如何办理？") == []
    assert kb.link_matches(f"请查阅：{SHORT}")[0].source == "document_number"
    assert kb.link_matches(f"《国家预算办法》：川—{SHORT}")[0].source == "title"
    fuzzy = kb.link_matches("国家预算办法是否适用？")[0]
    assert fuzzy.source == "fuzzy" and 0 < fuzzy.score < 1


def test_a_standard_suffix_also_needs_a_visible_left_boundary() -> None:
    standard = "DB51/T 2987-2022"
    (standalone,) = document_number_mentions(standard)
    (attached,) = document_number_mentions("川—" + standard)
    assert standalone.status == "exact"
    assert (attached.status, attached.key) == ("ambiguous", None)


# ------------------------------------------------------------- the parser alone
@pytest.mark.parametrize(
    ("question", "key"),
    [
        ("财预〔2023〕5号现在是否有效？", SHORT),
        ("川财预〔2023〕5号现在是否有效？", LONG),
        ("蓉财预〔2023〕5号现在是否有效？", "蓉财预〔2023〕5号"),  # city prefix, unlisted
        ("甲乙财预〔2023〕5号现在是否有效？", "甲乙财预〔2023〕5号"),  # synthetic issuer
        ("新财预〔2023〕5号现在是否有效？", "新财预〔2023〕5号"),
        ("请查阅最新财预〔2023〕5号", SHORT),
        ("此前财预〔2023〕5号是否废止？", SHORT),
        ("关于印发财预〔2023〕5号的通知", SHORT),
        ("请问，财预〔2023〕5号还有效吗", SHORT),
        ("工信厅原函〔2024〕327号", "工信厅原函〔2024〕327号"),  # 原 inside an issuer
        ("财预（２０２３）５号", SHORT),
        ("财预 [2023] 5号", SHORT),
        ("财预﹝2023﹞5号", SHORT),
        ("“财预〔2023〕5号”", SHORT),
        ("财预〔2023〕15号", "财预〔2023〕15号"),
        ("财预〔2024〕5号", "财预〔2024〕5号"),
        ("川府令第１２号", "川府令第12号"),
        ("四川省人民政府令第12号", "四川省人民政府令第12号"),
        ("DB51/T 2987-2022是否有效", "DB51/T2987-2022"),
    ],
)
def test_a_mention_is_one_whole_number(question: str, key: str) -> None:
    (mention,) = document_number_mentions(question)
    assert mention.status == "exact" and mention.key == key
    assert question[mention.start : mention.end] == mention.raw  # a span of the original


@pytest.mark.parametrize(
    "question",
    [
        "〔2023〕5号还有效吗",  # no issuer
        "请查阅〔2023〕5号",  # only a modifier before the number
        "我想问的就是那个文件财预〔2023〕5号",  # unlisted words run into the issuer
        # One-character words that may start the issuer (原平, 即墨, 和田): undecidable.
        "原财预〔2023〕5号",
        "即政发〔2023〕5号",
        "是政发〔2023〕5号",
        # A character across a space, interpunct, bracket or invisible mark may
        # belong to the issuer: never cut down to the shorter 财预.
        "川 财预〔2023〕5号是否有效",
        "川\u3000财预〔2023〕5号是否有效",
        "川\u200b财预〔2023〕5号是否有效",
        "川·财预〔2023〕5号是否有效",
        "（川）财预〔2023〕5号是否有效",
        "川-财预〔2023〕5号是否有效",
        "A财预〔2023〕5号是否有效",
        "1财预〔2023〕5号是否有效",
        "财\t预〔2023〕5号是否有效",
    ],
)
def test_an_undelimited_issuer_is_ambiguous(question: str) -> None:
    (mention,) = document_number_mentions(question)
    assert mention.status == "ambiguous" and mention.key is None and mention.reason


def test_several_numbers_in_one_sentence_are_separate() -> None:
    question = "川财预〔2023〕5号以及财预〔2023〕5号、蓉财预〔2023〕6号有何区别？"
    mentions = document_number_mentions(question)
    assert [m.key for m in mentions] == [LONG, SHORT, "蓉财预〔2023〕6号"]
    assert all(a.end <= b.start for a, b in pairwise(mentions))
    for mention in mentions:
        assert question[mention.start : mention.end] == mention.raw


def test_a_one_character_conjunction_is_a_boundary_only_for_a_repeated_issuer() -> None:
    # 和 may start an issuer (和田): settled only when the issuer repeats.
    repeated = document_number_mentions("财预〔2023〕5号和财预〔2023〕6号")
    assert [m.key for m in repeated] == [SHORT, "财预〔2023〕6号"]
    other = document_number_mentions("财预〔2023〕5号和田财〔2023〕6号")
    assert other[0].key == SHORT
    assert other[1].status == "ambiguous" and other[1].key is None
    changed = document_number_mentions("川财预〔2023〕5号和财预〔2023〕5号")
    assert changed[0].key == LONG and changed[1].status == "ambiguous"


@pytest.mark.parametrize("prefix", ["\U00020000", "\uf900", "\u3007"])
def test_ideographs_of_every_block_belong_to_the_issuer(prefix: str) -> None:
    (mention,) = document_number_mentions(f"{prefix}财预〔2023〕5号是否有效")
    assert mention.key == f"{prefix}财预〔2023〕5号"  # a longer, different number


@pytest.mark.parametrize(
    "question",
    [
        "请查阅 财预〔2023〕5号",
        "请问，财预〔2023〕5号",
        "关于《财预〔2023〕5号》",
        "（财预〔2023〕5号）",
    ],
)
def test_shown_boundaries_still_delimit_the_issuer(question: str) -> None:
    (mention,) = document_number_mentions(question)
    assert mention.status == "exact" and mention.key == SHORT


def test_plain_text_and_titles_have_no_mention() -> None:
    assert document_number_mentions("城市生活污水处理设施运营管理办法现在是否有效？") == []
    assert document_number_mentions("2023年5号文件") == []


# ------------------------------------------------- metamorphic relations
ISSUERS = ["财预", "川财预", "工信厅科函", "甲乙丙"]


@pytest.mark.parametrize("issuer", ISSUERS)
def test_modifiers_and_formatting_do_not_change_the_identity(issuer: str) -> None:
    number = f"{issuer}〔2023〕5号"
    for question in (
        f"{number}现在是否有效？",
        f"请查阅最新{number}",
        f"此前{number}是否已废止",
        f"请问，{number}还有效吗？",
        f"{issuer}（２０２３）５号现在是否有效？",
        f"{issuer} 〔 2023 〕 5 号",
    ):
        assert _keys(question) == [number], question


@pytest.mark.parametrize("issuer", ISSUERS)
@pytest.mark.parametrize("prefix", ["蓉", "川", "甲", "新"])
def test_a_character_attached_to_the_issuer_makes_another_number(issuer: str, prefix: str) -> None:
    (key,) = _keys(f"{prefix}{issuer}〔2023〕5号")
    assert key is not None and key != f"{issuer}〔2023〕5号"


# ------------------------------------------------- linking against a knowledge base
@pytest.mark.parametrize(
    ("known", "question", "expected"),
    [
        # long and short both known
        ((SHORT, LONG), f"{LONG}现在是否有效？", {LONG: 1.0, SHORT: None}),
        ((SHORT, LONG), f"请查阅最新{SHORT}", {SHORT: 1.0, LONG: None}),
        ((SHORT, LONG), f"{LONG}、{SHORT}有何区别？", {SHORT: 1.0, LONG: 1.0}),
        ((SHORT,), f"川 {SHORT}是否有效？", {SHORT: None}),
        ((SHORT,), f"川·{SHORT}是否有效？", {SHORT: None}),
        ((SHORT,), f"原{SHORT}是否有效？", {SHORT: None}),
        ((SHORT,), f"{SHORT}和田财〔2023〕6号", {SHORT: 1.0}),
        # only the short one known
        ((SHORT,), f"{LONG}现在是否有效？", {SHORT: None}),
        ((SHORT,), "蓉财预〔2023〕5号现在是否有效？", {SHORT: None}),
        ((SHORT,), "甲乙财预〔2023〕5号现在是否有效？", {SHORT: None}),
        ((SHORT,), f"请查阅最新{SHORT}", {SHORT: 1.0}),
        ((SHORT,), f"此前{SHORT}是否废止？", {SHORT: 1.0}),
        ((SHORT,), "财预（２０２３）５号现在是否有效？", {SHORT: 1.0}),
        ((SHORT,), "财预〔2023〕15号现在是否有效？", {SHORT: None}),
        ((SHORT,), "财预〔2024〕5号现在是否有效？", {SHORT: None}),
        ((SHORT,), "〔2023〕5号现在是否有效？", {SHORT: None}),
        # only the long one known
        ((LONG,), f"{SHORT}现在是否有效？", {LONG: None}),
    ],
)
def test_linking_uses_whole_numbers_only(
    known: tuple[str, ...], question: str, expected: dict[str, float | None]
) -> None:
    matches = {m.title: m for m in _kb(*known).link_matches(question, top=5)}
    for number, score in expected.items():
        match = matches.get(TITLES[number])
        if score is None:
            assert match is None or match.source != "document_number", (question, number)
            assert match is None or match.score < 1.0, (question, number)
        else:
            assert match is not None and match.score == score, (question, number)
            assert match.source == "document_number"


def test_title_and_fuzzy_linking_keep_working_and_say_so() -> None:
    kb = _kb(SHORT, LONG)
    (top, *_) = kb.link_matches("《国家预算办法》现在是否有效？")
    assert (top.title, top.score, top.source) == ("国家预算办法", 1.0, "title")
    (top, *_) = kb.link_matches("国家预算办法现在还有效吗")
    assert top.title == "国家预算办法" and top.source == "fuzzy" and 0 < top.score <= 1.0
    # The plain API is unchanged: (title, score) pairs.
    assert kb.link(f"请查阅最新{SHORT}")[0] == ("国家预算办法", 1.0)
