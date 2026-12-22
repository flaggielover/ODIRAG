"""Cross products of ownership, event, source boundaries and retrieval permutations."""

import random
from dataclasses import replace
from itertools import product

import pytest

from app.rag.policy_names import Identity, Role, mentions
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
            if switch == "other":
                assert decision.reason == "conflicting_evidence"
                decision = GATE.assess(Q, [*ranked, hit("已公布。", B)])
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


@pytest.mark.parametrize("mode", ["extract", "fixed"])
@pytest.mark.parametrize("owner", [A, B])
@pytest.mark.parametrize(
    "gap",
    [
        "请填写《申报表》并加盖公章。",
        "申请单位须签署《信用承诺书》。",
        "请上传《营业执照》副本。",
        "请按要求编制《项目申报书》。",
        "相关内容已在《星河日报》刊登。",
        "请填写《申报表》《承诺书》和《汇总表》。",
        "请填写申报表并加盖公章。",
        "各地要加强组织领导。",
        "",
    ],
)
async def test_notice_date_in_both_modes(mode, owner, gap):
    from app.llm import AnswerResult
    from tests.unit.test_chat_grounding import _service

    body = f"现对《{owner}》作如下调整。{gap}该办法施行日期延期至2026年9月1日。"
    service = await _service(
        AnswerResult(answer=DIRECT.content, cited_chunk_ids=["orig"]),
        documents=[
            ("orig", DIRECT.content, A, "https://example.gov/a"),
            ("b", "已公布。", B, "https://example.gov/b"),
            ("notice", body, "关于调整政策施行日期的通知", "https://example.gov/n"),
        ],
    )
    if mode == "extract":
        service.orchestrator = None
    result = await service.answer(Q)
    if owner == A:
        assert result.refusal and "conflicting_evidence" in result.refusal_reasons
        assert not result.citations and "2026年1月1日" not in result.answer
    else:
        assert not result.refusal and "2026年1月1日" in result.answer
        assert "9月1日" not in result.answer
        assert [c.chunk_id for c in result.citations] == ["orig"]


def test_identity_and_role_are_independent():
    titles = {A, B}
    refs = list(
        mentions(f"请填写《回执单》。请查阅《{B}》。依据《{B}》，现对《{A}》作如下调整。", titles)
    )
    assert [(ref.identity, ref.role) for ref in refs] == [
        (Identity.NAME, Role.MENTION),
        (Identity.ENTITY, Role.MENTION),
        (Identity.ENTITY, Role.BASIS),
        (Identity.ENTITY, Role.REVISION_TARGET),
    ]


@pytest.mark.parametrize(
    "gap",
    [
        "请另附《材料清单》和《授权委托书》。",
        "结果将在《西岭周刊》刊登。",
        f"请查阅《{B}》。",
        f"根据《{B}》（星财〔2026〕8号）执行。",
        f"参照{B}办理。",
        f"请核验《{B}》申报材料。",
    ],
)
@pytest.mark.parametrize("split", [False, True])
def test_mention_cannot_switch_even_with_matching_evidence(gap, split):
    source = hit(DIRECT.content, document_number="晨财〔2026〕1号")
    for start, conflict in [
        (INTRO, True),
        (OTHER, False),
        (INTRO + OTHER, False),
        (OTHER + INTRO, True),
    ]:
        parts = [start, gap, CHANGE]
        if not split:
            parts = ["".join(parts)]
        chunks = [notice(i, part) for i, part in enumerate(parts)]
        pool = [source, hit("另附说明。", B), hit("随文报送。", "材料清单"), *chunks]
        for ranked in (pool, pool[::-1]):
            result = GATE.assess(Q, ranked)
            if conflict:
                assert result.reason == "conflicting_evidence"
            else:
                assert result.supported_chunk_ids == (A,)


@pytest.mark.parametrize("name", ["《材料清单》", "《岭南周刊》", "《异地办事指南》"])
def test_unverified_quoted_owner_cannot_borrow_a_date(name):
    assert not GATE.validate_answer(query=Q, answer=name + START, cited_hits=[DIRECT]).sufficient


