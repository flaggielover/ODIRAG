"""Metamorphic checks: grammar can change while the policy owner stays fixed."""

from dataclasses import replace
from itertools import product
from random import Random

import pytest

from app.rag.policy_names import NoticeNames
from app.rag.timing import EventOwner, _NoticeScope
from tests.unit.test_chat_evidence_binding import DIRECT, notice
from tests.unit.test_round3_evidence import GATE, START, A, B, Q, hit

DATE = "2026年9月1日"
FAMILIES = [
    (A, B, "补贴办法"),
    ("海川人才引进实施细则", "西岭人才引进实施细则", "引才细则"),
]
FORMS = [
    "现对{}的{}作如下调整：延期至",
    "现将{}的{}调整为",
    "经集体审议，{}{}推迟至",
    "根据审议结果，特此通报{}的{}变更为",
]
# Each operation preserves identity. The oracle depends only on the source
# selected in the definition, never on the resulting sentence.
PREFIXES = ["", "上述", "前述", "我局", "新出台的", "经市政府常务会议审议并公布的", "本年度印发的"]
SCOPES = [
    "",
    "本身",
    "整体",
    "全文",
    "有关条款",
    "第二十条规定",
    "第7条第3款明确",
    "原第十二条载明",
    "施行规定",
    "适用规定",
    "第五章第十条规定",
]


def _corpus(target, alias, owner, text, split):
    src = hit("本" + target[-2:] + START + "。", target)
    intro = f'《{owner}》（以下简称"{alias}"）已印发。'
    parts = [intro, text] if split else [intro + text]
    return [src, *[notice(i, part) for i, part in enumerate(parts)]]


def _check(target, owner, corpus):
    decision = GATE.assess(f"《{target}》何时开始施行？", corpus)
    if target == owner:
        assert decision.reason == "conflicting_evidence", corpus
        assert not decision.supported_chunk_ids
    else:
        assert decision.supported_chunk_ids == (target,), corpus


@pytest.mark.parametrize("target,other,alias", FAMILIES)
@pytest.mark.parametrize("form", FORMS)
def test_owner_survives_composed_transformations(target, other, alias, form):
    rng = Random(180021)
    for prefix, scope in product(PREFIXES, SCOPES):
        field = rng.choice(("施行日期", "实施时间", "生效日期", "执行日期"))
        clause = (
            rng.choice(("", "（二）", "一、", "经研究；"))
            + form.format(
                prefix + rng.choice(("{}", "《{}》", "「{}」", '"{}"')).format(alias) + scope, field
            )
            + DATE
            + "。"
        )
        for owner in (target, other):
            for split in (True, False):
                corpus = _corpus(target, alias, owner, clause, split)
                rng.shuffle(corpus)
                _check(target, owner, corpus)


@pytest.mark.parametrize("boundary", ["document", "attachment", "version"])
@pytest.mark.parametrize("target,other,alias", FAMILIES)
def test_local_binding_survives_foreign_redefinition(boundary, target, other, alias):
    for owner, intruder in ((target, other), (other, target)):
        definition = notice(0, f"《{intruder}》（下称新规）和《{owner}》（下称{alias}）已印发。")
        foreign = notice(1, f"《{intruder}》（下称{alias}）已公布。")
        if boundary == "document":
            foreign = replace(foreign, document_id="another")
        else:
            key = "attachment_id" if boundary == "attachment" else "document_version"
            foreign = replace(foreign, metadata={**foreign.metadata, key: 42})
        change = notice(2, f"现将本年度印发的{alias}第二十条规定的施行日期调整为{DATE}。")
        src = hit("本" + target[-2:] + START + "。", target)
        for ranked in ([src, definition, foreign, change], [change, foreign, definition, src]):
            _check(target, owner, ranked)


@pytest.mark.parametrize("with_de", [True, False])
@pytest.mark.parametrize("suffix", ["申报指引", "实施细则", "配套规定", "操作规程", "配套工作手册"])
def test_distinct_instrument_retains_its_own_date(with_de, suffix):
    for alias in ("补贴办法", "《补贴办法》"):
        change = f"现将{alias}{suffix}{'的' if with_de else ''}施行日期调整为{DATE}。"
        corpus = _corpus(A, "补贴办法", A, change, True)
        _check(A, A, corpus)
        title = "补贴办法" + suffix
        _check(A, B, [*corpus, hit("另行印发。", title)])


def test_doubt_vetoes_even_after_an_unrelated_section_without_supporting_a_fact():
    scope = _NoticeScope(DIRECT, NoticeNames(frozenset({A, B})))
    for title, expected in (
        (A, EventOwner.TARGET),
        (B, EventOwner.OTHER),
        ("补贴办法", EventOwner.UNCERTAIN),
    ):
        clause = f"现将《{title}》的施行日期调整为{DATE}。"
        assert next(scope.clauses(clause))[1] is expected
        result = GATE.assess(
            Q, [DIRECT, notice(0, f"现对《{B}》作如下调整。" + clause), hit("已公布。", B)]
        )
        if expected is EventOwner.OTHER:
            assert result.supported_chunk_ids == (A,)
        else:
            assert result.reason == "conflicting_evidence"
            assert not result.supported_chunk_ids
    assert not GATE.validate_answer(
        query=Q, answer=f"《补贴办法》自{DATE}起施行。", cited_hits=[DIRECT]
    ).sufficient


