"""The same evidence must retain its owner regardless of rank and punctuation."""

from dataclasses import replace

import pytest

from app.llm import AnswerResult
from tests.unit.test_chat_grounding import _service
from tests.unit.test_round3_evidence import GATE, SCOPE, START, A, B, Q, hit

DIRECT = hit("本办法" + START + "。")
INTRO = f"现对《{A}》有关事项通知如下。"
OTHER = f"现对《{B}》作如下调整。"
GAP = "各地要加强组织领导。请及时报送工作总结。"
CHANGE = "（二）该办法施行日期延期至2026年9月1日。"


def notice(index, content, **extra):
    return replace(
        hit(content, "调整通知", chunk_index=index, document_version=3, **extra),
        chunk_id=f"notice-{index}",
    )


@pytest.mark.parametrize(
    ("text", "block"),
    [
        (INTRO + GAP + CHANGE, True),
        (INTRO + GAP + "上述办法自即日起废止。", True),
        (INTRO + GAP + "施行日期调整为2027年2月1日。", True),
        (INTRO + GAP + "该办法申报截止时间，延期至2027年2月1日。", False),
        (INTRO + OTHER + GAP + CHANGE, False),
        (OTHER + INTRO + GAP + CHANGE, True),
        (INTRO + "现对星河企业补贴办法作如下调整。" + GAP + CHANGE, False),
        (INTRO + GAP + "本通知自2027年1月1日起施行。", False),
        (INTRO + GAP + "该办法申请期限延期至2027年1月1日。", False),
    ],
)
def test_intervening_topic_and_event(text, block):
    decision = GATE.assess(Q, [notice(0, text), DIRECT, hit("已印发。", B)])
    assert decision.sufficient is not block
    assert decision.supported_chunk_ids == (() if block else (A,))


@pytest.mark.parametrize(
    ("previous", "block"),
    [
        ([notice(1, INTRO), notice(2, GAP)], True),
        ([notice(1, INTRO), notice(2, OTHER)], False),
        ([notice(1, OTHER), notice(2, INTRO)], True),
        ([notice(1, INTRO + OTHER)], False),
        ([notice(1, OTHER + INTRO)], True),
        ([notice(4, INTRO)], False),
        ([notice(1, INTRO, attachment_id=90)], False),
        ([notice(1, INTRO, target_document_version=99)], False),
    ],
)
def test_retrieval_rank_is_not_source_order(previous, block):
    source = hit(DIRECT.content, document_version=2)
    pool = [notice(3, CHANGE), source, *previous, hit("已印发。", B)]
    for hits in (pool, pool[::-1]):
        result = GATE.assess(Q, hits)
        assert result.sufficient is not block
        assert result.supported_chunk_ids == (() if block else (A,))


@pytest.mark.parametrize(
    ("owner", "accept"),
    [
        (A, True),
        ("晨光办法", True),
        ("《晨光办法》", True),
        ("本办法", True),
        ("该办法", True),
        ("根据" + A + "，", True),
        ("星河办法", False),
        ("远山企业补贴办法", False),
        ("晨光规定", False),
        ("依据星河办法，", False),
        ("星河办法正式", False),
        ("《星河办法》", False),
        (A + "。星河办法", False),
    ],
)
async def test_generated_date_owner(owner, accept):
    service = await _service(
        AnswerResult(answer=f"{owner}{START}。", cited_chunk_ids=["a"]),
        documents=[("a", DIRECT.content, A, "https://example.gov/a")],
    )
    result = await service.answer(Q)
    assert result.refusal is not accept, result.refusal_reasons
    assert [c.title for c in result.citations] == ([A] if accept else [])


@pytest.mark.parametrize("owner", [A, "晨光办法", "星河办法", B])
def test_scope_owner_exclusion(owner):
    tail = "适用于本市中小企业，不含房地产开发企业。"
    evidence = hit("本办法" + tail)
    decision = GATE.validate_answer(query=SCOPE, answer=owner + tail, cited_hits=[evidence])
    assert decision.sufficient is owner.startswith("晨光")
    assert not GATE.validate_answer(
        query=SCOPE, answer=owner + tail.split("，")[0], cited_hits=[evidence]
    ).sufficient


def test_section_heading_is_not_a_policy_name():
    query = "四川省软件产业高质量发展中，研发投入补助，单个项目最高多少万元？"
    body = "支持措施 对符合条件的研发投入给予补助，单个项目最高 200 万元。"
    evidence = hit(body, "四川省软件产业高质量发展支持办法")
    assert GATE.validate_answer(query=query, answer=body, cited_hits=[evidence]).sufficient


def test_title_does_not_override_more_recent_section():
    title = f"关于《{A}》的说明"
    first = replace(notice(0, OTHER), title=title)
    second = replace(notice(1, CHANGE), title=title)
    assert GATE.assess(Q, [second, DIRECT, first]).supported_chunk_ids == (A,)
    plain = replace(first, content=OTHER.replace("《", "").replace("》", ""))
    assert GATE.assess(Q, [second, DIRECT, plain]).reason == "conflicting_evidence"
    assert GATE.assess(Q, [second, DIRECT, first, hit("已印发。", B)]).supported_chunk_ids == (A,)


def test_revision_within_original_invalidates_old_provision():
    text = DIRECT.content + "本办法施行日期调整为2027年2月1日。"
    assert GATE.assess(Q, [hit(text)]).reason == "conflicting_evidence"


@pytest.mark.parametrize("owner", ["晨光办法", "远山办法"])
def test_short_name_with_rephrased_date(owner):
    result = GATE.validate_answer(
        query=Q, answer=owner + "的施行日期为2026年1月1日。", cited_hits=[DIRECT]
    )
    assert result.sufficient is owner.startswith("晨光")


@pytest.mark.parametrize(("number", "ok"), [(30, True), (80, False)])
def test_single_policy_cannot_borrow_another_cited_value(number, ok):
    result = GATE.validate_answer(
        query=f"《{A}》最高补贴金额是多少？",
        answer=f"{A}最高补贴金额为{number}万元。",
        cited_hits=[hit("最高补贴金额为30万元。"), hit("最高补贴金额为80万元。", B)],
    )
    assert result.sufficient is ok