@pytest.mark.parametrize(
    "intro", [f"现对《{A}》和《{B}》作如下调整。", f"现对《{B}》《{A}》作如下调整。"]
)
def test_joint_revision_retains_each_owner(intro):
    assert GATE.assess(Q, [DIRECT, notice(0, intro + CHANGE)]).reason == "conflicting_evidence"


@pytest.mark.parametrize("heading", ["对《{}》作相应修订。", "就《{}》的实施安排作补充说明："])
@pytest.mark.parametrize("target", [A, B])
def test_revision_scope_is_symmetric(heading, target):
    first, basis = (OTHER, B) if target == A else (INTRO, A)
    for gap, (event, bound) in product(
        ("请填写《登记卡》。", f"依照《{basis}》的要求，", f"为配合《{basis}》实施，"),
        (
            ("施行日期顺延至2027年8月1日。", True),
            ("该政策推迟施行。", True),
            ("这项政策推迟施行。", False),
            ("未核实的政策推迟施行。", False),
        ),
    ):
        parts = [first, heading.format(target), gap, event]
        for texts in [parts, ["".join(parts)]]:
            pool = [DIRECT, hit("其他说明。", B), *[notice(i, v) for i, v in enumerate(texts)]]
            for ranked in (pool, pool[::-1]):
                result = GATE.assess(Q, ranked)
                # An unbound name cannot borrow the preceding section's identity.
                if target == A or not bound:
                    assert result.reason == "conflicting_evidence"
                else:
                    assert result.supported_chunk_ids == (A,)


@pytest.mark.parametrize("alias", ["办法", "补贴规定", "新规"])
def test_defined_name_respects_source_and_order(alias):
    definition = notice(1, f"《{A}》（以下简称《{alias}》）已印发。")
    change = notice(3, f"《{alias}》施行日期延期至2027年8月1日。")
    for ranked in ([definition, notice(2, OTHER), change], [change, notice(2, OTHER), definition]):
        assert GATE.assess(Q, [DIRECT, *ranked]).reason == "conflicting_evidence"
    for isolated in (
        replace(definition, document_id="another"),
        notice(1, definition.content, attachment_id=1),
        replace(definition, metadata={**definition.metadata, "document_version": 4}),
        notice(4, definition.content),
    ):
        assert GATE.assess(Q, [DIRECT, change, isolated]).reason == "conflicting_evidence"
        local = notice(2, f"《{B}》（下称《{alias}》）已印发。")
        assert GATE.assess(Q, [DIRECT, change, isolated, local]).supported_chunk_ids == (A,)


def test_kind_alone_cannot_identify_another_policy():
    for name in ("办法", "细则", "通知"):
        assert next(mentions(f"《{name}》")).identity is Identity.NAME


@pytest.mark.parametrize("owner", [A, B])
@pytest.mark.parametrize(
    "definition", ["（以下简称“补贴办法”）", "(下称补贴办法)", "（简称《补贴办法》）"]
)
@pytest.mark.parametrize(
    "frame",
    [
        "经研究决定将",
        "市政府决定将",
        "本次将",
        "现予调整",
        "另对",
        "现把",
        "对于",
        "针对",
        "就",
        "拟将",
        "",
    ],
)
def test_declared_object_owns_only_its_event(owner, definition, frame):
    intro = f"《{owner}》{definition}已印发。"
    for alias in ("补贴办法", "“补贴办法”", "《补贴办法》", '"补贴办法"'):
        change = f"（一）{frame}{alias}的施行日期调整为2027年8月1日。"
        for chunks in ([notice(0, intro + change)], [notice(2, change), notice(0, intro)]):
            result = GATE.assess(Q, [DIRECT, *chunks])
            if owner == A:
                assert result.reason == "conflicting_evidence"
            else:
                assert result.supported_chunk_ids == (A,)