def test_qualifiers_do_not_create_title_evidence():
    for section in SCOPES:
        names = NoticeNames(frozenset({A}))
        names.expand(
            f"《{A}》（下称补贴办法）已印发。现将补贴办法{section}的施行日期调整为{DATE}。"
        )
        assert set(names.declarations) == {A}


def test_competing_instrument_keeps_its_identity_across_quote_boundaries():
    for subject in ("星河补贴办法", "星河《补贴办法》", "《星河补贴办法》"):
        event = f"现将{subject}的施行日期调整为{DATE}。"
        _check(A, A, _corpus(A, "补贴办法", A, event, True))


def test_generated_modifiers_and_provision_numbers_preserve_both_owners():
    rng = Random(21)
    for _ in range(100):
        year, article, paragraph = (
            rng.randrange(2000, 2026),
            rng.randrange(1, 300),
            rng.randrange(1, 8),
        )
        subject = f"{year}年经审议通过的补贴办法第{article}条第{paragraph}款规定"
        event = f"现将{subject}的施行日期调整为{DATE}。"
        for owner in (A, B):
            _check(A, owner, _corpus(A, "补贴办法", owner, event, True))


@pytest.mark.parametrize("target,other,alias", FAMILIES)
def test_provision_cannot_switch_back_to_previous_subject(target, other, alias):
    src = hit("本" + target[-2:] + START + "。", target)
    for owner, prior in ((target, other), (other, target)):
        for scope in SCOPES:
            definition = notice(
                0, f"《{owner}》（下称{alias}）与《{prior}》（下称扶持文件）已印发。"
            )
            change = notice(1, f"现对经研究核准的{alias}{scope}的施行日期调整为{DATE}。")
            _check(target, owner, [change, src, definition])


@pytest.mark.parametrize(
    "policy",
    [
        "星河人才引进实施细则",
        "远山市数据安全管理规定",
        "海川市科技创新促进条例",
        "远山市企业补贴办法",
    ],
)
def test_independent_policy_needs_evidence_to_override_a_prior_heading(policy):
    heading = f"现对《{A}》作如下调整。"
    for style, split, aside in product(
        ["{}", "《{}》"], [True, False], ["", "各地要完善内部管理制度。"]
    ):
        change = f"{aside}{style.format(policy)}施行日期延期至{DATE}。"
        chunks = [heading, change] if split else [heading + change]
        pool = [DIRECT, *[notice(i, text) for i, text in enumerate(chunks)]]
        _check(A, B if "《" in style else A, pool)
        _check(A, B, [*pool, hit("独立文件。", policy)])


def test_unverified_title_shape_cannot_switch_away_from_target():
    for label in (
        "规定",
        "方案",
        "企业补贴办法",
        "本市企业补贴办法",
        "暂行管理规定",
        "配套工作方案",
        "新颁布的补贴办法",
    ):
        body = f"现对《{A}》作如下调整。《{label}》施行日期延期至{DATE}。"
        assert GATE.assess(Q, [DIRECT, notice(0, body)]).reason == "conflicting_evidence"


@pytest.mark.parametrize("target,other,alias", FAMILIES)
@pytest.mark.parametrize(
    "instrument,second_subject",
    [
        ("申报指引", False),
        ("操作手册", False),
        ("配套操作细则", True),
        ("专项办法", True),
        ("政策问答", False),
    ],
)
def test_inserted_join_never_turns_a_joint_change_into_a_product_only_change(
    target, other, alias, instrument, second_subject
):
    for owner, split, quotes, field in product(
        (target, other), (False, True), ("{}", "《{}》"), ("施行日期", "实施时间")
    ):
        for join in ("", "连同", "暨", "并同", "以及随文印发的", "及其配套的"):
            subject = quotes.format(alias) + join + instrument
            change = f"现将{subject}的{field}一并调整为{DATE}。"
            corpus = _corpus(target, alias, owner, change, split)
            # A separate, unresolved title cannot inherit its parent's proof.
            expected = target if second_subject else owner
            _check(target, expected, corpus)
            # A verified product can own its own change, never a joint one.
            _check(
                target, expected if join else other, [*corpus, hit("已公布。", alias + instrument)]
            )


@pytest.mark.parametrize(
    "target,alias,issuer",
    [
        (A, "补贴办法", "市财政局"),
        (A, "补贴办法", "市发展改革委"),
        ("海川人才引进实施细则", "引才细则", "市人力资源和社会保障局"),
        ("宝安区企业补贴办法", "补贴办法", "区财政局"),
        ("宝安区企业补贴办法", "补贴办法", "深圳市财政局"),
        ("杭州市企业补贴办法", "补贴办法", "杭州市财政局"),
        (A, "补贴办法", "宁波市财政局"),
    ],
)
def test_issuer_needs_independent_title_even_across_jurisdictions(target, alias, issuer):
    for split, quoted in product((True, False), ("{}", "“{}”")):
        change = f"现将{issuer}{quoted.format(alias)}的施行日期调整为{DATE}。"
        _check(target, target, _corpus(target, alias, target, change, split))
    other = issuer + alias
    change = f"现将《{other}》的施行日期调整为{DATE}。"
    corpus = _corpus(target, alias, target, change, True)
    _check(target, other, [*corpus, hit("本政策已印发。", other)])


@pytest.mark.parametrize("scope", ["申报项目", "试点活动", "补贴项目", "申报指引规定的项目"])
def test_incidental_project_schedule_is_not_the_policy_commencement(scope):
    change = f"现将补贴办法中{scope}的实施时间调整为{DATE}。"
    _check(A, B, _corpus(A, "补贴办法", A, change, True))
