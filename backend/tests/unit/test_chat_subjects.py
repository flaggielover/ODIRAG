"""Cross products of ownership, event, source boundaries and retrieval permutations."""

import random
from dataclasses import replace
from itertools import product

import pytest

from app.rag.policy_names import Identity, mentions
from tests.unit.test_chat_evidence_binding import CHANGE, DIRECT, INTRO, OTHER, notice
from tests.unit.test_round3_evidence import GATE, START, A, B, Q, hit

SEED = 60015
NEUTRAL = (
    "请各单位按季度报送实施方案。",
    "企业应遵守相关管理规定。",
    "业务部门须及时公开政策文件。",
    "请结合实际细化配套措施。",
    "各区将另行编制指南。",
    "配套工作方案。",
)
NAMES = (A, f"《{A}》", "晨光办法", "《晨光办法》")


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize(
    ("scope", "switch"),
    [
        *product(("inline", "paragraph", "chunk"), ("none", "other", "back")),
        ("chunk", "attachment"),
        ("chunk", "version"),
        ("chunk", "document"),
    ],
)
def test_insertions_and_source_order(name, scope, switch):
    rng = random.Random(SEED)
    for gap, event in product(NEUTRAL, ("施行日期延期至", "生效日期调整为")):
        start = f"现对{name}作如下调整" + rng.choice(["：", "。", "；", ":"])
        change = rng.choice(["一、该办法", "上述办法", "（一）"]) + event + "2026年9月1日。"
        parts = [start, gap]
        if switch in {"other", "back"}:
            parts.extend([f"现对{B}作如下调整。", gap])
        if switch == "back":
            parts.append(start)
        parts.append(change)
        separate = switch in {"attachment", "version", "document"}
        if scope == "chunk":
            chunks = [notice(i, part) for i, part in enumerate(parts)]
            last = chunks[-1]
            if switch == "document":
                chunks[-1] = replace(last, document_id="elsewhere")
            elif separate:
                key = "attachment_id" if switch == "attachment" else "document_version"
                chunks[-1] = replace(last, metadata={**last.metadata, key: 9})
        else:
            chunks = [notice(0, ("\n\n" if scope == "paragraph" else "").join(parts))]
        pool = [*chunks, DIRECT]
        rng.shuffle(pool)
        for ranked in (pool, pool[::-1]):
            decision = GATE.assess(Q, ranked)
            if separate or switch == "other":
                assert decision.supported_chunk_ids == (A,), (parts, decision)
            else:
                assert decision.reason == "conflicting_evidence", (parts, decision)
                assert not decision.supported_chunk_ids


@pytest.mark.parametrize("name", NAMES)
def test_confirmed_query_and_answer(name):
    assert GATE.assess(name + "何时开始施行？", [DIRECT]).supported_chunk_ids == (A,)
    assert GATE.validate_answer(query=Q, answer=name + START, cited_hits=[DIRECT]).sufficient


@pytest.mark.parametrize("name", [B, "星河办法", "远山企业补贴办法", "晨光规定"])
def test_unknown_cannot_borrow_a_date(name):
    assert not GATE.assess(name + "何时开始施行？", [DIRECT]).sufficient
    assert not GATE.validate_answer(query=Q, answer=name + START, cited_hits=[DIRECT]).sufficient


def test_candidate_without_evidence_cannot_clear_a_topic():
    assert next(mentions("该办法")).identity is Identity.GENERIC
    assert next(mentions("配套工作方案")).identity is Identity.UNCERTAIN
    assert next(mentions("配套工作方案", {"配套工作方案"})).identity is Identity.ENTITY
    for text in ["配套工作方案。", "暂行管理规定。", "本通知由有关单位解释。"]:
        assert GATE.assess(Q, [DIRECT, notice(1, INTRO + text + CHANGE)]).reason == (
            "conflicting_evidence"
        )
    uncertain = "试行办法施行日期推迟至2026年9月1日。"
    assert GATE.assess(Q, [DIRECT, notice(1, INTRO + uncertain)]).reason == "conflicting_evidence"


@pytest.mark.parametrize("offset", [None, 2])
def test_no_rank_tiebreaker_for_uncertain_offsets(offset):
    pool = [DIRECT, notice(1, INTRO), notice(2, OTHER), notice(3, CHANGE)]
    pool[1] = replace(pool[1], metadata={**pool[1].metadata, "chunk_index": offset})
    for ranked in (pool, pool[::-1]):
        assert GATE.assess(Q, ranked).reason == "conflicting_evidence"


@pytest.mark.parametrize("reverse", [False, True])
def test_comparison_must_bind_both_owners(reverse):
    pool = [hit("最高补贴金额为30万元。"), hit("最高补贴金额为80万元。", B)]
    question = f"《{A}》与《{B}》最高补贴金额分别是多少？"
    for first, second in [(30, 80), (80, 30)]:
        answer = f"{A}最高补贴金额为{first}万元；{B}最高补贴金额为{second}万元。"
        result = GATE.validate_answer(
            query=question, answer=answer, cited_hits=pool[::-1] if reverse else pool
        )
        assert result.sufficient is (first == 30)


@pytest.mark.parametrize("basis", [f"依据《{B}》做好准备。", f"按照{B}办理。"])
def test_a_cited_basis_does_not_replace_the_amended_policy(basis):
    other = hit("本办法自2027年3月1日起施行。", B)
    for chunks in [
        [notice(1, INTRO + basis + CHANGE)],
        [notice(1, INTRO), notice(2, basis), notice(3, CHANGE)],
    ]:
        assert GATE.assess(Q, [DIRECT, other, *chunks]).reason == "conflicting_evidence"