@pytest.mark.parametrize("alias", ["专项办法", "办法", "新规"])
def test_bare_alias_scope_and_redefinition(alias):
    def define(owner, index):
        return notice(index, f"《{owner}》（以下简称{alias}）已印发。")

    first, second = define(A, 0), define(B, 1)
    event = notice(2, f"现将{alias}的施行日期调整为2027年8月1日。")
    for isolated in (
        replace(first, document_id="other"),
        notice(0, first.content, attachment_id=2),
        replace(first, metadata={**first.metadata, "document_version": 4}),
        define(A, 3),
        define(A, 2),
    ):
        assert GATE.assess(Q, [DIRECT, event, isolated, second]).supported_chunk_ids == (A,)
    # Neither retrieval order nor a later definition can reassign an earlier event.
    for chunks in ([first, second, event], [event, second, first]):
        assert GATE.assess(Q, [DIRECT, *chunks]).supported_chunk_ids == (A,)
    for chunks in ([define(B, 0), define(A, 1), event], [event, define(B, 3), first]):
        assert GATE.assess(Q, [DIRECT, *chunks]).reason == "conflicting_evidence"


def test_bare_alias_does_not_claim_another_policy_or_a_time_anchor():
    definition = notice(0, f"《{A}》（以下简称补贴办法）已印发。")
    for other in (
        B,
        "星河补贴办法",
        "《星河补贴办法》",
        "补贴办法实施细则",
        "《补贴办法》实施细则",
        "补贴办法配套规定",
    ):
        event = notice(1, f"现将{other}的施行日期调整为2027年8月1日。")
        assert GATE.assess(Q, [DIRECT, definition, event]).reason == "conflicting_evidence"
        title = other.replace("《", "").replace("》", "")
        assert GATE.assess(
            Q, [DIRECT, definition, event, hit("已印发。", title)]
        ).supported_chunk_ids == (A,)
    anchor = notice(1, OTHER + "自补贴办法施行之日起，该办法同步施行。")
    assert GATE.assess(Q, [DIRECT, definition, anchor, hit("已印发。", B)]).supported_chunk_ids == (
        A,
    )


def test_coordinated_defined_names_and_longest_match():
    intro = f"《{A}》（下称补贴办法）和《{B}》（下称补贴）已印发。"
    for names in ("补贴和补贴办法", "补贴办法与补贴", "补贴、补贴办法"):
        event = f"现对{names}作如下调整：施行日期延期至2027年8月1日。"
        assert GATE.assess(Q, [DIRECT, notice(0, intro + event)]).reason == "conflicting_evidence"
    other = "现将补贴的施行日期调整为2027年8月1日。"
    assert GATE.assess(Q, [DIRECT, notice(0, intro + other)]).supported_chunk_ids == (A,)


@pytest.mark.parametrize("owner", [A, B])
@pytest.mark.parametrize("quotes", ["「」", "『』", "‘’", "“”", '""', "《》"])
def test_notice_definition_and_reference_styles(owner, quotes):
    alias = "扶持办法"
    quoted = quotes[0] + alias + quotes[1]
    for name in (quoted, alias):
        definition = f"附件一：《{owner}》(以下简称{quoted})已印发。"
        for change in (
            f"经市政府批准现决定废止{name}。",
            f"市政府已宣布{name}（试行）的生效日期调整为2028年1月1日。",
            f"现决定推迟{name}的实施日期至2027年1月1日。",
            f"市政府将{name}的施行日期推迟至2027年1月1日。",
        ):
            event = notice(2, change)
            for chunks in ([notice(0, definition), event], [replace(event, title=definition)]):
                result = GATE.assess(Q, [DIRECT, *chunks])
                if owner == A:
                    assert result.reason == "conflicting_evidence", (name, change, chunks)
                else:
                    assert result.supported_chunk_ids == (A,)


def test_ambiguous_suffix_cannot_validate_old_date_or_transfer_a_definition():
    event = notice(1, "现将补贴办法的施行日期调整为2027年8月1日。")
    foreign = notice(0, f"《{B}》（以下简称补贴办法）已印发。")
    for context in (
        [],
        [replace(foreign, document_id="another")],
        [notice(0, foreign.content, attachment_id=9)],
        [replace(foreign, metadata={**foreign.metadata, "document_version": 2})],
    ):
        assert GATE.assess(Q, [DIRECT, event, *context]).reason == "conflicting_evidence"
    assert GATE.assess(Q, [DIRECT, event, foreign]).supported_chunk_ids == (A,)


