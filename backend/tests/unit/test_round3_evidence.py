"""Synthetic provisions. Test full facts, actual source text, and attribution separately."""

from dataclasses import replace

import pytest

from app.policy_intelligence.extraction import parse_calendar_date
from app.rag import EvidenceSufficiencyGate, GroundingService
from app.retrieval import RetrievalHit

A = "晨光企业补贴办法"
B = "星河企业补贴办法"
Q = f"《{A}》何时开始施行？"
START = "自2026年1月1日起施行"
SCOPE = f"《{A}》的适用范围是什么？"
GATE = EvidenceSufficiencyGate()


def hit(content, title=A, **metadata):
    return RetrievalHit(
        title,
        title,
        content,
        title,
        "https://example.gov",
        1,
        metadata={"official_status": "official", **metadata},
    )


@pytest.mark.parametrize(
    "content",
    [
        f"本办法由市科技局负责解释，{START}。",
        f"本办法{START}，有效期至2030年12月31日，期满自动失效。",
        f"本办法{START}，原《{B}》同时废止。",
        f"本办法{START}。此前有关规定与本办法不一致的，不再执行。",
        f"第十条 撤销其补贴资格。第十一条 本办法{START}。",
        f"材料不全的申请不予受理。本办法{START}。",
        f"原《{B}》同时废止。本办法由市政府解释，{START}，项目另定。",
    ],
)
def test_local_provision(content):
    h = hit(content)
    assert GATE.assess(Q, [h]).sufficient
    result = GroundingService().assess(Q, [h])
    assert result.sufficient
    assert result.citations[0].quote == START
    assert START in content


@pytest.mark.parametrize(
    "content",
    [
        f"本办法不{START}。",
        f"须经批准，本办法{START}。",
        f"经市政府批准后，本办法{START}，原《{B}》废止。",
        f"本办法{START}，但暂缓执行。",
        f"{START}，目前废止。",
        f"原《{B}》由主管部门解释，{START}。",
        f"本办法由主管部门解释，项目{START}。",
        f"本办法并非{START}，申请材料不全的不予受理。",
    ],
)
def test_not_unconditionally_effective(content):
    assert not GATE.assess(Q, [hit(content)]).sufficient


@pytest.mark.parametrize(
    "notice",
    [
        hit(f"经研究，《{A}》延期至2026年9月1日施行。", "延期通知"),
        hit(f"《{A}》暂缓施行。", "决定"),
        hit(f"同时废止《{A}》。", "新管理规定"),
        hit(f"《{A}》施行日期调整为2026年7月1日。", "修订决定"),
        hit("施行日期变更为2026年8月1日。", f"关于{A}的解释"),
        hit("晨财〔2026〕3号推迟实施。", "通知"),
        hit(f"《{A}》自2026年6月1日施行。", "解释"),
    ],
)
@pytest.mark.parametrize("reverse", [True, False])
def test_notice_cannot_disappear(notice, reverse):
    direct = hit("本办法" + START + "。", document_number="晨财[2026]3号", document_version=2)
    pool = [direct, hit("本办法自2027年1月1日起施行。", B), notice]
    decision = GATE.assess(Q, pool[::-1] if reverse else pool)
    assert not decision.sufficient and not decision.supported_chunk_ids
    assert decision.reason == "conflicting_evidence"
    assert not GATE.validate_answer(query=Q, answer=START, cited_hits=pool).sufficient


@pytest.mark.parametrize(
    "notice",
    [
        hit(f"《{B}》延期至2026年9月1日施行。", "延期通知"),
        hit(f"《{A}》的申报期限延期至2026年9月1日。", "申报通知"),
        hit(f"按《{A}》执行，《{B}》暂缓施行。", "解释"),
        hit(f"《{A}》（晨财〔2025〕3号）已废止。", "废止通知"),
        hit(f"《{A}》暂缓施行。", "旧版通知", target_document_version=1),
        hit(f"《{A}》{START}。", "解释", publish_date="2027-01-01"),
    ],
)
def test_unrelated_or_confirming_notice_does_not_supply_or_cancel_date(notice):
    direct = hit("本办法" + START + "。", document_number="晨财〔2026〕3号", document_version=2)
    assert GATE.assess(Q, [notice, direct, hit("已印发。", B)]).supported_chunk_ids == (A,)


def test_notice_alone_cannot_substitute_for_missing_target():
    assert not GATE.assess(Q, [hit("本通知" + START + "。", f"关于{A}的通知")]).sufficient


@pytest.mark.parametrize(
    "exception",
    ["房地产开发企业不在此列", "不含房地产开发企业", "国企不属于支持范围", "仅限本地企业"],
)
def test_exception_must_be_visible_and_attached(exception):
    first = "本办法适用于本市中小企业。"
    source = hit(first + exception + "。")

    def valid(answer):
        return GATE.validate_answer(query=SCOPE, answer=answer, cited_hits=[source]).sufficient

    assert valid(source.content)
    assert not valid(first)
    assert not valid(first + "其他项目" + exception + "。")
    long = hit(first + "请妥善保管证明材料。" * 30 + exception + "。")
    assert not GroundingService().assess(SCOPE, [long]).sufficient
    sibling = replace(source, chunk_id="other", content=exception + "。")
    assert not GATE.assess(SCOPE, [hit(first), sibling]).sufficient


