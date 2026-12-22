"""A coordinated definition is a relation, not an unordered bag of names."""

from dataclasses import replace
from itertools import permutations, product

import pytest

from app.rag.policy_names import NoticeNames
from app.rag.timing import EventOwner, _NoticeScope
from tests.unit.test_chat_evidence_binding import DIRECT, notice
from tests.unit.test_round3_evidence import GATE, START, A, B, Q, hit

C = "杭州高新区企业补贴办法"
DATE = "2026年9月1日"


def _check(owner, *chunks):
    for context in ([DIRECT, *chunks], [*reversed(chunks), DIRECT]):
        result = GATE.assess(Q, context)
        if owner == A:
            assert result.reason == "conflicting_evidence", chunks
            assert not result.supported_chunk_ids
        else:
            assert result.supported_chunk_ids == (A,), chunks


@pytest.mark.parametrize("op", ["以下分别简称", "依次称为", "下文分别称", "按顺序简称："])
def test_order_binds_three_policies_even_when_names_do_not_resemble_them(op):
    labels = ("春季新规", "乙办法", "扶持政策")
    for titles, sep in product(permutations((A, B, C)), ("", "、", "，", "与")):
        sources = sep.join(f"《{s}》" for s in titles)
        aliases = sep.join(
            q[0] + s + q[1] for q, s in zip(["“”", "「」", '""'], labels, strict=True)
        )
        definition = f"{sources}({op}{aliases})已公布。"
        names = NoticeNames(frozenset({A}))
        names.expand(definition)
        assert names.aliases == dict(zip(labels, titles, strict=True))
        for label, owner in names.aliases.items():
            _check(
                owner,
                notice(0, definition),
                notice(1, f"现对{label}的施行日期作如下调整：延期至{DATE}。"),
            )


@pytest.mark.parametrize(
    "labels", ["“甲办法”“乙办法”", "甲办法、乙办法", "甲办法和乙办法", "《甲办法》及《乙办法》"]
)
def test_each_possible_definition_cut_preserves_mapping(labels):
    intro = f"《{A}》、\n《{B}》（以下分别简称{labels}）已印发。"
    for i in range(1, len(intro)):
        for label, owner in (("甲办法", A), ("乙办法", B)):
            change = f"现将{label}第二十条规定的施行日期调整为{DATE}。"
            _check(owner, notice(0, intro[:i]), notice(1, intro[i:] + change))


@pytest.mark.parametrize(
    "declaration",
    [
        f"《{A}》《{B}》（分别简称“新规”）",
        f"《{A}》《{B}》（分别简称“另一办法”“新规”“第三办法”）",
        f"《{A}》《{B}》（分别简称“新规”“新规”）",
        f"《{A}》《{B}》（简称“另一办法”“新规”）",
        f"《{A}》《{B}》《{B}》（依次称“甲”“乙”“新规”）",
        f"《{A}》（简称新规）与《{B}》（简称新规）",
    ],
)
def test_ambiguous_mapping_vetoes_without_granting_any_fact(declaration):
    names = NoticeNames(frozenset({A, B}))
    names.expand(declaration + "已公布。")
    assert not names.aliases
    change = f"现将新规的施行日期调整为{DATE}。"
    scope = _NoticeScope(DIRECT, names)
    assert next(scope.clauses(names.expand(change)))[1] is EventOwner.UNCERTAIN
    _check(A, notice(0, declaration + f"已印发。现对《{B}》作如下调整。" + change))
    assert not GATE.validate_answer(
        query=Q, answer=f"新规自{DATE}起施行。", cited_hits=[DIRECT]
    ).sufficient


def test_partial_declarations_cannot_join_across_boundaries_or_missing_positions():
    first = notice(0, f"《{A}》《{B}》（分别简称“共同新规”")
    second = notice(1, "“另案”）已印发。")
    event = notice(4, f"现将共同新规施行日期调整为{DATE}。")
    _check(A, first, second, event)
    for unrelated in (
        replace(first, document_id="foreign"),
        replace(first, metadata={**first.metadata, "document_version": 7}),
        replace(first, metadata={**first.metadata, "attachment_id": 3}),
    ):
        assert GATE.assess(Q, [DIRECT, unrelated, second, event]).reason == "conflicting_evidence"
        local = notice(2, f"《{B}》（下称共同新规）已公布。")
        _check(B, unrelated, second, local, event)
    names = NoticeNames(frozenset({A}))
    names.expand(first.content, 0)
    names.expand(second.content, 2)
    assert not names.aliases