@pytest.mark.parametrize("policy", ["远山产业创新条例", "云岭绿色发展规定"])
def test_plain_definition_and_unrelated_names(policy):
    direct = hit("本" + policy[-2:] + START + "。", policy)
    query = f"《{policy}》何时开始施行？"
    for label in ("以下称", "简称为", "以下简称："):
        definition = notice(0, f"{policy}({label}扶持新规)已公布。")
        event = notice(1, "经研究决定将扶持新规（试行）的施行日期延期至2028年1月1日。")
        assert GATE.assess(query, [direct, event, definition]).reason == "conflicting_evidence"
        foreign = notice(1, "经研究决定将扶持新规实施细则的施行日期延期至2028年1月1日。")
        assert GATE.assess(query, [direct, definition, foreign]).reason == "conflicting_evidence"
        assert GATE.assess(
            query, [direct, definition, foreign, hit("已印发。", "扶持新规实施细则")]
        ).supported_chunk_ids == (policy,)


@pytest.mark.parametrize("cause", ["鉴于", "由于"])
@pytest.mark.parametrize("owner", [A, B])
def test_causal_clause_changes_its_own_policy(cause, owner):
    definition = notice(0, f"《{owner}》（以下简称扶持办法）已印发。")
    for subject in (f"《{owner}》", "扶持办法", "“扶持办法”"):
        event = notice(1, f"{cause}{subject}施行日期延期至2027年8月1日，特此通知。")
        result = GATE.assess(Q, [DIRECT, definition, event])
        if owner == A:
            assert result.reason == "conflicting_evidence"
        else:
            assert result.supported_chunk_ids == (A,)
    anchor = notice(1, "本通知于《扶持办法》施行之日起执行。")
    assert GATE.assess(Q, [DIRECT, definition, anchor]).supported_chunk_ids == (A,)


@pytest.mark.parametrize(
    "target,other,alias",
    [
        (A, B, "补贴办法"),
        ("海川人才引进实施细则", "西岭人才引进实施细则", "引才细则"),
    ],
)
@pytest.mark.parametrize(
    "verb",
    [
        "通报",
        "告知",
        "公示",
        "批复",
        "核准",
        "转发",
        "研究确定",
        "认定",
        "商定",
        "核定",
        "备案",
        "提请",
        "敬告",
        "重新明确",
        "同意将",
        "会同有关部门将",
        "发文明确",
        "明确将",
        "联合会商后公布",
        "经集体审议确认",
    ],
)
def test_declared_name_is_independent_of_predicate(target, other, alias, verb):
    query = f"《{target}》何时开始施行？"
    direct = hit("本" + target[-2:] + START + "。", target)
    for owner in (target, other):
        intro = f'《{owner}》（以下简称"{alias}"）已印发。'
        for name in (alias, f"「{alias}」"):
            text = f"现{verb}{name}施行日期调整为2026年9月1日。"
            for chunks in ([notice(0, intro + text)], [notice(1, text), notice(0, intro)]):
                result = GATE.assess(query, [direct, *chunks])
                if owner == target:
                    assert result.reason == "conflicting_evidence"
                else:
                    assert result.supported_chunk_ids == (target,)


@pytest.mark.parametrize("suffix", ["申报指引", "操作规程", "配套工作手册", "实施细则"])
def test_derivative_name_is_not_a_policy_event(suffix):
    definition = notice(0, f"《{A}》（以下简称补贴办法）已印发。")
    for name in ("补贴办法", "《补贴办法》"):
        event = notice(1, f"现通报{name}{suffix}的施行日期调整为2028年1月1日。")
        assert GATE.assess(Q, [DIRECT, event, definition]).reason == "conflicting_evidence"
        assert GATE.assess(
            Q, [DIRECT, event, definition, hit("已印发。", "补贴办法" + suffix)]
        ).supported_chunk_ids == (A,)


def test_title_shields_declared_substring_even_after_unknown_predicate():
    definition = notice(0, f"《{A}》（以下简称补贴办法）已印发。")
    event = notice(1, f"现公示{B}的施行日期调整为2028年1月1日。")
    assert GATE.assess(
        Q, [DIRECT, event, definition, hit("其他内容。", B)]
    ).supported_chunk_ids == (A,)