def test_list_tail_and_wrong_owner_are_not_optional():
    text = (
        "申请企业应同时满足以下条件：（一）在本市注册；"
        "（二）上年度营业收入不低于500万元；（三）无不良信用记录。"
    )
    query = f"{A}的申请条件是什么？"
    assert GATE.validate_answer(query=query, answer=text, cited_hits=[hit(text)]).sufficient
    for answer in [text[: text.index("；")], text.replace("申请企业", "科研机构")]:
        assert not GATE.validate_answer(
            query=query, answer=answer, cited_hits=[hit(text)]
        ).sufficient


def test_document_scoped_comparison():
    query = f"《{A}》中小微企业和科研机构的补贴比例分别是多少？"
    hits = [
        hit("小微企业补贴比例为30%。科研机构补贴比例为45%。"),
        hit("科研机构补贴比例为90%。", B),
    ]
    assert GATE.assess(query, hits).supported_chunk_ids == (A,)
    assert GATE.validate_answer(
        query=query, answer="小微企业补贴比例为30%（科研机构为45%）。", cited_hits=hits
    ).sufficient
    assert not GATE.validate_answer(
        query=query, answer="小微企业补贴比例为45%（科研机构为30%）。", cited_hits=hits
    ).sufficient


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2024年2月29日", "2024-02-29"),
        ("二〇二六年一月一日", "2026-01-01"),
        ("2026-01-01", "2026-01-01"),
        ("2025年2月29日", None),
        ("2026年13月1日", None),
        ("自2026年1月1日起", None),
        ("印发之日", None),
        ("", None),
    ],
)
def test_calendar_parser_consumes_one_complete_valid_day(text, expected):
    parsed = parse_calendar_date(text)
    assert (parsed.isoformat() if parsed else None) == expected


def test_separate_filing_period_is_not_an_eligibility_restriction():
    first = hit("本办法适用于本市中小企业。")
    deadline = replace(first, chunk_id="other", content="申报期限：申报截止日期为2026年9月30日。")
    assert GATE.assess(SCOPE, [deadline, first]).supported_chunk_ids == (A,)


@pytest.mark.parametrize("separator", ["，", "。", "；", "：\n一、"])
@pytest.mark.parametrize("subject", [A, B])
def test_followup_clause_keeps_only_its_own_subject(separator, subject):
    change = f"现对《{subject}》作如下调整{separator}该办法施行日期延期至2026年9月1日。"
    direct = hit("本办法" + START + "。")
    notice = hit(change, "关于调整政策施行日期的通知")
    result = GATE.assess(Q, [notice, direct, hit("已印发。", B)])
    assert result.sufficient is (subject != A)
    assert result.supported_chunk_ids == (() if subject == A else (A,))


@pytest.mark.parametrize("reverse", [False, True])
def test_split_notice_is_a_veto_only_with_the_same_document_and_version(reverse):
    direct = hit("本办法" + START + "。")
    intro = hit(f"现对《{A}》作如下调整：", "调整通知", document_version=2)
    change = replace(intro, chunk_id="part", content="一、该办法施行日期延期至2026年9月1日。")
    pool = [intro, direct, change]
    assert GATE.assess(Q, pool[::-1] if reverse else pool).reason == "conflicting_evidence"
    for unrelated in [
        replace(intro, document_id="other"),
        replace(intro, metadata={**intro.metadata, "document_version": 1}),
        replace(intro, content=f"现对《{B}》作如下调整："),
        replace(intro, content=f"按《{A}》执行。现对《{B}》作如下调整："),
        replace(intro, content=f"按《{A}》执行。"),
    ]:
        assert GATE.assess(
            Q, [unrelated, direct, change, hit("已印发。", B)]
        ).supported_chunk_ids == (A,)


@pytest.mark.parametrize(
    "text",
    [
        f"现对《{A}》作如下调整。该办法申报截止日期延期至2026年9月1日。",
        f"继续执行《{A}》。现对《{B}》作如下调整。该办法暂停施行。",
        f"现对《{A}》作如下调整。本通知自2026年9月1日起施行。",
    ],
)
def test_followup_must_not_veto_an_unrelated_event(text):
    direct = hit("本办法" + START + "。")
    assert GATE.assess(Q, [hit(text, "通知"), direct, hit("已印发。", B)]).supported_chunk_ids == (
        A,
    )


@pytest.mark.parametrize(
    ("query", "body"),
    [(Q, START + "。"), (SCOPE, "适用于本市中小企业，不含房地产开发企业。")],
)
def test_full_title_must_refer_to_the_cited_policy(query, body):
    source = hit("本办法" + body)
    for owner in [A, B]:
        decision = GATE.validate_answer(
            query=query, answer=f"《{owner}》{body}", cited_hits=[source]
        )
        assert decision.sufficient is (owner == A)
    assert not GATE.validate_answer(
        query=query, answer=f"《{B}》" + source.content, cited_hits=[source]
    ).sufficient