@pytest.mark.parametrize(
    "owner,alias,other",
    [
        ("临港新片区企业补贴办法", "补贴办法", "前海"),
        ("前海合作区企业补贴办法", "补贴办法", "滨江"),
        ("海川人才引进实施细则", "引才细则", "云岭"),
        ("杭州市企业补贴办法", "补贴办法", "宁波市财政局"),
        ("杭州市财政局企业补贴办法", "补贴办法", "宁波市财政局企业"),
    ],
)
def test_place_or_issuer_cannot_substitute_for_an_independent_title(owner, alias, other):
    direct = hit("本" + owner[-2:] + START + "。", owner)
    intro = f"《{owner}》（下称{alias}）已公布。"
    for prefix in (other, "经主管机关审议的", "本市", "本年度印发的"):
        change = f"现将{prefix}{alias}的施行日期调整为{DATE}。"
        result = GATE.assess(f"《{owner}》何时开始施行？", [direct, notice(0, intro + change)])
        assert result.reason == "conflicting_evidence"
        if prefix == other:
            result = GATE.assess(
                f"《{owner}》何时开始施行？",
                [direct, notice(0, intro + change), hit("已公布。", other + alias)],
            )
            assert result.supported_chunk_ids == (owner,)


def test_named_peer_and_implementing_products_keep_their_own_events():
    intro = f"《{A}》《{C}》（分别简称“补贴办法”“杭补新规”）已印发。"
    for product_name, de in product(
        ("申报须知", "资金拨付流程", "常见问题解答", "配套实施方案", "解读"), ("", "的")
    ):
        change = f"现将补贴办法{product_name}{de}施行日期调整为{DATE}。"
        _check(A, notice(0, intro + change))
        _check(C, notice(0, intro + change), hit("已公布。", "补贴办法" + product_name))
        _check(A, notice(0, intro + change + f"补贴办法的施行日期也延期至{DATE}。"))


def test_named_prefix_cannot_override_a_declaration_or_hide_a_possible_target():
    declared = notice(0, f"《{A}》（下称星河补贴办法）已印发。")
    _check(A, declared, notice(1, f"现将星河补贴办法的施行日期调整为{DATE}。"))
    other = notice(0, f"《{A}》（下称补贴办法）已印发。")
    query = f"《{B}》何时开始施行？"
    event = notice(1, f"现将星河补贴办法的施行日期调整为{DATE}。")
    assert (
        GATE.assess(query, [hit("本办法" + START + "。", B), other, event]).reason
        == "conflicting_evidence"
    )


def test_parallel_redefinition_or_joint_event_must_not_clear_the_veto():
    intro = f"《{A}》《{B}》（分别简称“补贴办法”“其他办法”）已印发。"
    event = f"现将补贴办法施行日期调整为{DATE}。"
    reverse = f"《{B}》《{A}》（依次称为“补贴办法”“其他办法”）已印发。"
    _check(A, notice(0, intro), notice(1, reverse + event))
    for tail in ("与申报指引", "及资金拨付流程", "和配套工作手册"):
        _check(A, notice(0, intro + f"现将补贴办法{tail}的施行日期调整为{DATE}。"))


@pytest.mark.parametrize("places", [("晨光", "星河"), ("杭州", "宁波"), ("宏远", "弘毅")])
def test_mirror_two_explicit_revision_headings(places):
    titles = tuple(place + "企业补贴办法" for place in places)
    for target, second, split in product(titles, titles, [False, True]):
        first = titles[1 - titles.index(second)]
        clauses = [
            f"现对《{first}》作如下调整。",
            f"就《{second}》的实施安排作补充说明：",
            f"依照《{first}》的要求，",
            f"施行日期顺延至{DATE}。",
        ]
        chunks = clauses if split else ["".join(clauses)]
        direct = hit("本办法" + START + "。", target)
        pool = [direct, *[notice(i, chunk) for i, chunk in enumerate(chunks)]]
        for context in (pool, pool[::-1]):
            result = GATE.assess(f"《{target}》何时开始施行？", context)
            if target == second:
                assert result.reason == "conflicting_evidence"
            else:
                assert result.supported_chunk_ids == (target,)
                confirmed = GATE.assess(
                    f"《{target}》何时开始施行？", [*context, hit("已公布。", second)]
                )
                assert confirmed.supported_chunk_ids == (target,)


def test_qualified_heading_is_not_an_independent_named_revision():
    for label in ("上述企业补贴办法", "本市企业补贴办法", "新修订的企业补贴办法"):
        body = f"现对《{A}》作如下调整。对《{label}》作相应修订。施行日期顺延至{DATE}。"
        _check(A, notice(0, body))
